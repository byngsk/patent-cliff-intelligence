"""ChEMBL API 연동 모듈.

EBI ChEMBL REST API를 통해 약물 MOA(작용기전), 타겟 단백질,
임상 단계, ATC 코드 정보를 수집하여 drug_targets 테이블에 캐싱한다.

활용 위치:
  - Stage 1 필터 B: expand_by_moa() — 동일 MOA/타겟 계열 대체 약물 탐지
  - Stage 3 상업성 평가: therapeutic_area 분류 보완 (ATC 코드 기반)

API 정보:
  - 엔드포인트: https://www.ebi.ac.uk/chembl/api/data/
  - 인증: 불필요 (오픈 API)
  - Rate limit: 명시적 제한 없음 (polite use 권장 — 0.3s 간격)
  - 문서: https://www.ebi.ac.uk/chembl/api/data/docs
"""

import time
from datetime import datetime
from typing import Optional

import httpx
from loguru import logger
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from tenacity import retry, stop_after_attempt, wait_exponential

from ..db.models import DrugTarget

# ─── 상수 ───────────────────────────────────────────────────────────────────

CHEMBL_BASE_URL = "https://www.ebi.ac.uk/chembl/api/data"
RATE_LIMIT_DELAY = 0.35   # seconds between requests (polite)
DEFAULT_TIMEOUT  = 30     # seconds

# ATC 코드 → 치료영역 매핑 (Stage 3 시장규모 점수 연결용)
ATC_TO_THERAPEUTIC_AREA: dict[str, str] = {
    "L01": "oncology",
    "L04": "immunology",
    "C":   "cardiovascular",
    "N":   "neurology",
    "A10": "endocrinology",
    "J":   "infectious_disease",
    "N05": "psychiatry",
    "N06": "psychiatry",
    "B":   "hematology",
    "A":   "gastroenterology",
    "R":   "pulmonology",
    "S":   "ophthalmology",
}


def _atc_to_area(atc_code: Optional[str]) -> Optional[str]:
    """ATC 코드(예: L04AB04)에서 치료영역 문자열을 추론한다.

    더 구체적인 prefix(긴 것)를 먼저 매칭하여 오분류를 방지한다.
    예: "N05AH04" → "N05" 먼저 매칭 → psychiatry (NOT neurology)
        "A10BK01" → "A10" 먼저 매칭 → endocrinology (NOT gastroenterology)
    """
    if not atc_code:
        return None
    code = atc_code.upper()
    # prefix를 길이 내림차순으로 정렬하여 더 구체적인 것 우선 체크
    for prefix in sorted(ATC_TO_THERAPEUTIC_AREA, key=len, reverse=True):
        if code.startswith(prefix):
            return ATC_TO_THERAPEUTIC_AREA[prefix]
    return None


def _normalize_drug_name(name: str) -> str:
    """약물명을 DB PK로 사용하기 위해 소문자+스트립 정규화한다."""
    return name.strip().lower()


# ─── ChEMBL REST API 클라이언트 ─────────────────────────────────────────────

class ChEMBLClient:
    """ChEMBL REST API 클라이언트.

    인증 불필요. JSON 응답을 파싱해 구조화된 딕셔너리로 반환한다.
    각 메서드는 독립적으로 호출 가능하며, get_drug_info()가
    가장 편리한 원스톱 인터페이스다.

    사용 예:
        with ChEMBLClient() as client:
            info = client.get_drug_info("adalimumab")
            # {'chembl_id': 'CHEMBL1201572',
            #  'mechanism_of_action': 'Tumor necrosis factor inhibitor',
            #  'target_chembl_id': 'CHEMBL1862',
            #  'target_name': 'Tumor necrosis factor', ...}
    """

    def __init__(self, base_url: str = CHEMBL_BASE_URL):
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(
            timeout=DEFAULT_TIMEOUT,
            headers={
                "Accept": "application/json",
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

    # ── 내부 유틸리티 ─────────────────────────────────────────────────────

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=20))
    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        """GET 요청을 전송하고 JSON을 반환한다. rate limit 준수."""
        time.sleep(RATE_LIMIT_DELAY)
        url = f"{self.base_url}/{path.lstrip('/')}"
        params = {**(params or {}), "format": "json"}
        try:
            resp = self._http.get(url, params=params)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as e:
            logger.warning(f"ChEMBL HTTP {e.response.status_code}: {url} {params}")
            raise
        except httpx.RequestError as e:
            logger.warning(f"ChEMBL 연결 오류: {e}")
            raise

    # ── 공개 API ──────────────────────────────────────────────────────────

    def get_molecule_by_name(self, drug_name: str) -> Optional[dict]:
        """약물명으로 ChEMBL 분자 레코드를 조회한다.

        검색 순서:
          1. molecule_synonyms (trade name, INN 등 synonym 목록)
          2. pref_name (ChEMBL 공식 약물명)

        여러 결과가 나올 경우 max_phase(임상 단계)가 높은 것을 반환한다.

        Args:
            drug_name: 조회할 약물명 (예: "adalimumab", "HUMIRA")

        Returns:
            ChEMBL molecule 딕셔너리, 없으면 None
        """
        for query_field, query_value in [
            # ChEMBL API v2 정확한 synonym 필드명
            ("molecule_synonyms__molecule_synonym__iexact", drug_name),
            ("pref_name__iexact", drug_name.upper()),
        ]:
            try:
                data = self._get("molecule", params={query_field: query_value, "limit": 10})
                molecules = data.get("molecules", [])
                if molecules:
                    # max_phase 내림차순 정렬 후 첫 번째 반환
                    return max(molecules, key=lambda m: m.get("max_phase") or 0)
            except Exception as e:
                logger.debug(f"molecule 조회 실패 ({query_field}={query_value}): {e}")

        logger.info(f"ChEMBL: '{drug_name}' — 조회 결과 없음")
        return None

    def get_mechanisms(self, chembl_id: str) -> list[dict]:
        """ChEMBL ID로 MOA(작용기전) 정보를 조회한다.

        Args:
            chembl_id: 분자 ChEMBL ID (예: "CHEMBL1201572")

        Returns:
            mechanism 딕셔너리 목록
            [{'mechanism_of_action': 'Tumor necrosis factor inhibitor',
              'target_chembl_id': 'CHEMBL1862',
              'action_type': 'INHIBITOR', ...}]
        """
        try:
            data = self._get("mechanism", params={
                "molecule_chembl_id": chembl_id,
                "limit": 20,
            })
            return data.get("mechanisms", [])
        except Exception as e:
            logger.debug(f"mechanism 조회 실패 ({chembl_id}): {e}")
            return []

    def get_target_name(self, target_chembl_id: str) -> Optional[str]:
        """타겟 ChEMBL ID로 단백질/타겟 이름을 조회한다.

        Args:
            target_chembl_id: 타겟 ChEMBL ID (예: "CHEMBL1862")

        Returns:
            타겟 이름 문자열 (예: "Tumor necrosis factor"), 없으면 None
        """
        try:
            data = self._get(f"target/{target_chembl_id}")
            return data.get("pref_name")
        except Exception as e:
            logger.debug(f"target 조회 실패 ({target_chembl_id}): {e}")
            return None

    def get_molecules_by_target(
        self,
        target_chembl_id: str,
        min_phase: int = 1,
        limit: int = 100,
    ) -> list[str]:
        """동일 타겟을 대상으로 하는 약물들의 ChEMBL ID 목록을 반환한다.

        Stage 1 Filter B에서 동일 타겟 계열 대체 약물을 탐지할 때 사용.

        Args:
            target_chembl_id: 조회할 타겟 ChEMBL ID
            min_phase: 최소 임상 단계 필터 (기본값: 1 이상)
            limit: 최대 반환 수

        Returns:
            ChEMBL ID 문자열 목록
        """
        try:
            data = self._get("mechanism", params={
                "target_chembl_id": target_chembl_id,
                "limit": limit,
            })
            mechanisms = data.get("mechanisms", [])

            # molecule ChEMBL ID 추출 (중복 제거)
            seen: set[str] = set()
            result: list[str] = []
            for m in mechanisms:
                mid = m.get("molecule_chembl_id")
                if mid and mid not in seen:
                    seen.add(mid)
                    result.append(mid)
            return result
        except Exception as e:
            logger.debug(f"target 기반 molecule 조회 실패 ({target_chembl_id}): {e}")
            return []

    def get_drug_info(self, drug_name: str) -> dict:
        """약물명으로 ChEMBL 정보를 원스톱으로 조회한다.

        내부적으로 molecule → mechanism → target 순으로 API를 호출하며
        필요한 모든 필드를 하나의 딕셔너리로 반환한다.

        Args:
            drug_name: 조회할 약물명 (대소문자 무관)

        Returns:
            dict:
                drug_name         (str)         — 입력값 그대로
                chembl_id         (str|None)     — 예: "CHEMBL1201572"
                mechanism_of_action (str|None)   — 예: "Tumor necrosis factor inhibitor"
                target_chembl_id  (str|None)     — 예: "CHEMBL1862"
                target_name       (str|None)     — 예: "Tumor necrosis factor"
                drug_type         (str|None)     — "Antibody" / "Small molecule" 등
                max_phase         (int|None)     — 4=Approved
                atc_code          (str|None)     — 예: "L04AB04"
                therapeutic_area  (str|None)     — ATC에서 추론한 치료영역

        Notes:
            - molecule API: 1 call
            - mechanism API: 1 call (chembl_id 확보 시)
            - target API: 1 call (target_chembl_id 확보 시)
            - 총 최대 3 API 호출 / 약물
        """
        result: dict = {
            "drug_name":            drug_name,
            "chembl_id":            None,
            "mechanism_of_action":  None,
            "target_chembl_id":     None,
            "target_name":          None,
            "drug_type":            None,
            "max_phase":            None,
            "atc_code":             None,
            "therapeutic_area":     None,
        }

        # ── Step 1: molecule 조회 ─────────────────────────────────────────
        molecule = self.get_molecule_by_name(drug_name)
        if not molecule:
            return result

        chembl_id = molecule.get("molecule_chembl_id")
        result["chembl_id"]  = chembl_id
        result["drug_type"]  = molecule.get("molecule_type")
        result["max_phase"]  = molecule.get("max_phase")

        # ATC 코드: 리스트의 첫 번째 항목
        atc_list = molecule.get("atc_classifications") or []
        if atc_list:
            result["atc_code"] = atc_list[0]
            result["therapeutic_area"] = _atc_to_area(atc_list[0])

        # ── Step 2: mechanism 조회 ────────────────────────────────────────
        if chembl_id:
            mechanisms = self.get_mechanisms(chembl_id)
            if mechanisms:
                # disease_efficacy=True인 것 우선, 없으면 첫 번째
                primary = next(
                    (m for m in mechanisms if m.get("disease_efficacy")),
                    mechanisms[0],
                )
                result["mechanism_of_action"] = primary.get("mechanism_of_action")
                result["target_chembl_id"]    = primary.get("target_chembl_id")

        # ── Step 3: target 이름 조회 ──────────────────────────────────────
        if result["target_chembl_id"]:
            result["target_name"] = self.get_target_name(result["target_chembl_id"])

        logger.info(
            f"ChEMBL 조회: {drug_name!r} → {chembl_id} | "
            f"MOA: {result['mechanism_of_action']} | "
            f"Target: {result['target_name']} | "
            f"Phase: {result['max_phase']}"
        )
        return result


# ─── DB 연동 함수 ────────────────────────────────────────────────────────────

def upsert_drug_target(db: Session, info: dict) -> None:
    """get_drug_info() 결과를 drug_targets 테이블에 upsert한다.

    ChEMBL API는 max_phase를 float(4.0)으로 반환하므로 int()로 변환한다.
    """
    raw_phase = info.get("max_phase")
    # ChEMBL API는 max_phase를 '4.0' 같은 float 문자열로 반환할 수 있으므로
    # float() → int() 2단계 변환으로 안전하게 처리한다
    max_phase_int = int(float(raw_phase)) if raw_phase is not None else None

    record = {
        "drug_name":            _normalize_drug_name(info["drug_name"]),
        "chembl_id":            info.get("chembl_id"),
        "mechanism_of_action":  info.get("mechanism_of_action"),
        "target_chembl_id":     info.get("target_chembl_id"),
        "target_name":          info.get("target_name"),
        "drug_type":            info.get("drug_type"),
        "max_phase":            max_phase_int,
        "atc_code":             info.get("atc_code"),
        "updated_at":           datetime.utcnow(),
    }

    stmt = pg_insert(DrugTarget).values([record])
    stmt = stmt.on_conflict_do_update(
        index_elements=["drug_name"],
        set_={
            "chembl_id":            stmt.excluded.chembl_id,
            "mechanism_of_action":  stmt.excluded.mechanism_of_action,
            "target_chembl_id":     stmt.excluded.target_chembl_id,
            "target_name":          stmt.excluded.target_name,
            "drug_type":            stmt.excluded.drug_type,
            "max_phase":            stmt.excluded.max_phase,
            "atc_code":             stmt.excluded.atc_code,
            "updated_at":           stmt.excluded.updated_at,
        },
    )
    db.execute(stmt)


def get_cached(db: Session, drug_name: str) -> Optional[DrugTarget]:
    """drug_targets 테이블에서 캐시된 정보를 반환한다."""
    key = _normalize_drug_name(drug_name)
    return db.query(DrugTarget).filter(DrugTarget.drug_name == key).first()


def get_moa_peers(db: Session, drug_name: str) -> list[DrugTarget]:
    """동일 target_chembl_id를 가진 다른 약물들을 DB에서 조회한다.

    Stage 1 Filter B (expand_by_moa) 에서 호출됨.

    Returns:
        drug_name과 동일 타겟을 가진 DrugTarget 목록 (자기 자신 제외)
    """
    anchor = get_cached(db, drug_name)
    if not anchor or not anchor.target_chembl_id:
        logger.debug(f"get_moa_peers: '{drug_name}' 캐시 없거나 target 없음")
        return []

    key = _normalize_drug_name(drug_name)
    peers = (
        db.query(DrugTarget)
        .filter(
            DrugTarget.target_chembl_id == anchor.target_chembl_id,
            DrugTarget.drug_name != key,
        )
        .all()
    )
    logger.debug(f"get_moa_peers: '{drug_name}' → target={anchor.target_chembl_id}, peers={len(peers)}")
    return peers


# ─── 메인 수집 함수 ──────────────────────────────────────────────────────────

def enrich_drug_targets(
    db: Session,
    drug_names: list[str],
    *,
    force_refresh: bool = False,
    client: Optional[ChEMBLClient] = None,
) -> dict:
    """약물명 목록에 대해 ChEMBL 정보를 수집하고 DB에 저장한다.

    이미 캐싱된 약물은 force_refresh=True가 아니면 건너뛴다.

    Args:
        db:            SQLAlchemy 세션
        drug_names:    수집 대상 약물명 목록
        force_refresh: True이면 캐시 무시하고 재조회
        client:        기존 ChEMBLClient 재사용 시 전달 (없으면 내부 생성)

    Returns:
        dict:
            total     (int) — 입력 약물 수
            cached    (int) — 캐시 히트 수 (스킵)
            fetched   (int) — API 호출 후 저장 수
            not_found (int) — ChEMBL에 없는 약물 수
            errors    (int) — 오류 발생 수

    Example:
        stats = enrich_drug_targets(db, ["adalimumab", "etanercept", "infliximab"])
        # → {'total': 3, 'cached': 0, 'fetched': 3, 'not_found': 0, 'errors': 0}
    """
    stats = {"total": len(drug_names), "cached": 0, "fetched": 0, "not_found": 0, "errors": 0}
    own_client = client is None
    _client = client or ChEMBLClient()

    try:
        for drug_name in drug_names:
            # ── 캐시 확인 ───────────────────────────────────────────────
            if not force_refresh and get_cached(db, drug_name):
                logger.debug(f"ChEMBL 캐시 히트: {drug_name}")
                stats["cached"] += 1
                continue

            # ── API 조회 ────────────────────────────────────────────────
            try:
                info = _client.get_drug_info(drug_name)

                if info["chembl_id"] is None:
                    stats["not_found"] += 1
                    # 빈 레코드도 저장해 두어 재조회 방지
                    upsert_drug_target(db, info)
                    db.commit()
                    continue

                upsert_drug_target(db, info)
                db.commit()
                stats["fetched"] += 1

            except Exception as e:
                db.rollback()
                logger.warning(f"ChEMBL 수집 실패 ({drug_name}): {e}")
                stats["errors"] += 1

    finally:
        if own_client:
            _client.close()

    logger.info(
        f"ChEMBL 수집 완료 | "
        f"total={stats['total']}, cached={stats['cached']}, "
        f"fetched={stats['fetched']}, not_found={stats['not_found']}, "
        f"errors={stats['errors']}"
    )
    return stats


def run(
    db: Session,
    drug_names: list[str],
    *,
    force_refresh: bool = False,
) -> dict:
    """ChEMBL 수집 파이프라인 진입점 (run_pipeline.py 호환 인터페이스).

    Args:
        db:            SQLAlchemy 세션
        drug_names:    수집할 약물명 목록
        force_refresh: 캐시 무시 여부 (기본: False)

    Returns:
        enrich_drug_targets() 통계 딕셔너리

    Example (adalimumab 단독 테스트):
        from src.db.connection import SessionLocal
        from src.ingestion import chembl

        db = SessionLocal()
        stats = chembl.run(db, ["adalimumab"])
        print(stats)
        db.close()
    """
    if not drug_names:
        logger.warning("ChEMBL run: drug_names 목록이 비어 있습니다.")
        return {"total": 0, "cached": 0, "fetched": 0, "not_found": 0, "errors": 0}

    logger.info(f"ChEMBL 수집 시작: {len(drug_names)}개 약물")
    return enrich_drug_targets(db, drug_names, force_refresh=force_refresh)
