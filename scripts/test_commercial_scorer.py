"""commercial_scorer.py 단위 테스트.

Stage 3 상업성 평가 모든 함수를 검증한다.
테스트 데이터 prefix: _TCS_ (test commercial scorer)
"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv
_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(_ROOT / "config" / ".env")
load_dotenv(_ROOT / ".env")

# ─── 카운터 ───────────────────────────────────────────────────────────────────
PASS = 0
FAIL = 0

def check(label: str, condition: bool, got=None, expected=None):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✅ PASS  {label}")
    else:
        FAIL += 1
        detail = f" | got={got!r}, expected={expected!r}" if got is not None else ""
        print(f"  ❌ FAIL  {label}{detail}")


# ─────────────────────────────────────────────────────────────────────────────
# TEST 1: Import
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 1: Import ━━━")
from src.analysis.commercial_scorer import (
    # 상수
    DEFAULT_MIN_COMMERCIAL_SCORE,
    CLINICAL_STAGE_SCORES,
    MARKET_SIZE_USD_BN,
    # 헬퍼 (private 이지만 직접 테스트)
    _normalize_phase,
    _normalize_therapeutic_area,
    # 공개 함수
    get_clinical_stage,
    clinical_stage_score,
    get_therapeutic_area,
    market_size_score,
    portfolio_thickness_score,
    remaining_life_score,
    find_company_by_assignee,
    commercial_score,
    stage3_filter,
)

check("DEFAULT_MIN_COMMERCIAL_SCORE = 50", DEFAULT_MIN_COMMERCIAL_SCORE == 50.0)
check("CLINICAL_STAGE_SCORES 8개 키", len(CLINICAL_STAGE_SCORES) == 8)
check("approved = 40", CLINICAL_STAGE_SCORES["approved"] == 40.0)
check("phase_1 = 10", CLINICAL_STAGE_SCORES["phase_1"] == 10.0)
check("MARKET_SIZE_USD_BN 11개 치료영역", len(MARKET_SIZE_USD_BN) == 11)
check("oncology = 180", MARKET_SIZE_USD_BN["oncology"] == 180.0)
check("ophthalmology = 20", MARKET_SIZE_USD_BN["ophthalmology"] == 20.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 2: _normalize_phase
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 2: _normalize_phase ━━━")

# 기본 변환
check("Phase 3 → phase_3",
      _normalize_phase("Phase 3", None) == "phase_3")
check("Phase 2 → phase_2",
      _normalize_phase("Phase 2", None) == "phase_2")
check("Phase 1 → phase_1",
      _normalize_phase("Phase 1", None) == "phase_1")
check("Phase III → phase_3",
      _normalize_phase("Phase III", None) == "phase_3")
check("Phase 2/Phase 3 → phase_3",
      _normalize_phase("Phase 2/Phase 3", None) == "phase_3")
check("Phase 1/Phase 2 → phase_2",
      _normalize_phase("Phase 1/Phase 2", None) == "phase_2")
check("N/A → preclinical",
      _normalize_phase("N/A", None) == "preclinical")
check("None → unknown",
      _normalize_phase(None, None) == "unknown")
check("'' → unknown",
      _normalize_phase("", None) == "unknown")

# Completed 상태 상향 보정
check("Phase 3 + Completed → phase_3_done",
      _normalize_phase("Phase 3", "Completed") == "phase_3_done")
check("Phase 2 + Completed → phase_2_done",
      _normalize_phase("Phase 2", "Completed") == "phase_2_done")
check("Phase 1 + Completed → phase_1 (상향 없음)",
      _normalize_phase("Phase 1", "Completed") == "phase_1")
check("Phase 3 + Recruiting → phase_3 (상향 없음)",
      _normalize_phase("Phase 3", "Recruiting") == "phase_3")

# clinical_stage_score 검증
check("clinical_stage_score(approved) = 40",
      clinical_stage_score("approved") == 40.0)
check("clinical_stage_score(phase_3_done) = 38",
      clinical_stage_score("phase_3_done") == 38.0)
check("clinical_stage_score(phase_2) = 18",
      clinical_stage_score("phase_2") == 18.0)
check("clinical_stage_score(unknown) = 2",
      clinical_stage_score("unknown") == 2.0)
check("clinical_stage_score(없는키) = 2 (fallback)",
      clinical_stage_score("nonexistent_key") == 2.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 3: _normalize_therapeutic_area + market_size_score
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 3: _normalize_therapeutic_area + market_size_score ━━━")

# _normalize_therapeutic_area
check("oncology → oncology",
      _normalize_therapeutic_area("oncology") == "oncology")
check("Oncology → oncology",
      _normalize_therapeutic_area("Oncology") == "oncology")
check("cancer → oncology",
      _normalize_therapeutic_area("cancer") == "oncology")
check("Rheumatoid Arthritis → immunology",
      _normalize_therapeutic_area("Rheumatoid Arthritis") == "immunology")
check("Type 2 Diabetes → endocrinology",
      _normalize_therapeutic_area("Type 2 Diabetes") == "endocrinology")
check("None → ''",
      _normalize_therapeutic_area(None) == "")

# market_size_score (from normalized area)
check("oncology → 25 (>=100 Bn)",
      market_size_score("oncology") == 25.0)
check("immunology → 25 (>=100 Bn)",
      market_size_score("immunology") == 25.0)
check("cardiovascular → 20 (>=50 Bn)",
      market_size_score("cardiovascular") == 20.0)
check("hematology → 14 (45 Bn, >=20 Bn)",
      market_size_score("hematology") == 14.0)
check("gastroenterology → 14 (>=20 Bn)",
      market_size_score("gastroenterology") == 14.0)
check("ophthalmology → 14 (>=20 Bn)",
      market_size_score("ophthalmology") == 14.0)
check("알 수 없는 영역 → 8 (기본 10 Bn, >=5)",
      market_size_score("rare_disease") == 8.0)
check("빈 문자열 → 8 (기본 10 Bn)",
      market_size_score("") == 8.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 4: remaining_life_score (DB 불필요)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 4: remaining_life_score ━━━")

# 테스트용 경량 Patent 대역 객체
class FP:
    """테스트용 Patent 대역 (expiry_date_effective 만 필요)."""
    def __init__(self, expiry=None, *, patent_id="_TEST_", assignee=None, ipc=None,
                 drug_id=None, drug=None, abstract="", claims_text=""):
        self.patent_id = patent_id
        self.expiry_date_effective = expiry
        self.assignee = assignee
        self.ipc_codes = ipc
        self.drug_id = drug_id
        self.drug = drug
        self.abstract = abstract
        self.claims_text = claims_text

cliff_base = FP(expiry=date(2025, 1, 1))

# +12년 → 15점
p_12 = FP(expiry=date(2037, 1, 1))
got = remaining_life_score(p_12, cliff_base)
check("+12년 → 15", got == 15.0, got, 15.0)

# +8년 정확히 → 12점
p_8 = FP(expiry=date(2033, 1, 1))
got = remaining_life_score(p_8, cliff_base)
check("+8년 → 12", got == 12.0, got, 12.0)

# +5년 → 8점
p_5 = FP(expiry=date(2030, 1, 1))
got = remaining_life_score(p_5, cliff_base)
check("+5년 → 8", got == 8.0, got, 8.0)

# +3년 → 4점
p_3 = FP(expiry=date(2028, 1, 1))
got = remaining_life_score(p_3, cliff_base)
check("+3년 → 4", got == 4.0, got, 4.0)

# +1년 (< 3년) → 1점
p_1 = FP(expiry=date(2026, 1, 1))
got = remaining_life_score(p_1, cliff_base)
check("+1년 → 1", got == 1.0, got, 1.0)

# 만료일 없음 → 1점
p_none = FP(expiry=None)
got = remaining_life_score(p_none, cliff_base)
check("candidate 만료일 None → 1", got == 1.0, got, 1.0)

got = remaining_life_score(p_12, FP(expiry=None))
check("cliff 만료일 None → 1", got == 1.0, got, 1.0)

# 음수 (이미 만료됨) → 1점
p_expired = FP(expiry=date(2020, 1, 1))
got = remaining_life_score(p_expired, cliff_base)
check("candidate가 cliff보다 먼저 만료 → 1", got == 1.0, got, 1.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 5: get_clinical_stage (DB)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 5: get_clinical_stage (DB) ━━━")

from src.db.connection import SessionLocal
from src.db.models import Company, ClinicalTrial

_CMP1 = "_TCSCMP_1"
_CMP2 = "_TCSCMP_2"
_NCT1 = "NCT_TCS_0001"
_NCT2 = "NCT_TCS_0002"
_NCT3 = "NCT_TCS_0003"
_NCT4 = "NCT_TCS_0004"

db5 = SessionLocal()
try:
    # 정리
    for nct in [_NCT1, _NCT2, _NCT3, _NCT4]:
        db5.query(ClinicalTrial).filter(ClinicalTrial.nct_id == nct).delete()
    for cmp in [_CMP1, _CMP2]:
        db5.query(Company).filter(Company.company_id == cmp).delete()
    db5.commit()

    # 기업 생성
    db5.add(Company(company_id=_CMP1, name="_TCS회사1"))
    db5.add(Company(company_id=_CMP2, name="_TCS회사2"))
    db5.commit()

    # 임상시험: CMP1 → Phase 2 (Recruiting), Phase 3 (Recruiting)
    db5.add(ClinicalTrial(
        nct_id=_NCT1, company_id=_CMP1,
        phase="Phase 2", overall_status="Recruiting",
    ))
    db5.add(ClinicalTrial(
        nct_id=_NCT2, company_id=_CMP1,
        phase="Phase 3", overall_status="Recruiting",
    ))
    # CMP1: Phase 3 Completed → phase_3_done (최고 우선순위)
    db5.add(ClinicalTrial(
        nct_id=_NCT3, company_id=_CMP1,
        phase="Phase 3", overall_status="Completed",
    ))
    # CMP2: Phase 1 Recruiting (단일)
    db5.add(ClinicalTrial(
        nct_id=_NCT4, company_id=_CMP2,
        phase="Phase 1", overall_status="Recruiting",
    ))
    db5.commit()

    # 검증
    stage1 = get_clinical_stage(_CMP1, db5)
    check("CMP1 최고단계 = phase_3_done (Completed Phase 3 있음)",
          stage1 == "phase_3_done", stage1, "phase_3_done")

    stage2 = get_clinical_stage(_CMP2, db5)
    check("CMP2 최고단계 = phase_1",
          stage2 == "phase_1", stage2, "phase_1")

    # 임상 없는 기업
    stage_none = get_clinical_stage("_TCSCMP_NONEXISTENT", db5)
    check("존재하지 않는 기업 → unknown",
          stage_none == "unknown", stage_none, "unknown")

    # 점수 확인
    check("phase_3_done → 38점",
          clinical_stage_score(stage1) == 38.0)
    check("phase_1 → 10점",
          clinical_stage_score(stage2) == 10.0)

finally:
    for nct in [_NCT1, _NCT2, _NCT3, _NCT4]:
        db5.query(ClinicalTrial).filter(ClinicalTrial.nct_id == nct).delete()
    for cmp in [_CMP1, _CMP2]:
        db5.query(Company).filter(Company.company_id == cmp).delete()
    db5.commit()
    db5.close()


# ─────────────────────────────────────────────────────────────────────────────
# TEST 6: portfolio_thickness_score (DB)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 6: portfolio_thickness_score (DB) ━━━")

from src.db.models import Patent as PatentModel

# 테스트 특허 ID prefix
_PPFX = "_TCSP_"
_ASSIGNEE_A = "_TCS_BioCompany_A"
_ASSIGNEE_B = "_TCS_BioCompany_B"

# 생성할 특허 목록: (id, assignee, ipc_codes)
_TEST_PATENTS_6 = [
    # AssigneeA: A61K31 계열 8건 + C07K계열 2건 = A61K Subclass 8건 있음
    (f"{_PPFX}A01", _ASSIGNEE_A, ["A61K31/655", "C07K"]),   # A61K + C07K
    (f"{_PPFX}A02", _ASSIGNEE_A, ["A61K31/00"]),
    (f"{_PPFX}A03", _ASSIGNEE_A, ["A61K9/10"]),              # A61K
    (f"{_PPFX}A04", _ASSIGNEE_A, ["A61K31/505"]),
    (f"{_PPFX}A05", _ASSIGNEE_A, ["A61K31/192"]),
    (f"{_PPFX}A06", _ASSIGNEE_A, ["A61K45/00"]),
    # AssigneeA: 다른 IPC
    (f"{_PPFX}A07", _ASSIGNEE_A, ["G06F17/00"]),             # A61K Subclass 없음
    # AssigneeB: 전혀 다른 assignee
    (f"{_PPFX}B01", _ASSIGNEE_B, ["A61K31/655"]),
    (f"{_PPFX}B02", _ASSIGNEE_B, ["A61K31/00"]),
]

db6 = SessionLocal()
try:
    # 정리
    for pid, *_ in _TEST_PATENTS_6:
        db6.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db6.commit()

    # 생성
    for pid, assignee, ipc in _TEST_PATENTS_6:
        db6.add(PatentModel(
            patent_id=pid,
            assignee=assignee,
            ipc_codes=ipc,
            expiry_date_nominal=date(2030, 1, 1),
            expiry_date_effective=date(2030, 1, 1),
        ))
    db6.commit()

    # candidate: AssigneeA + IPC A61K31/655 → A61K subclass
    # AssigneeA 중 A61K subclass 보유: A01~A06 = 6건
    cand_a = PatentModel(
        patent_id=f"{_PPFX}CAND_A",
        assignee=_ASSIGNEE_A,
        ipc_codes=["A61K31/655"],
        expiry_date_nominal=date(2035, 1, 1),
        expiry_date_effective=date(2035, 1, 1),
    )
    score_a = portfolio_thickness_score(cand_a, db6)
    check("AssigneeA A61K계열 6건 → 11점 (5~9건)",
          score_a == 11.0, score_a, 11.0)

    # AssigneeB: 2건
    cand_b = PatentModel(
        patent_id=f"{_PPFX}CAND_B",
        assignee=_ASSIGNEE_B,
        ipc_codes=["A61K31/655"],
        expiry_date_nominal=date(2035, 1, 1),
        expiry_date_effective=date(2035, 1, 1),
    )
    score_b = portfolio_thickness_score(cand_b, db6)
    check("AssigneeB A61K계열 2건 → 6점",
          score_b == 6.0, score_b, 6.0)

    # 양수인 없음 → 2점
    cand_no_assignee = PatentModel(
        patent_id=f"{_PPFX}CAND_NOASSIGNEE",
        assignee=None,
        ipc_codes=["A61K31/655"],
        expiry_date_nominal=date(2035, 1, 1),
        expiry_date_effective=date(2035, 1, 1),
    )
    score_na = portfolio_thickness_score(cand_no_assignee, db6)
    check("양수인 없음 → 2점", score_na == 2.0, score_na, 2.0)

    # IPC 없음 → 2점
    cand_no_ipc = PatentModel(
        patent_id=f"{_PPFX}CAND_NOIPC",
        assignee=_ASSIGNEE_A,
        ipc_codes=None,
        expiry_date_nominal=date(2035, 1, 1),
        expiry_date_effective=date(2035, 1, 1),
    )
    score_ni = portfolio_thickness_score(cand_no_ipc, db6)
    check("IPC 없음 → 2점", score_ni == 2.0, score_ni, 2.0)

finally:
    for pid, *_ in _TEST_PATENTS_6:
        db6.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db6.commit()
    db6.close()


# ─────────────────────────────────────────────────────────────────────────────
# TEST 7: commercial_score 종합 (DB)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 7: commercial_score 종합 (DB) ━━━")

from src.db.models import Drug as DrugModel

_DRUG7    = "_TCSDRG_07"
_CLIFF7   = "_TCSP_CLIFF07"
_CAND7    = "_TCSP_CAND07"
_CMP7     = "_TCSCMP_07"
_NCT7_1   = "NCT_TCS_0701"
_ASSGN7   = "_TCS_Assignee07"

# 관련 특허 (포트폴리오 두께용): A61K계열 5건이 되도록
_PORT7 = [f"{_PPFX}PORT7_{i:02d}" for i in range(5)]

db7 = SessionLocal()
try:
    # 정리
    for p in _PORT7:
        db7.query(PatentModel).filter(PatentModel.patent_id == p).delete()
    for x in [_CAND7, _CLIFF7]:
        db7.query(PatentModel).filter(PatentModel.patent_id == x).delete()
    db7.query(ClinicalTrial).filter(ClinicalTrial.nct_id == _NCT7_1).delete()
    db7.query(Company).filter(Company.company_id == _CMP7).delete()
    db7.query(DrugModel).filter(DrugModel.drug_id == _DRUG7).delete()
    db7.commit()

    # Drug + 기업을 먼저 커밋 (FK 의존성: ClinicalTrial → Company)
    db7.add(DrugModel(
        drug_id=_DRUG7,
        brand_name="_TCS Brand Drug",
        therapeutic_area="oncology",
    ))
    db7.add(Company(company_id=_CMP7, name="_TCS Company07"))
    db7.flush()  # Company가 DB에 반영된 후 ClinicalTrial 삽입

    # 임상: Phase 2 Completed → phase_2_done (25점)
    db7.add(ClinicalTrial(
        nct_id=_NCT7_1, company_id=_CMP7,
        phase="Phase 2", overall_status="Completed",
    ))
    # Cliff 특허 (만료: 2025-01-01, Drug FK)
    db7.add(PatentModel(
        patent_id=_CLIFF7,
        drug_id=_DRUG7,
        assignee="AbbVie",
        ipc_codes=["A61K31/655"],
        expiry_date_nominal=date(2025, 1, 1),
        expiry_date_effective=date(2025, 1, 1),
    ))
    # 포트폴리오용 특허 5건 (같은 assignee, A61K Subclass)
    for p in _PORT7:
        db7.add(PatentModel(
            patent_id=p,
            assignee=_ASSGN7,
            ipc_codes=["A61K45/00"],
            expiry_date_nominal=date(2030, 1, 1),
            expiry_date_effective=date(2030, 1, 1),
        ))
    # Candidate 특허: +13년 만료 (cliff=2025 → 2038 = +13년 → 15점)
    db7.add(PatentModel(
        patent_id=_CAND7,
        assignee=_ASSGN7,
        ipc_codes=["A61K31/655"],
        expiry_date_nominal=date(2038, 1, 1),
        expiry_date_effective=date(2038, 1, 1),
    ))
    db7.commit()

    # cliff 특허를 DB에서 조회 (drug 관계 로드 포함)
    cliff7 = db7.query(PatentModel).filter(PatentModel.patent_id == _CLIFF7).first()
    cand7  = db7.query(PatentModel).filter(PatentModel.patent_id == _CAND7).first()

    total7, bd7 = commercial_score(cliff7, cand7, db7, company_id=_CMP7)

    # 기댓값:
    #   임상 단계 (phase_2_done) = 25
    #   시장 규모 (oncology)     = 25
    #   포트폴리오 두께 (5건)    = 11
    #   잔존 기간 (+13년)        = 15
    #   합계                     = 76
    expected_total = 25.0 + 25.0 + 11.0 + 15.0

    check("commercial_score 종합 = 76점",
          total7 == expected_total, total7, expected_total)
    check("임상단계 키 = phase_2_done",
          bd7["clinical_stage"] == "phase_2_done",
          bd7["clinical_stage"], "phase_2_done")
    check("임상점수 = 25",
          bd7["clinical_stage_score"] == 25.0,
          bd7["clinical_stage_score"], 25.0)
    check("치료영역 = oncology",
          bd7["therapeutic_area"] == "oncology",
          bd7["therapeutic_area"], "oncology")
    check("시장규모점수 = 25",
          bd7["market_size_score"] == 25.0,
          bd7["market_size_score"], 25.0)
    check("포트폴리오점수 = 11 (5건)",
          bd7["portfolio_thickness_score"] == 11.0,
          bd7["portfolio_thickness_score"], 11.0)
    check("잔존기간점수 = 15 (+13년)",
          bd7["remaining_life_score"] == 15.0,
          bd7["remaining_life_score"], 15.0)

    # company_id=None → 임상단계 "unknown" → 2점
    total_no_cmp, bd_no = commercial_score(cliff7, cand7, db7, company_id=None)
    expected_no_cmp = 2.0 + 25.0 + 11.0 + 15.0
    check("company_id=None → 임상unknown 2점 적용",
          total_no_cmp == expected_no_cmp, total_no_cmp, expected_no_cmp)

finally:
    db7.rollback()  # 실패 시 pending 트랜잭션 해제
    for p in _PORT7:
        db7.query(PatentModel).filter(PatentModel.patent_id == p).delete()
    for x in [_CAND7, _CLIFF7]:
        db7.query(PatentModel).filter(PatentModel.patent_id == x).delete()
    db7.query(ClinicalTrial).filter(ClinicalTrial.nct_id == _NCT7_1).delete()
    db7.query(Company).filter(Company.company_id == _CMP7).delete()
    db7.query(DrugModel).filter(DrugModel.drug_id == _DRUG7).delete()
    db7.commit()
    db7.close()


# ─────────────────────────────────────────────────────────────────────────────
# TEST 8: stage3_filter + find_company_by_assignee (DB)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 8: stage3_filter + find_company_by_assignee (DB) ━━━")

_DRUG8     = "_TCSDRG_08"
_CLIFF8    = "_TCSP_CLIFF08"
_CAND8_HI  = "_TCSP_CAND08_HI"   # 점수 높음 → 통과 예상
_CAND8_LO  = "_TCSP_CAND08_LO"   # 점수 낮음 → 탈락 예상
_CMP8      = "_TCSCMP_08"
_NCT8_1    = "NCT_TCS_0801"
_ASSGN8    = "_TCS_Assignee08"

db8 = SessionLocal()
try:
    # 정리
    for x in [_CAND8_HI, _CAND8_LO, _CLIFF8]:
        db8.query(PatentModel).filter(PatentModel.patent_id == x).delete()
    db8.query(ClinicalTrial).filter(ClinicalTrial.nct_id == _NCT8_1).delete()
    db8.query(Company).filter(Company.company_id == _CMP8).delete()
    db8.query(DrugModel).filter(DrugModel.drug_id == _DRUG8).delete()
    db8.commit()

    # Drug + 기업을 먼저 flush (FK: ClinicalTrial → Company, Patent → Drug)
    db8.add(DrugModel(
        drug_id=_DRUG8,
        brand_name="_TCS Brand Drug 8",
        therapeutic_area="immunology",
    ))
    db8.add(Company(company_id=_CMP8, name=_ASSGN8))
    db8.flush()

    # 임상: Phase 3 Completed → phase_3_done (38점)
    db8.add(ClinicalTrial(
        nct_id=_NCT8_1, company_id=_CMP8,
        phase="Phase 3", overall_status="Completed",
    ))
    # Cliff 특허
    db8.add(PatentModel(
        patent_id=_CLIFF8,
        drug_id=_DRUG8,
        assignee="Roche",
        ipc_codes=["A61K31/00"],
        expiry_date_nominal=date(2025, 1, 1),
        expiry_date_effective=date(2025, 1, 1),
    ))
    # HI: +12년, 포트폴리오 없음(2점) → 38+25+2+15 = 80점 → 통과
    db8.add(PatentModel(
        patent_id=_CAND8_HI,
        assignee=_ASSGN8,
        ipc_codes=["A61K31/655"],
        expiry_date_nominal=date(2037, 1, 1),
        expiry_date_effective=date(2037, 1, 1),
    ))
    # LO: 만료일 cliff보다 이전 + company 없음
    #     임상 unknown(2) + 시장 25 + 포트 2 + 잔존 1 = 30점 → 탈락
    db8.add(PatentModel(
        patent_id=_CAND8_LO,
        assignee=None,
        ipc_codes=["G06F17/00"],
        expiry_date_nominal=date(2024, 1, 1),
        expiry_date_effective=date(2024, 1, 1),
    ))
    db8.commit()

    cliff8 = db8.query(PatentModel).filter(PatentModel.patent_id == _CLIFF8).first()
    hi8    = db8.query(PatentModel).filter(PatentModel.patent_id == _CAND8_HI).first()
    lo8    = db8.query(PatentModel).filter(PatentModel.patent_id == _CAND8_LO).first()

    # find_company_by_assignee 테스트
    found_cid = find_company_by_assignee(_ASSGN8, db8)
    check("find_company_by_assignee 정확 일치",
          found_cid == _CMP8, found_cid, _CMP8)
    not_found = find_company_by_assignee("_NONEXISTENT_COMPANY_XYZ", db8)
    check("find_company_by_assignee 없으면 None",
          not_found is None, not_found, None)

    # stage3_filter: HI 통과, LO 탈락
    stage2_in = [(hi8, 75.0), (lo8, 48.0)]
    result8 = stage3_filter(stage2_in, cliff8, db8, min_score=50.0)

    check("stage3_filter: 2개 입력 중 1개 통과",
          len(result8) == 1, len(result8), 1)

    if result8:
        pat8, tech8, cml8 = result8[0]
        check("통과 특허 = _CAND8_HI",
              pat8.patent_id == _CAND8_HI, pat8.patent_id, _CAND8_HI)
        check("tech_score 보존 = 75.0",
              tech8 == 75.0, tech8, 75.0)
        # phase_3_done(38) + immunology(25) + portfolio(2) + life(15) = 80점
        expected_cml = 38.0 + 25.0 + 2.0 + 15.0
        check(f"commercial_score = {expected_cml}점",
              cml8 == expected_cml, cml8, expected_cml)

    # 모든 탈락: min_score=100
    result_none = stage3_filter(stage2_in, cliff8, db8, min_score=100.0)
    check("min_score=100 → 모두 탈락", len(result_none) == 0, len(result_none), 0)

finally:
    db8.rollback()  # 실패 시 pending 트랜잭션 해제
    for x in [_CAND8_HI, _CAND8_LO, _CLIFF8]:
        db8.query(PatentModel).filter(PatentModel.patent_id == x).delete()
    db8.query(ClinicalTrial).filter(ClinicalTrial.nct_id == _NCT8_1).delete()
    db8.query(Company).filter(Company.company_id == _CMP8).delete()
    db8.query(DrugModel).filter(DrugModel.drug_id == _DRUG8).delete()
    db8.commit()
    db8.close()


# ─────────────────────────────────────────────────────────────────────────────
# TEST 9: 상수 완전성 검증
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 9: 상수 완전성 ━━━")

# CLINICAL_STAGE_SCORES 의 모든 키가 _PHASE_PRIORITY 에 있어야 함
from src.analysis.commercial_scorer import _PHASE_PRIORITY, _PHASE_MAP

check("CLINICAL_STAGE_SCORES 키 ⊆ _PHASE_PRIORITY 키",
      all(k in _PHASE_PRIORITY for k in CLINICAL_STAGE_SCORES))

# _PHASE_MAP 의 모든 값이 CLINICAL_STAGE_SCORES 키여야 함
check("_PHASE_MAP 값 ⊆ CLINICAL_STAGE_SCORES 키",
      all(v in CLINICAL_STAGE_SCORES for v in _PHASE_MAP.values()))

# MARKET_SIZE_USD_BN 모든 값이 양수
check("MARKET_SIZE_USD_BN 모든 값 > 0",
      all(v > 0 for v in MARKET_SIZE_USD_BN.values()))

# market_size_score 경계값 확인
check("market_size_score(100 Bn) = 25",
      market_size_score("oncology") == 25.0)    # 180 Bn ≥ 100
check("market_size_score(95 Bn) = 20",
      market_size_score("cardiovascular") == 20.0)  # 95 Bn ≥ 50
check("market_size_score(30 Bn) = 14",
      market_size_score("gastroenterology") == 14.0)  # 30 Bn ≥ 20
check("market_size_score(20 Bn) = 14",
      market_size_score("ophthalmology") == 14.0)   # 20 Bn ≥ 20

# DEFAULT_MIN_COMMERCIAL_SCORE 확인
check("DEFAULT_MIN_COMMERCIAL_SCORE = 50.0",
      DEFAULT_MIN_COMMERCIAL_SCORE == 50.0)

# 최대 합계 점수 확인
max_total = (
    CLINICAL_STAGE_SCORES["approved"]     # 40
    + 25.0                                # market oncology
    + 20.0                                # portfolio ≥ 15건
    + 15.0                                # remaining ≥ 12년
)
check(f"최대 합계 = 100점 (=40+25+20+15)", max_total == 100.0, max_total, 100.0)


# ─────────────────────────────────────────────────────────────────────────────
# 최종 결과
# ─────────────────────────────────────────────────────────────────────────────
print()
print("=" * 55)
print(f"  결과: {PASS}개 PASS  /  {FAIL}개 FAIL")
if FAIL == 0:
    print("  ✅ 모든 테스트 통과!")
else:
    print("  ❌ 실패한 테스트를 확인하세요.")
print("=" * 55)
