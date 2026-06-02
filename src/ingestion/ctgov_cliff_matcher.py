"""ClinicalTrials.gov × Patent Cliff 매칭 모듈.

만료 예정 블록버스터 약물을 CT.gov에서 검색하여,
해당 약물의 바이오시밀러·개량제·후속 약물을 개발 중인
국내 기업을 자동으로 발굴한다.

로직:
  1. patent_cliff_scores (High priority) + patents → 상위 만료 약물 추출
  2. 각 약물명으로 CT.gov intervention 검색
  3. 스폰서에서 한국 기업 필터링 (한글 포함 또는 known KR 키워드)
  4. 기업-약물 매핑 생성 → companies 테이블 upsert
"""

import hashlib
import math
import re
from datetime import datetime
from typing import Optional

from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .clinical_trials import ClinicalTrialsClient, _parse_study, RELEVANT_STATUSES
from ..db.models import Company, ClinicalTrial


# ─── 한국 기업 판별 키워드 ────────────────────────────────────────────────────
# CT.gov에 등록된 한국 제약·바이오 기업의 영문 표기 패턴

KR_PHARMA_KEYWORDS = [
    # 대형 제약사
    "hanmi", "yuhan", "celltrion", "daewoong", "boryung",
    "chong kun dang", "ckd pharma", "dong-a", "donga st", "jw pharma",
    "jw pharmaceutical", "green cross", "gc biopharma", "gc pharma",
    "sk bioscience", "sk bio", "ildong", "il-dong", "handok",
    "hanlim", "kwangdong", "samjin", "daewon", "korea united pharm",
    # 바이오텍/스타트업
    "samsung bioepis", "medytox", "hugel", "alteogen",
    "olix", "abl bio", "ablbio", "gi innovation", "legochem",
    "voronoi", "oscotec", "crystal genomics", "hlb", "hlb life",
    "genexine", "inventage", "reyon", "hyundai bioscience", "st pharm",
    "bionote", "intron bio", "kolon tissue", "pharmaresearch",
    "aprogen", "helixmith", "neoimmunetech", "novomics",
    "bridge biotherapeutics", "inventisbio", "abion", "on-target",
    "aimed bio", "aiimed", "exosomplus", "nk max", "nkmax",
    "tiumbio", "genosco", "viromed", "genobio", "bioxcel",
    "cj healthcare", "cj bioscience", "inventis bio",
    # 학교/연구기관 (기업 맥락에서만 활용)
    "kaist", "postech",
]


def _is_korean_sponsor(name: str, known_kr_names_en: set[str] = None) -> bool:
    """스폰서명이 한국 기업인지 판단.

    판별 기준 (우선순위 순):
      1. 한글 문자 포함 여부
      2. DB의 known KR 기업 영문명과 매칭
      3. 알려진 KR 제약·바이오 키워드 포함
    """
    if not name:
        return False

    # 1. 한글 포함
    if any("\uAC00" <= c <= "\uD7A3" for c in name):
        return True

    name_lower = name.lower()

    # 2. DB의 known KR 기업 영문명
    if known_kr_names_en:
        for kr_name in known_kr_names_en:
            if kr_name and len(kr_name) > 3 and kr_name.lower() in name_lower:
                return True

    # 3. KR 제약·바이오 키워드 (단어 경계 매칭으로 오매칭 방지)
    for kw in KR_PHARMA_KEYWORDS:
        # 3자 이하 키워드는 단어 경계(\b)로 매칭, 4자 이상은 부분 포함도 허용
        if len(kw) <= 3:
            if re.search(r'\b' + re.escape(kw) + r'\b', name_lower):
                return True
        else:
            if kw in name_lower:
                return True

    return False


# ─── DB 조회 함수 ─────────────────────────────────────────────────────────────

def get_cliff_drug_list(
    db: Session,
    *,
    min_cliff_score: float = 50,
    year_start: int = 2025,
    year_end: int = 2032,
    top_n: int = 100,
) -> list[dict]:
    """High priority cliff score 기반 상위 만료 약물 목록 추출.

    Returns:
        list of {api_name, brand_name, drug_id, therapeutic_area, cliff_score,
                 expiry_year}
    """
    sql = text("""
        SELECT DISTINCT ON (d.api_name)
            d.api_name,
            d.brand_name,
            d.drug_id,
            d.therapeutic_area,
            cs.cliff_score,
            EXTRACT(YEAR FROM p.expiry_date_effective)::int AS expiry_year
        FROM patents p
        JOIN drugs d ON d.drug_id = p.drug_id
        JOIN patent_cliff_scores cs
            ON cs.therapeutic_area = d.therapeutic_area
            AND cs.year = EXTRACT(YEAR FROM p.expiry_date_effective)::int
        WHERE p.country = 'US'
          AND p.expiry_date_effective BETWEEN :y_start AND :y_end
          AND d.api_name IS NOT NULL
          AND cs.cliff_score >= :min_score
        ORDER BY d.api_name, cs.cliff_score DESC
        LIMIT :top_n
    """)
    rows = db.execute(sql, {
        "y_start": f"{year_start}-01-01",
        "y_end":   f"{year_end}-12-31",
        "min_score": min_cliff_score,
        "top_n": top_n,
    }).fetchall()

    return [
        {
            "api_name":         r[0],
            "brand_name":       r[1],
            "drug_id":          r[2],
            "therapeutic_area": r[3],
            "cliff_score":      float(r[4]),
            "expiry_year":      r[5],
        }
        for r in rows
        if r[0]
    ]


def _get_known_kr_names_en(db: Session) -> set[str]:
    """companies 테이블에서 영문 기업명 목록을 가져온다."""
    rows = db.execute(
        text("SELECT name_en FROM companies WHERE country='KR' AND name_en IS NOT NULL")
    ).fetchall()
    return {r[0].strip() for r in rows if r[0] and r[0].strip()}


# ─── CT.gov 검색 ─────────────────────────────────────────────────────────────

def _search_drug_on_ctgov(
    drug_name: str,
    client: ClinicalTrialsClient,
    min_phase_order: int = 0,
) -> list[dict]:
    """약물명으로 CT.gov에서 임상시험을 검색한다.

    소분자는 약물명 그대로, 바이오로직스는 'biosimilar' 접미사도 추가 시도.

    Returns:
        파싱된 study dict 목록
    """
    results = client.search_by_intervention(
        drug_name,
        statuses=RELEVANT_STATUSES,
        min_phase_order=min_phase_order,
        max_results=200,
    )

    # 바이오로직스(-mab, -cept, -kin 등)는 biosimilar 검색도 추가
    biologics_suffixes = ("mab", "cept", "kin", "tide", "ase", "gen")
    api_lower = drug_name.lower().split()[0]  # 첫 단어 기준
    if any(api_lower.endswith(s) for s in biologics_suffixes):
        biosim_results = client.search_by_intervention(
            f"{drug_name} biosimilar",
            statuses=RELEVANT_STATUSES,
            min_phase_order=min_phase_order,
            max_results=200,
        )
        # nct_id 기준 중복 제거
        seen = {r["nct_id"] for r in results}
        for r in biosim_results:
            if r["nct_id"] not in seen:
                results.append(r)
                seen.add(r["nct_id"])

    return results


# ─── 핵심 발굴 함수 ───────────────────────────────────────────────────────────

def discover_kr_companies(
    db: Session,
    *,
    min_cliff_score: float = 50,
    top_n_drugs: int = 100,
    min_phase_order: int = 0,
) -> list[dict]:
    """Patent Cliff 약물을 CT.gov에서 검색해 한국 기업을 발굴한다.

    Args:
        db:               SQLAlchemy 세션
        min_cliff_score:  최소 cliff score 임계값
        top_n_drugs:      검색할 상위 약물 수
        min_phase_order:  최소 임상 단계 (0=전체, 3=Phase1+, 4=Phase2+)

    Returns:
        list of {
            sponsor_name,          # CT.gov 스폰서명 (영문)
            cliff_drug_trials: [{  # 이 기업이 개발 중인 cliff 약물 목록
                drug_name, brand_name, therapeutic_area, cliff_score,
                phase, nct_id, overall_status
            }],
            pipeline_breadth,      # 타겟 cliff 약물 수
            best_phase,            # 가장 높은 임상 단계
            max_cliff_score,       # 가장 높은 관련 cliff score
        }
    """
    # 상위 cliff 약물 목록
    cliff_drugs = get_cliff_drug_list(
        db,
        min_cliff_score=min_cliff_score,
        top_n=top_n_drugs,
    )
    if not cliff_drugs:
        logger.warning("Cliff 약물 목록이 비어있습니다. cliff_scorer를 먼저 실행하세요.")
        return []

    logger.info(f"CT.gov 검색 대상 cliff 약물: {len(cliff_drugs)}개")

    # DB에서 known KR 기업 영문명 로드
    known_kr_names_en = _get_known_kr_names_en(db)

    # 기업별 집계: {sponsor_name: {drug_name: trial_info}}
    company_map: dict[str, dict] = {}

    PHASE_ORDER = {
        "Phase 4": 6, "Phase 3": 5, "Phase 2": 4,
        "Phase 1": 3, "Early Phase 1": 2, "N/A": 1,
    }

    with ClinicalTrialsClient() as client:
        for idx, drug in enumerate(cliff_drugs):
            api_name = drug["api_name"]
            # 복합제(A; B 형식)는 첫 번째 성분만 사용
            search_name = api_name.split(";")[0].strip().split()[0]

            try:
                studies = _search_drug_on_ctgov(
                    search_name, client, min_phase_order=min_phase_order
                )
            except Exception as e:
                logger.warning(f"CT.gov 검색 실패 [{api_name}]: {e}")
                continue

            for study in studies:
                sponsor = study.get("sponsor", "") or ""
                if not _is_korean_sponsor(sponsor, known_kr_names_en):
                    continue

                if sponsor not in company_map:
                    company_map[sponsor] = {}

                drug_key = api_name
                # 동일 약물에 여러 trial이 있으면 가장 높은 phase 유지
                existing = company_map[sponsor].get(drug_key)
                current_phase_order = PHASE_ORDER.get(
                    study.get("phase", "N/A"), 0
                )
                if existing is None or current_phase_order > PHASE_ORDER.get(
                    existing["phase"], 0
                ):
                    company_map[sponsor][drug_key] = {
                        "drug_name":        api_name,
                        "brand_name":       drug["brand_name"],
                        "therapeutic_area": drug["therapeutic_area"],
                        "cliff_score":      drug["cliff_score"],
                        "phase":            study.get("phase", "N/A"),
                        "nct_id":           study.get("nct_id"),
                        "overall_status":   study.get("overall_status"),
                    }

            if (idx + 1) % 10 == 0:
                logger.info(
                    f"  {idx+1}/{len(cliff_drugs)} 약물 처리 완료 "
                    f"(현재까지 발굴 기업: {len(company_map)}개)"
                )

    # 최종 결과 정리
    results = []
    for sponsor_name, drug_trials in company_map.items():
        trials = list(drug_trials.values())
        best_phase = max(
            trials, key=lambda t: PHASE_ORDER.get(t["phase"], 0)
        )["phase"]
        max_cliff_score = max(t["cliff_score"] for t in trials)

        results.append({
            "sponsor_name":     sponsor_name,
            "cliff_drug_trials": trials,
            "pipeline_breadth": len(trials),
            "best_phase":       best_phase,
            "max_cliff_score":  max_cliff_score,
        })

    # 파이프라인 넓이 × cliff_score 내림차순 정렬
    results.sort(
        key=lambda x: (x["pipeline_breadth"], x["max_cliff_score"]),
        reverse=True,
    )

    logger.info(
        f"CT.gov KR 기업 발굴 완료: {len(results)}개 "
        f"(총 {sum(r['pipeline_breadth'] for r in results)}개 약물 매핑)"
    )
    return results


# ─── companies 테이블 업데이트 ────────────────────────────────────────────────

def update_companies_from_ctgov(
    db: Session,
    discoveries: list[dict],
    kipris_client=None,
) -> dict:
    """발굴된 KR 기업 정보를 companies 테이블에 upsert한다.

    - 기존 기업(name_en 일치): investment_score, clinical_pipeline, therapeutic_areas 업데이트
    - 신규 기업: INSERT (영문명 그대로, 한글명은 추후 매핑)

    Returns:
        {inserted, updated, skipped}
    """
    from ..intelligence.company_matcher import compute_cliff_investment_score

    stats = {"inserted": 0, "updated": 0, "skipped": 0}

    # 기존 기업 영문명 → company_id 매핑
    existing = db.execute(
        text("SELECT company_id, name_en FROM companies WHERE country='KR'")
    ).fetchall()
    en_to_id: dict[str, str] = {
        r[1].lower(): r[0] for r in existing if r[1]
    }

    for disc in discoveries:
        sponsor_name = disc["sponsor_name"]
        trials = disc["cliff_drug_trials"]
        therapeutic_areas = list({t["therapeutic_area"] for t in trials if t["therapeutic_area"]})

        # investment_score 계산
        score = compute_cliff_investment_score(
            cliff_drug_trials=trials,
            pipeline_breadth=disc["pipeline_breadth"],
            patent_count=0,       # KIPRIS 연동 시 업데이트
            is_listed=False,
            founded_year=None,
        )

        # 기존 기업 여부 확인 (부분 매칭)
        matched_id = None
        sponsor_lower = sponsor_name.lower()
        for en_name_lower, cid in en_to_id.items():
            # 영문명이 서로 포함 관계이면 매칭 (예: "Hanmi" in "Hanmi Pharmaceutical Co., Ltd.")
            if en_name_lower in sponsor_lower or sponsor_lower in en_name_lower:
                matched_id = cid
                break

        if matched_id:
            # 기존 기업 업데이트
            db.execute(text("""
                UPDATE companies SET
                    clinical_pipeline   = TRUE,
                    therapeutic_areas   = :ta,
                    investment_score    = :score
                WHERE company_id = :cid
            """), {
                "ta":    therapeutic_areas,
                "score": score,
                "cid":   matched_id,
            })
            stats["updated"] += 1
        else:
            # 신규 기업 INSERT
            company_id = f"KR-CT-{hashlib.md5(sponsor_name.encode()).hexdigest()[:12]}"
            try:
                stmt = pg_insert(Company).values([{
                    "company_id":        company_id,
                    "name":              sponsor_name,   # 영문명 우선 (추후 KR명 매핑)
                    "name_en":           sponsor_name,
                    "country":           "KR",
                    "company_type":      "unknown",
                    "investment_score":  score,
                    "clinical_pipeline": True,
                    "therapeutic_areas": therapeutic_areas,
                }])
                stmt = stmt.on_conflict_do_update(
                    index_elements=["company_id"],
                    set_={
                        "clinical_pipeline":  True,
                        "therapeutic_areas":  stmt.excluded.therapeutic_areas,
                        "investment_score":   stmt.excluded.investment_score,
                    },
                )
                db.execute(stmt)
                stats["inserted"] += 1
            except Exception as e:
                logger.warning(f"기업 INSERT 실패 ({sponsor_name}): {e}")
                db.rollback()
                stats["skipped"] += 1
                continue

    db.commit()
    logger.info(
        f"companies 업데이트 완료 | "
        f"inserted={stats['inserted']}, updated={stats['updated']}, "
        f"skipped={stats['skipped']}"
    )
    return stats


def run(
    db: Session,
    *,
    min_cliff_score: float = 50,
    top_n_drugs: int = 100,
    min_phase_order: int = 0,
    kipris_client=None,
) -> dict:
    """CT.gov Cliff Matcher 파이프라인 진입점."""
    discoveries = discover_kr_companies(
        db,
        min_cliff_score=min_cliff_score,
        top_n_drugs=top_n_drugs,
        min_phase_order=min_phase_order,
    )
    if not discoveries:
        return {"discovered": 0, "inserted": 0, "updated": 0, "skipped": 0}

    stats = update_companies_from_ctgov(db, discoveries, kipris_client=kipris_client)
    stats["discovered"] = len(discoveries)
    return stats
