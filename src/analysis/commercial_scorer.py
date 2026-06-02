"""Stage 3 상업성 평가 (Commercial Viability Score, 최대 100점).

Stage 3 에서는 Stage 2 를 통과한 ~200건의 후보 특허에 대해
상업화 가능성을 4가지 지표로 평가하여 ~30건으로 압축한다.

┌──────────────────────────────────────────────────────────────────────┐
│ Stage 3 Commercial Viability Score (최대 100점)                      │
│                                                                      │
│ 3-1. 임상 단계 점수        0 ~ 40점  (ClinicalTrials.gov 파이프라인) │
│ 3-2. 시장 규모 점수        0 ~ 25점  (치료 영역별 글로벌 시장 규모)  │
│ 3-3. 특허 포트폴리오 두께  0 ~ 20점  (동일 IPC 계열 관련 특허 수)   │
│ 3-4. 특허 잔존 기간 점수   0 ~ 15점  (cliff 만료 이후 잔존 기간)     │
│                                                                      │
│ Stage 3 필터 기준: commercial_score >= 50점  → ~30건으로 압축        │
└──────────────────────────────────────────────────────────────────────┘
"""

from __future__ import annotations

from loguru import logger
from sqlalchemy.orm import Session

from ..db.models import ClinicalTrial, Company, Drug, Patent

# ─── 상수 ─────────────────────────────────────────────────────────────────────

DEFAULT_MIN_COMMERCIAL_SCORE: float = 50.0

# ── 3-1. 임상 단계 점수 ──────────────────────────────────────────────────────

CLINICAL_STAGE_SCORES: dict[str, float] = {
    "approved":      40.0,
    "phase_3_done":  38.0,
    "phase_3":       32.0,
    "phase_2_done":  25.0,
    "phase_2":       18.0,
    "phase_1":       10.0,
    "preclinical":    4.0,
    "unknown":        2.0,
}

# 단계 비교용 우선순위 (높을수록 더 진행된 임상 단계)
_PHASE_PRIORITY: dict[str, int] = {
    "approved":     8,
    "phase_3_done": 7,
    "phase_3":      6,
    "phase_2_done": 5,
    "phase_2":      4,
    "phase_1":      3,
    "preclinical":  2,
    "unknown":      1,
}

# ClinicalTrials.gov phase 문자열 → 내부 키
# (소문자 정규화 후 조회)
_PHASE_MAP: dict[str, str] = {
    # Phase 3 계열
    "phase 3":            "phase_3",
    "phase3":             "phase_3",
    "phase iii":          "phase_3",
    "phase 2/phase 3":    "phase_3",
    "phase 2/3":          "phase_3",
    "phase 2 / 3":        "phase_3",
    "phase ii/iii":       "phase_3",
    "phase ii / iii":     "phase_3",
    # Phase 2 계열
    "phase 2":            "phase_2",
    "phase2":             "phase_2",
    "phase ii":           "phase_2",
    "phase 1/phase 2":    "phase_2",
    "phase 1/2":          "phase_2",
    "phase 1 / 2":        "phase_2",
    "phase i/ii":         "phase_2",
    "phase i / ii":       "phase_2",
    # Phase 1 계열
    "phase 1":            "phase_1",
    "phase1":             "phase_1",
    "phase i":            "phase_1",
    # Preclinical / 해당 없음
    "phase 0":            "preclinical",
    "early phase 1":      "preclinical",
    "n/a":                "preclinical",
    "not applicable":     "preclinical",
}

# ── 3-2. 시장 규모 점수 ──────────────────────────────────────────────────────

# 치료 영역별 글로벌 시장 규모 (USD Bn, 2025 기준)
MARKET_SIZE_USD_BN: dict[str, float] = {
    "oncology":           180.0,
    "immunology":         130.0,
    "cardiovascular":      95.0,
    "neurology":           85.0,
    "endocrinology":       75.0,
    "infectious_disease":  60.0,
    "psychiatry":          55.0,
    "hematology":          45.0,
    "gastroenterology":    30.0,
    "pulmonology":         25.0,
    "ophthalmology":       20.0,
}

# 치료 영역 별칭 (다양한 표기 → MARKET_SIZE_USD_BN 키로 정규화)
_THERAPEUTIC_AREA_ALIASES: dict[str, str] = {
    # oncology
    "cancer":             "oncology",
    "tumor":              "oncology",
    "oncological":        "oncology",
    "antineoplastic":     "oncology",
    # immunology
    "autoimmune":         "immunology",
    "inflammation":       "immunology",
    "inflammatory":       "immunology",
    "rheumatology":       "immunology",
    "rheumatoid":         "immunology",
    "allergy":            "immunology",
    # cardiovascular
    "cardiology":         "cardiovascular",
    "cardiac":            "cardiovascular",
    "hypertension":       "cardiovascular",
    "heart":              "cardiovascular",
    "antihypertensive":   "cardiovascular",
    "atherosclerosis":    "cardiovascular",
    # neurology
    "neurological":       "neurology",
    "neuroscience":       "neurology",
    "cns":                "neurology",
    "central nervous":    "neurology",
    "alzheimer":          "neurology",
    "parkinson":          "neurology",
    "epilepsy":           "neurology",
    "migraine":           "neurology",
    # endocrinology
    "diabetes":           "endocrinology",
    "metabolic":          "endocrinology",
    "endocrine":          "endocrinology",
    "obesity":            "endocrinology",
    "thyroid":            "endocrinology",
    # infectious disease
    "infectious":         "infectious_disease",
    "antiviral":          "infectious_disease",
    "antibacterial":      "infectious_disease",
    "antibiotic":         "infectious_disease",
    "antimicrobial":      "infectious_disease",
    "hiv":                "infectious_disease",
    "covid":              "infectious_disease",
    "influenza":          "infectious_disease",
    # psychiatry
    "psychiatric":        "psychiatry",
    "mental":             "psychiatry",
    "depression":         "psychiatry",
    "anxiety":            "psychiatry",
    "schizophrenia":      "psychiatry",
    "antidepressant":     "psychiatry",
    # hematology
    "blood":              "hematology",
    "anemia":             "hematology",
    "coagulation":        "hematology",
    "anticoagulant":      "hematology",
    "thrombosis":         "hematology",
    # gastroenterology
    "gastrointestinal":   "gastroenterology",
    "gi":                 "gastroenterology",
    "ibd":                "gastroenterology",
    "crohn":              "gastroenterology",
    "ulcerative":         "gastroenterology",
    "hepatology":         "gastroenterology",
    # pulmonology
    "pulmonary":          "pulmonology",
    "respiratory":        "pulmonology",
    "asthma":             "pulmonology",
    "copd":               "pulmonology",
    "lung":               "pulmonology",
    # ophthalmology
    "ophthalmic":         "ophthalmology",
    "eye":                "ophthalmology",
    "ocular":             "ophthalmology",
    "retinal":            "ophthalmology",
    "macular":            "ophthalmology",
}


# ─── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _normalize_phase(phase_raw: str | None, overall_status: str | None) -> str:
    """ClinicalTrials.gov phase + status → 내부 단계 키 정규화.

    - overall_status == "Completed" 이고 phase_3 이면 → "phase_3_done"
    - overall_status == "Completed" 이고 phase_2 이면 → "phase_2_done"
    - 그 외: phase_raw 를 _PHASE_MAP 으로 변환
    - 알 수 없는 값: "unknown"

    Args:
        phase_raw:      ClinicalTrial.phase 값  (예: "Phase 2", "N/A")
        overall_status: ClinicalTrial.overall_status (예: "Completed")

    Returns:
        CLINICAL_STAGE_SCORES 키 중 하나 (예: "phase_2_done", "phase_1")
    """
    if not phase_raw:
        return "unknown"

    phase_key = _PHASE_MAP.get(phase_raw.lower().strip(), "unknown")

    # Completed 상태이면 상향 보정
    if overall_status and overall_status.lower() == "completed":
        if phase_key == "phase_3":
            return "phase_3_done"
        if phase_key == "phase_2":
            return "phase_2_done"

    return phase_key


def _normalize_therapeutic_area(area: str | None) -> str:
    """치료 영역 문자열 → MARKET_SIZE_USD_BN 키로 정규화.

    - 직접 일치 우선
    - 별칭 변환 (lower substring match)
    - 매칭 없으면 원본 lower 반환 (fallback → MARKET_SIZE_USD_BN 에 없으면 기본값 사용)

    Examples:
        "Oncology"              → "oncology"
        "Rheumatoid Arthritis"  → "immunology"
        "Type 2 Diabetes"       → "endocrinology"
        "Unknown Area"          → "unknown area"  (기본 시장 규모 적용)
    """
    if not area:
        return ""
    lower = area.lower().strip()
    # 직접 일치
    if lower in MARKET_SIZE_USD_BN:
        return lower
    # 별칭 부분 일치 (등록 순서대로 탐색 → 첫 번째 매칭 반환)
    for alias, canonical in _THERAPEUTIC_AREA_ALIASES.items():
        if alias in lower:
            return canonical
    return lower


# ─── 3-1. 임상 단계 점수 ─────────────────────────────────────────────────────

def get_clinical_stage(company_id: str, db: Session) -> str:
    """기업의 임상 파이프라인 최고 단계 조회.

    ClinicalTrial 테이블에서 해당 company_id 의 활성·완료 임상시험 중
    가장 높은 단계(priority 기준)를 반환한다.

    "Recruiting", "Active, not recruiting", "Active", "Completed" 상태만 포함.

    Returns:
        CLINICAL_STAGE_SCORES 의 키 중 하나. 데이터 없으면 "unknown".
    """
    active_statuses = (
        "Recruiting",
        "Active, not recruiting",
        "Active",
        "Completed",
    )
    trials = (
        db.query(ClinicalTrial)
        .filter(
            ClinicalTrial.company_id == company_id,
            ClinicalTrial.overall_status.in_(active_statuses),
        )
        .all()
    )

    if not trials:
        return "unknown"

    best_stage = "unknown"
    best_priority = _PHASE_PRIORITY["unknown"]

    for trial in trials:
        stage = _normalize_phase(trial.phase, trial.overall_status)
        priority = _PHASE_PRIORITY.get(stage, 1)
        if priority > best_priority:
            best_priority = priority
            best_stage = stage
            if best_stage == "approved":
                break  # 최고 단계 → 조기 종료

    return best_stage


def clinical_stage_score(stage: str) -> float:
    """임상 단계 키 → 점수 변환 (0~40점).

    CLINICAL_STAGE_SCORES 에 없는 값은 "unknown" 기본값(2점)을 반환한다.
    """
    return CLINICAL_STAGE_SCORES.get(stage, CLINICAL_STAGE_SCORES["unknown"])


# ─── 3-2. 시장 규모 점수 ─────────────────────────────────────────────────────

def get_therapeutic_area(cliff_patent: Patent, db: Session) -> str:
    """cliff patent 의 치료 영역 조회 (정규화된 MARKET_SIZE_USD_BN 키 반환).

    우선순위:
    1. cliff_patent.drug 관계 → drug.therapeutic_area
    2. drug_id 로 Drug 직접 DB 조회
    3. "" (알 수 없음 → market_size_score 에서 기본값 처리)
    """
    # 1) SQLAlchemy lazy-loaded relationship 시도
    try:
        if cliff_patent.drug and cliff_patent.drug.therapeutic_area:
            return _normalize_therapeutic_area(cliff_patent.drug.therapeutic_area)
    except Exception:
        pass

    # 2) drug_id 로 직접 조회
    if cliff_patent.drug_id:
        drug = db.query(Drug).filter(Drug.drug_id == cliff_patent.drug_id).first()
        if drug and drug.therapeutic_area:
            return _normalize_therapeutic_area(drug.therapeutic_area)

    return ""


def market_size_score(therapeutic_area: str) -> float:
    """치료 영역 → 시장 규모 점수 (0~25점).

    글로벌 시장 규모 기준 (MARKET_SIZE_USD_BN):
        ≥ 100 Bn USD → 25점
        ≥  50 Bn USD → 20점
        ≥  20 Bn USD → 14점
        ≥   5 Bn USD →  8점
        <  5 Bn USD  →  4점

    치료 영역 미지정/미매핑 시 기본 시장 규모 10 Bn USD 적용 → 8점.
    """
    size = MARKET_SIZE_USD_BN.get(therapeutic_area, 10.0)
    if size >= 100:  return 25.0
    if size >= 50:   return 20.0
    if size >= 20:   return 14.0
    if size >= 5:    return 8.0
    return 4.0


# ─── 3-3. 특허 포트폴리오 두께 ──────────────────────────────────────────────

def portfolio_thickness_score(candidate_patent: Patent, db: Session) -> float:
    """동일 IPC Subclass 계열 관련 특허 수 기반 포트폴리오 두께 점수 (0~20점).

    candidate_patent 양수인(assignee) 의 전체 특허 중
    candidate 와 IPC Subclass(4자리: A61K, C07K 등)가 겹치는 것을 계산한다.
    동일 양수인의 포트폴리오가 두꺼울수록 기술 역량과 방어력이 강하다고 판단.

    | 관련 특허 수 | 점수 |
    |---|---|
    | ≥ 15건 | 20점 |
    | 10~14건 | 16점 |
    |  5~ 9건 | 11점 |
    |  2~ 4건 |  6점 |
    |     1건 |  2점 |

    양수인 미지정 또는 IPC 없는 경우 2점(최솟값) 반환.
    """
    if not candidate_patent.assignee:
        return 2.0

    # candidate 의 IPC Subclass 집합 (4자리, 예: {"A61K", "C07K"})
    candidate_subclasses: set[str] = {
        code[:4]
        for code in (candidate_patent.ipc_codes or [])
        if len(code) >= 4
    }
    if not candidate_subclasses:
        return 2.0

    # 같은 양수인의 특허 조회 (IPC 배열이 NULL 이 아닌 것)
    same_assignee: list[Patent] = (
        db.query(Patent)
        .filter(
            Patent.assignee == candidate_patent.assignee,
            Patent.ipc_codes.isnot(None),
        )
        .all()
    )

    # Python-side: IPC Subclass 겹치는 특허 수 집계
    related_count: int = sum(
        1
        for p in same_assignee
        if any(
            code[:4] in candidate_subclasses
            for code in (p.ipc_codes or [])
            if len(code) >= 4
        )
    )

    if related_count >= 15:  return 20.0
    if related_count >= 10:  return 16.0
    if related_count >= 5:   return 11.0
    if related_count >= 2:   return 6.0
    return 2.0


# ─── 3-4. 특허 잔존 기간 점수 ───────────────────────────────────────────────

def remaining_life_score(candidate_patent: Patent, cliff_patent: Patent) -> float:
    """cliff 만료 이후 candidate 특허 잔존 기간 점수 (0~15점).

    대형 제약사 입장에서 cliff 만료 이후 candidate 를 라이센싱함으로써
    추가로 확보할 수 있는 보호 기간을 평가한다.

    delta = candidate.expiry_date_effective - cliff.expiry_date_effective

    | delta (년) | 점수 |
    |---|---|
    | ≥ 12년 | 15점 |
    | ≥  8년 | 12점 |
    | ≥  5년 |  8점 |
    | ≥  3년 |  4점 |
    | < 3년  |  1점 |

    만료일 미설정 → 1점 (데이터 없음).
    """
    cand_exp = candidate_patent.expiry_date_effective
    cliff_exp = cliff_patent.expiry_date_effective

    if not cand_exp or not cliff_exp:
        return 1.0

    delta_years: float = (cand_exp - cliff_exp).days / 365.0

    if delta_years >= 12:  return 15.0
    if delta_years >= 8:   return 12.0
    if delta_years >= 5:   return 8.0
    if delta_years >= 3:   return 4.0
    return 1.0


# ─── 기업 조회 헬퍼 ──────────────────────────────────────────────────────────

def find_company_by_assignee(assignee: str, db: Session) -> str | None:
    """특허 양수인 이름으로 기업 ID 를 조회한다 (exact match → ilike 폴백).

    1) 정확히 일치하는 기업명 (name 또는 name_en)
    2) 처음 30자로 부분 일치 (ilike)
    3) 없으면 None 반환

    Args:
        assignee: Patent.assignee 값 (예: "Hanmi Pharmaceutical Co., Ltd.")
        db:       DB 세션

    Returns:
        Company.company_id 또는 None
    """
    if not assignee:
        return None

    # 1) 정확 일치
    company = (
        db.query(Company)
        .filter(
            (Company.name == assignee) | (Company.name_en == assignee)
        )
        .first()
    )
    if company:
        return company.company_id

    # 2) 앞 30자로 부분 일치 (대소문자 무시)
    prefix = assignee[:30]
    company = (
        db.query(Company)
        .filter(
            Company.name.ilike(f"%{prefix}%") | Company.name_en.ilike(f"%{prefix}%")
        )
        .first()
    )
    return company.company_id if company else None


# ─── 종합 점수 ────────────────────────────────────────────────────────────────

def commercial_score(
    cliff_patent: Patent,
    candidate_patent: Patent,
    db: Session,
    company_id: str | None = None,
) -> tuple[float, dict]:
    """Stage 3 상업성 종합 점수 산출 (0~100점).

    4가지 하위 점수를 합산하여 최대 100점을 반환한다:
        3-1. clinical_stage_score   (0~40점)
        3-2. market_size_score      (0~25점)
        3-3. portfolio_thickness    (0~20점)
        3-4. remaining_life_score   (0~15점)

    Args:
        cliff_patent:     만료 특허 (치료 영역 출처)
        candidate_patent: 평가 대상 특허
        db:               DB 세션
        company_id:       candidate 소유 기업 ID
                          None → 임상 단계 "unknown"(2점) 처리
                          (find_company_by_assignee 로 사전 조회 권장)

    Returns:
        (total_score, breakdown)
        breakdown = {
            "clinical_stage":             str,    # 정규화된 단계 키
            "clinical_stage_score":       float,  # 0~40
            "therapeutic_area":           str,    # 정규화된 치료 영역
            "market_size_score":          float,  # 0~25
            "portfolio_thickness_score":  float,  # 0~20
            "remaining_life_score":       float,  # 0~15
            "total":                      float,  # 0~100
        }
    """
    # 3-1. 임상 단계
    if company_id:
        stage = get_clinical_stage(company_id, db)
    else:
        stage = "unknown"
    c_stage = clinical_stage_score(stage)

    # 3-2. 시장 규모
    t_area = get_therapeutic_area(cliff_patent, db)
    c_market = market_size_score(t_area)

    # 3-3. 포트폴리오 두께
    c_portfolio = portfolio_thickness_score(candidate_patent, db)

    # 3-4. 잔존 기간
    c_remaining = remaining_life_score(candidate_patent, cliff_patent)

    total = c_stage + c_market + c_portfolio + c_remaining

    breakdown = {
        "clinical_stage":             stage,
        "clinical_stage_score":       c_stage,
        "therapeutic_area":           t_area,
        "market_size_score":          c_market,
        "portfolio_thickness_score":  c_portfolio,
        "remaining_life_score":       c_remaining,
        "total":                      total,
    }

    logger.debug(
        "commercial_score | candidate={} | stage={} clin={} | area={} mkt={}"
        " | port={} | life={} | TOTAL={:.1f}",
        candidate_patent.patent_id,
        stage, c_stage,
        t_area, c_market,
        c_portfolio,
        c_remaining,
        total,
    )

    return total, breakdown


# ─── Stage 3 필터 ─────────────────────────────────────────────────────────────

def stage3_filter(
    stage2_results: list[tuple[Patent, float]],
    cliff_patent: Patent,
    db: Session,
    min_score: float = DEFAULT_MIN_COMMERCIAL_SCORE,
    company_id_map: dict[str, str] | None = None,
) -> list[tuple[Patent, float, float]]:
    """Stage 3 필터: commercial_score >= min_score 인 후보만 통과.

    Stage 2 결과 (~200건) 를 받아 상업성 점수로 재필터링하여 ~30건을 반환한다.

    Args:
        stage2_results:  Stage 2 출력 [(patent, technical_score), ...]
        cliff_patent:    만료 특허
        db:              DB 세션
        min_score:       최소 상업성 점수 기준 (기본: 50점)
        company_id_map:  {patent_id: company_id} 매핑.
                         없으면 자동으로 find_company_by_assignee 시도.

    Returns:
        [(patent, technical_score, commercial_score), ...]
        commercial_score DESC 정렬, commercial_score >= min_score 인 건만 포함.
    """
    passed: list[tuple[Patent, float, float]] = []

    for candidate, tech_score in stage2_results:
        # company_id 결정: 외부 맵 → 자동 조회 → None
        if company_id_map and candidate.patent_id in company_id_map:
            cid = company_id_map[candidate.patent_id]
        elif candidate.assignee:
            cid = find_company_by_assignee(candidate.assignee, db)
        else:
            cid = None

        score, breakdown = commercial_score(
            cliff_patent, candidate, db, company_id=cid
        )

        if score >= min_score:
            passed.append((candidate, tech_score, score))
            logger.debug(
                "stage3 PASS | {} | tech={:.1f} cml={:.1f} stage={} area={}",
                candidate.patent_id, tech_score, score,
                breakdown["clinical_stage"], breakdown["therapeutic_area"],
            )
        else:
            logger.debug(
                "stage3 SKIP | {} | cml={:.1f} < {:.1f}",
                candidate.patent_id, score, min_score,
            )

    passed.sort(key=lambda t: t[2], reverse=True)

    logger.info(
        "stage3_filter: {}/{} 통과 (min_score={:.1f})",
        len(passed),
        len(stage2_results),
        min_score,
    )
    return passed
