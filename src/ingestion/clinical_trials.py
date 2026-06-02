"""ClinicalTrials.gov API 연동 모듈.

ClinicalTrials.gov REST API v2를 통해 기업별 임상시험 파이프라인 정보를 수집,
clinical_trials 테이블에 저장한다.

활용 위치:
  - Stage 3 상업성 평가: 임상 단계 점수 (0~40점) 산출
  - 기업-임상시험 매핑으로 파이프라인 현황 파악

API 정보:
  - 엔드포인트: https://clinicaltrials.gov/api/v2/studies
  - 인증: 불필요 (오픈 API)
  - Rate limit: 명시적 제한 없음 (polite use 권장 — 0.25s 간격)
  - 문서: https://clinicaltrials.gov/data-api/api
  - 주의: filter.phase 파라미터는 미지원 (post-filter 방식 사용)
"""

import time
from datetime import date, datetime
from typing import Optional

import httpx
from loguru import logger
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from tenacity import retry, stop_after_attempt, wait_exponential

from ..db.models import ClinicalTrial

# ─── 상수 ───────────────────────────────────────────────────────────────────

CTGOV_BASE_URL   = "https://clinicaltrials.gov/api/v2"
RATE_LIMIT_DELAY = 0.25    # seconds between requests (polite)
DEFAULT_TIMEOUT  = 30      # seconds
DEFAULT_PAGE_SIZE = 100    # results per page (max: 1000)
MAX_RESULTS      = 5_000   # 안전 상한선 (무한 페이지 방지)

# CT.gov v2 Phase 값 → 표준 텍스트 매핑
PHASE_MAP: dict[str, str] = {
    "EARLY_PHASE1": "Early Phase 1",
    "PHASE1":       "Phase 1",
    "PHASE2":       "Phase 2",
    "PHASE3":       "Phase 3",
    "PHASE4":       "Phase 4",
    "NA":           "N/A",
}

# Phase 텍스트 → 순서 숫자 (높을수록 발전 단계)
PHASE_ORDER: dict[str, int] = {
    "Phase 4":       6,
    "Phase 3":       5,
    "Phase 2":       4,
    "Phase 1":       3,
    "Early Phase 1": 2,
    "N/A":           1,
}

# Stage 3 임상 단계 점수 (design doc 3-1)
CLINICAL_STAGE_SCORES: dict[str, int] = {
    "approved":      40,
    "phase_3_done":  38,
    "phase_3":       32,
    "phase_2_done":  25,
    "phase_2":       18,
    "phase_1":       10,
    "preclinical":    4,
    "unknown":        2,
}

# 수집 대상 임상시험 상태 (진행 중 + 완료)
RELEVANT_STATUSES = [
    "RECRUITING",
    "ACTIVE_NOT_RECRUITING",
    "ENROLLING_BY_INVITATION",
    "NOT_YET_RECRUITING",
    "COMPLETED",
]


# ─── 헬퍼 함수 ───────────────────────────────────────────────────────────────

def _parse_date(val: Optional[str]) -> Optional[date]:
    """CT.gov 날짜 문자열(YYYY-MM-DD 또는 YYYY-MM)을 date 객체로 변환."""
    if not val:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m", "%B %d, %Y"):
        try:
            return datetime.strptime(val.strip(), fmt).date()
        except ValueError:
            continue
    logger.debug(f"날짜 파싱 실패: {val!r}")
    return None


def _best_phase(phases: list[str]) -> str:
    """Phase 목록에서 가장 높은 단계를 선택한다.

    CT.gov v2는 phases를 리스트로 반환하므로 최고 단계를 선택.
    예: ["PHASE2", "PHASE3"] → "Phase 3"
        []                   → "N/A"
    """
    if not phases:
        return "N/A"
    mapped = [PHASE_MAP.get(p, "N/A") for p in phases]
    return max(mapped, key=lambda p: PHASE_ORDER.get(p, 0))


def _phase_min_order(phase_str: str) -> int:
    """Phase 문자열의 순서 숫자를 반환한다."""
    return PHASE_ORDER.get(phase_str, 0)


def _parse_study(study: dict) -> Optional[dict]:
    """CT.gov v2 study JSON을 DB 레코드 딕셔너리로 변환한다.

    Args:
        study: CT.gov v2 studies[] 배열의 단일 원소

    Returns:
        DB 레코드 딕셔너리, 파싱 실패 시 None
    """
    try:
        proto       = study.get("protocolSection", {})
        ident       = proto.get("identificationModule", {})
        status_mod  = proto.get("statusModule", {})
        design      = proto.get("designModule", {})
        interv_mod  = proto.get("armsInterventionsModule", {})
        cond_mod    = proto.get("conditionsModule", {})
        sponsor_mod = proto.get("sponsorCollaboratorsModule", {})

        nct_id = ident.get("nctId")
        if not nct_id:
            return None

        # Phase
        phases    = design.get("phases", [])
        phase_str = _best_phase(phases)

        # 날짜
        start_date               = _parse_date(
            (status_mod.get("startDateStruct") or {}).get("date")
        )
        completion_date          = _parse_date(
            (status_mod.get("completionDateStruct") or {}).get("date")
        )
        primary_completion_date  = _parse_date(
            (status_mod.get("primaryCompletionDateStruct") or {}).get("date")
        )

        # 등록 인원
        enrollment_info = design.get("enrollmentInfo") or {}
        enrollment = enrollment_info.get("count")
        enrollment = int(enrollment) if enrollment is not None else None

        # 개입(Intervention): 약물 우선, 없으면 첫 번째
        interventions = interv_mod.get("interventions", [])
        drug_interv = next(
            (i for i in interventions
             if i.get("type", "").upper() in ("DRUG", "BIOLOGICAL")),
            interventions[0] if interventions else {},
        )

        # 적응증(Condition): 최대 3개 '; ' 구분
        conditions = cond_mod.get("conditions", [])
        condition  = "; ".join(conditions[:3]) if conditions else None

        # 스폰서
        lead_sponsor = sponsor_mod.get("leadSponsor") or {}
        sponsor_name = lead_sponsor.get("name")

        return {
            "nct_id":                  nct_id,
            "brief_title":             ident.get("briefTitle"),
            "phase":                   phase_str,
            "overall_status":          status_mod.get("overallStatus", ""),
            "study_type":              design.get("studyType", ""),
            "intervention_name":       drug_interv.get("name"),
            "intervention_type":       drug_interv.get("type"),
            "condition":               condition,
            "sponsor":                 sponsor_name,
            "start_date":              start_date,
            "completion_date":         completion_date,
            "primary_completion_date": primary_completion_date,
            "enrollment":              enrollment,
        }

    except Exception as exc:
        logger.debug(f"study 파싱 오류: {exc}")
        return None


# ─── CT.gov REST API 클라이언트 ──────────────────────────────────────────────

class ClinicalTrialsClient:
    """ClinicalTrials.gov REST API v2 클라이언트.

    인증 불필요. 두 가지 검색 모드를 지원한다:
      1. 개입명(intervention)으로 검색: 약물명 기반 임상시험 탐색
      2. 스폰서명(sponsor)으로 검색: 기업 파이프라인 전체 수집

    주의: filter.phase 파라미터는 CT.gov API v2에서 미지원(HTTP 400).
    대신 post-filter(min_phase_order)로 필터링한다.

    사용 예:
        with ClinicalTrialsClient() as ct:
            studies = ct.search_by_sponsor("AbbVie", min_phase_order=4)
            # Phase 2+ (order>=4) 임상시험만 반환
    """

    def __init__(self, base_url: str = CTGOV_BASE_URL):
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(
            timeout=DEFAULT_TIMEOUT,
            headers={
                "Accept":     "application/json",
                "User-Agent": "PatentCliffIntelligence/1.0 (laplace-partners.com)",
            },
            follow_redirects=True,
        )

    def close(self):
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    # ── 내부 유틸리티 ────────────────────────────────────────────────────

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=20))
    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        """GET 요청을 전송하고 JSON을 반환한다. rate limit 준수."""
        time.sleep(RATE_LIMIT_DELAY)
        url    = f"{self.base_url}/{path.lstrip('/')}"
        params = {**(params or {}), "format": "json"}
        try:
            resp = self._http.get(url, params=params)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as exc:
            logger.warning(
                f"ClinicalTrials HTTP {exc.response.status_code}: "
                f"{url} params={params}"
            )
            raise
        except httpx.RequestError as exc:
            logger.warning(f"ClinicalTrials 연결 오류: {exc}")
            raise

    def _search_studies(
        self,
        params: dict,
        *,
        min_phase_order: int = 0,
        max_results: int = MAX_RESULTS,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> list[dict]:
        """CT.gov v2 studies 엔드포인트를 페이지네이션으로 수집한다.

        Args:
            params:           기본 쿼리 파라미터 (format 제외)
            min_phase_order:  최소 Phase 순서 값 (PHASE_ORDER 기준)
                              0=제한없음, 3=Phase1+, 4=Phase2+, 5=Phase3+
            max_results:      최대 수집 수 (무한 루프 방지)
            page_size:        페이지당 결과 수 (최대 1000)

        Returns:
            파싱된 study dict 목록 (None 제외)
        """
        base_params = {
            **params,
            "pageSize": min(page_size, 1000),
        }

        all_parsed: list[dict] = []
        page_token: Optional[str] = None
        page_num = 0

        while len(all_parsed) < max_results:
            req_params = dict(base_params)
            if page_token:
                req_params["pageToken"] = page_token

            try:
                data = self._get("studies", params=req_params)
            except Exception as exc:
                logger.warning(f"ClinicalTrials 검색 실패 (page {page_num}): {exc}")
                break

            studies_raw = data.get("studies", [])
            if not studies_raw:
                break

            for raw in studies_raw:
                parsed = _parse_study(raw)
                if parsed is None:
                    continue
                # Phase post-filter
                if min_phase_order > 0:
                    phase_ord = _phase_min_order(parsed["phase"])
                    if phase_ord < min_phase_order:
                        continue
                all_parsed.append(parsed)

            page_token = data.get("nextPageToken")
            page_num  += 1

            if not page_token:
                break

            logger.debug(
                f"  ClinicalTrials 페이지 {page_num}: "
                f"누적 {len(all_parsed)}건 수집"
            )

        return all_parsed[:max_results]

    # ── 공개 검색 API ─────────────────────────────────────────────────────

    def search_by_sponsor(
        self,
        sponsor_name: str,
        *,
        statuses: Optional[list[str]] = None,
        min_phase_order: int = 0,
        max_results: int = MAX_RESULTS,
    ) -> list[dict]:
        """스폰서(기업명)로 임상시험을 검색한다.

        Args:
            sponsor_name:    검색할 기업명 (예: "AbbVie", "삼성바이오에피스")
            statuses:        대상 임상 상태 목록 (기본: RELEVANT_STATUSES)
            min_phase_order: 최소 Phase 순서 값 (4=Phase2+, 5=Phase3+)
            max_results:     최대 반환 수

        Returns:
            파싱된 임상시험 딕셔너리 목록
        """
        statuses = statuses or RELEVANT_STATUSES
        params: dict = {
            "query.spons":         sponsor_name,
            "filter.overallStatus": ",".join(statuses),
        }
        logger.info(f"ClinicalTrials 스폰서 검색: {sponsor_name!r}")
        results = self._search_studies(
            params,
            min_phase_order=min_phase_order,
            max_results=max_results,
        )
        logger.info(
            f"  → {len(results)}건 수집 "
            f"(phase_order>={min_phase_order})"
        )
        return results

    def search_by_intervention(
        self,
        drug_name: str,
        *,
        statuses: Optional[list[str]] = None,
        min_phase_order: int = 0,
        max_results: int = 500,
    ) -> list[dict]:
        """약물명(intervention)으로 임상시험을 검색한다.

        Args:
            drug_name:       검색할 약물명 (예: "adalimumab biosimilar")
            statuses:        대상 임상 상태 목록 (기본: RELEVANT_STATUSES)
            min_phase_order: 최소 Phase 순서 값
            max_results:     최대 반환 수

        Returns:
            파싱된 임상시험 딕셔너리 목록
        """
        statuses = statuses or RELEVANT_STATUSES
        params: dict = {
            "query.intr":          drug_name,
            "filter.overallStatus": ",".join(statuses),
        }
        logger.info(f"ClinicalTrials 개입명 검색: {drug_name!r}")
        results = self._search_studies(
            params,
            min_phase_order=min_phase_order,
            max_results=max_results,
        )
        logger.info(f"  → {len(results)}건 수집")
        return results


# ─── DB 연동 함수 ────────────────────────────────────────────────────────────

def upsert_trial(
    db: Session,
    trial_data: dict,
    company_id: Optional[str] = None,
) -> None:
    """임상시험 레코드를 clinical_trials 테이블에 upsert한다.

    Args:
        db:         SQLAlchemy 세션
        trial_data: _parse_study() 반환 딕셔너리
        company_id: 매핑할 기업 ID (companies 테이블 FK), 없으면 None
    """
    record = {
        **trial_data,
        "company_id": company_id,
        "updated_at": datetime.utcnow(),
    }

    stmt = pg_insert(ClinicalTrial).values([record])
    stmt = stmt.on_conflict_do_update(
        index_elements=["nct_id"],
        set_={
            "brief_title":             stmt.excluded.brief_title,
            "phase":                   stmt.excluded.phase,
            "overall_status":          stmt.excluded.overall_status,
            "study_type":              stmt.excluded.study_type,
            "intervention_name":       stmt.excluded.intervention_name,
            "intervention_type":       stmt.excluded.intervention_type,
            "condition":               stmt.excluded.condition,
            "sponsor":                 stmt.excluded.sponsor,
            "company_id":              stmt.excluded.company_id,
            "start_date":              stmt.excluded.start_date,
            "completion_date":         stmt.excluded.completion_date,
            "primary_completion_date": stmt.excluded.primary_completion_date,
            "enrollment":              stmt.excluded.enrollment,
            "updated_at":              stmt.excluded.updated_at,
        },
    )
    db.execute(stmt)


def get_company_trials(
    db: Session,
    company_id: str,
    *,
    min_phase_order: int = 0,
    active_only: bool = False,
) -> list[ClinicalTrial]:
    """특정 기업의 임상시험 목록을 반환한다.

    Args:
        db:              SQLAlchemy 세션
        company_id:      기업 ID
        min_phase_order: 최소 Phase 순서 (4=Phase2+)
        active_only:     True이면 진행 중 임상만 반환

    Returns:
        ClinicalTrial 인스턴스 목록
    """
    query = db.query(ClinicalTrial).filter(
        ClinicalTrial.company_id == company_id
    )
    if active_only:
        active_statuses = ["Recruiting", "Active, not recruiting", "Enrolling by invitation"]
        query = query.filter(ClinicalTrial.overall_status.in_(active_statuses))

    trials = query.all()

    if min_phase_order > 0:
        trials = [t for t in trials if _phase_min_order(t.phase or "") >= min_phase_order]

    return trials


def get_best_phase(db: Session, company_id: str) -> Optional[str]:
    """기업의 가장 높은 임상 단계를 반환한다.

    Stage 3 commercial_scorer.py에서 임상 단계 점수 산출 시 사용.

    Returns:
        "Phase 4" / "Phase 3" / "Phase 2" / "Phase 1" / "N/A" / None
        None이면 등록된 임상시험 없음
    """
    trials = get_company_trials(db, company_id)
    if not trials:
        return None

    return max(
        (t.phase for t in trials if t.phase),
        key=lambda p: PHASE_ORDER.get(p, 0),
        default=None,
    )


def get_clinical_stage_label(
    db: Session,
    company_id: str,
    drug_name: Optional[str] = None,
) -> str:
    """Stage 3 점수표 키 (설계 문서 3-1)를 반환한다.

    CLINICAL_STAGE_SCORES 딕셔너리의 키와 대응된다:
        "approved" / "phase_3_done" / "phase_3" / "phase_2_done" /
        "phase_2" / "phase_1" / "preclinical" / "unknown"

    Args:
        db:         SQLAlchemy 세션
        company_id: 기업 ID
        drug_name:  특정 약물로 필터링 (None이면 전체 파이프라인)

    Returns:
        임상 단계 레이블 문자열
    """
    query = db.query(ClinicalTrial).filter(
        ClinicalTrial.company_id == company_id
    )
    if drug_name:
        query = query.filter(
            ClinicalTrial.intervention_name.ilike(f"%{drug_name}%")
        )

    trials = query.all()
    if not trials:
        return "unknown"

    # 최고 Phase 단계를 구하고, 그 단계의 trial 중 COMPLETED가 있으면 _done
    best_order = max(PHASE_ORDER.get(t.phase or "", 0) for t in trials)
    top_trials = [t for t in trials if PHASE_ORDER.get(t.phase or "", 0) == best_order]
    phase      = top_trials[0].phase or "N/A"
    completed  = any(
        (t.overall_status or "").upper() in ("COMPLETED", "TERMINATED")
        for t in top_trials
    )

    mapping = {
        ("Phase 4",       False): "approved",
        ("Phase 4",       True):  "approved",
        ("Phase 3",       True):  "phase_3_done",
        ("Phase 3",       False): "phase_3",
        ("Phase 2",       True):  "phase_2_done",
        ("Phase 2",       False): "phase_2",
        ("Phase 1",       False): "phase_1",
        ("Phase 1",       True):  "phase_1",
        ("Early Phase 1", False): "phase_1",
        ("Early Phase 1", True):  "phase_1",
        ("N/A",           False): "preclinical",
        ("N/A",           True):  "preclinical",
    }
    return mapping.get((phase, completed), "unknown")


# ─── 수집 파이프라인 함수 ────────────────────────────────────────────────────

def enrich_by_sponsor(
    db: Session,
    sponsors: list[tuple[str, Optional[str]]],
    *,
    min_phase_order: int = 4,   # Phase 2+ (order=4)
    client: Optional[ClinicalTrialsClient] = None,
) -> dict:
    """스폰서(기업) 목록의 임상시험 파이프라인을 수집하고 DB에 저장한다.

    Args:
        db:              SQLAlchemy 세션
        sponsors:        (sponsor_name, company_id) 튜플 목록
                         company_id는 companies 테이블의 FK; 없으면 None
        min_phase_order: 최소 Phase 순서 (기본값 4 = Phase 2+)
        client:          기존 ClinicalTrialsClient 재사용 시 전달

    Returns:
        dict: total_sponsors, total_trials, upserted, errors

    Example:
        sponsors = [("AbbVie", None), ("Samsung Bioepis", "KR-SBIO-001")]
        stats = enrich_by_sponsor(db, sponsors, min_phase_order=4)
    """
    stats = {
        "total_sponsors": len(sponsors),
        "total_trials":   0,
        "upserted":       0,
        "errors":         0,
    }
    own_client = client is None
    _client    = client or ClinicalTrialsClient()

    try:
        for sponsor_name, company_id in sponsors:
            try:
                trials = _client.search_by_sponsor(
                    sponsor_name,
                    min_phase_order=min_phase_order,
                )
                stats["total_trials"] += len(trials)

                for trial_data in trials:
                    try:
                        upsert_trial(db, trial_data, company_id=company_id)
                        stats["upserted"] += 1
                    except Exception as exc:
                        logger.warning(
                            f"upsert 실패 ({trial_data.get('nct_id')}): {exc}"
                        )
                        stats["errors"] += 1
                        db.rollback()
                        continue

                db.commit()
                logger.info(
                    f"  {sponsor_name}: {len(trials)}건 저장 "
                    f"(company_id={company_id})"
                )

            except Exception as exc:
                db.rollback()
                logger.warning(f"스폰서 수집 실패 ({sponsor_name!r}): {exc}")
                stats["errors"] += 1

    finally:
        if own_client:
            _client.close()

    logger.info(
        f"스폰서 수집 완료 | "
        f"sponsors={stats['total_sponsors']}, "
        f"trials={stats['total_trials']}, "
        f"upserted={stats['upserted']}, "
        f"errors={stats['errors']}"
    )
    return stats


def enrich_by_intervention(
    db: Session,
    drug_names: list[str],
    *,
    min_phase_order: int = 0,
    client: Optional[ClinicalTrialsClient] = None,
) -> dict:
    """약물명(intervention) 목록으로 임상시험을 검색하고 DB에 저장한다.

    company_id는 설정되지 않는다 (스폰서 매핑은 enrich_by_sponsor 사용).
    주로 특정 약물에 대한 경쟁 파이프라인 현황 파악용.

    Args:
        db:              SQLAlchemy 세션
        drug_names:      검색할 약물명 목록
        min_phase_order: 최소 Phase 순서
        client:          기존 클라이언트 재사용 시 전달

    Returns:
        dict: total_drugs, total_trials, upserted, errors
    """
    stats = {
        "total_drugs":  len(drug_names),
        "total_trials": 0,
        "upserted":     0,
        "errors":       0,
    }
    own_client = client is None
    _client    = client or ClinicalTrialsClient()

    try:
        for drug_name in drug_names:
            try:
                trials = _client.search_by_intervention(
                    drug_name,
                    min_phase_order=min_phase_order,
                )
                stats["total_trials"] += len(trials)

                for trial_data in trials:
                    try:
                        upsert_trial(db, trial_data, company_id=None)
                        stats["upserted"] += 1
                    except Exception as exc:
                        logger.warning(
                            f"upsert 실패 ({trial_data.get('nct_id')}): {exc}"
                        )
                        stats["errors"] += 1
                        db.rollback()
                        continue

                db.commit()

            except Exception as exc:
                db.rollback()
                logger.warning(f"개입명 수집 실패 ({drug_name!r}): {exc}")
                stats["errors"] += 1

    finally:
        if own_client:
            _client.close()

    logger.info(
        f"개입명 수집 완료 | "
        f"drugs={stats['total_drugs']}, "
        f"trials={stats['total_trials']}, "
        f"upserted={stats['upserted']}, "
        f"errors={stats['errors']}"
    )
    return stats


def run(
    db: Session,
    *,
    drug_names: Optional[list[str]] = None,
    sponsors: Optional[list[tuple[str, Optional[str]]]] = None,
    min_phase_order: int = 4,
) -> dict:
    """ClinicalTrials.gov 수집 파이프라인 진입점 (run_pipeline.py 호환).

    두 수집 모드를 순서대로 실행한다:
      1. sponsors가 있으면 → enrich_by_sponsor()
      2. drug_names가 있으면 → enrich_by_intervention()

    Args:
        db:              SQLAlchemy 세션
        drug_names:      개입명 검색 약물 목록 (None이면 스킵)
        sponsors:        (sponsor_name, company_id) 튜플 목록 (None이면 스킵)
        min_phase_order: 최소 Phase 순서 (기본 4=Phase2+)

    Returns:
        stats 딕셔너리 (두 모드 합산)

    Example (adalimumab 시장 파이프라인 수집):
        from src.db.connection import SessionLocal
        from src.ingestion import clinical_trials as ct

        db = SessionLocal()
        stats = ct.run(db, drug_names=["adalimumab biosimilar"], min_phase_order=4)
        print(stats)
        db.close()
    """
    if not drug_names and not sponsors:
        logger.warning("ClinicalTrials run: drug_names와 sponsors 모두 비어 있습니다.")
        return {
            "total_sponsors": 0, "total_drugs": 0,
            "total_trials": 0, "upserted": 0, "errors": 0,
        }

    combined: dict = {
        "total_sponsors": 0, "total_drugs": 0,
        "total_trials": 0, "upserted": 0, "errors": 0,
    }

    with ClinicalTrialsClient() as client:
        if sponsors:
            logger.info(f"ClinicalTrials 스폰서 수집 시작: {len(sponsors)}개 기업")
            s_stats = enrich_by_sponsor(
                db, sponsors,
                min_phase_order=min_phase_order,
                client=client,
            )
            combined["total_sponsors"] += s_stats["total_sponsors"]
            combined["total_trials"]   += s_stats["total_trials"]
            combined["upserted"]       += s_stats["upserted"]
            combined["errors"]         += s_stats["errors"]

        if drug_names:
            logger.info(f"ClinicalTrials 개입명 수집 시작: {len(drug_names)}개 약물")
            d_stats = enrich_by_intervention(
                db, drug_names,
                min_phase_order=min_phase_order,
                client=client,
            )
            combined["total_drugs"]  += d_stats["total_drugs"]
            combined["total_trials"] += d_stats["total_trials"]
            combined["upserted"]     += d_stats["upserted"]
            combined["errors"]       += d_stats["errors"]

    logger.info(f"ClinicalTrials 전체 완료: {combined}")
    return combined
