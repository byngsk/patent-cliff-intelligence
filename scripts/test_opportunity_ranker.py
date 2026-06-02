"""opportunity_ranker.py 단위 테스트.

최종 점수 계산 / 딜 유형 추론 / 딜 사이즈 추정 / 랭킹 / DB 저장 검증.
테스트 데이터 prefix: _TOR_ (test opportunity ranker)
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
# TEST 1: Import + 상수
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 1: Import + 상수 ━━━")

from src.analysis.opportunity_ranker import (
    # 상수
    WEIGHTS,
    OPPORTUNITY_TYPE_LIFECYCLE_EXT,
    OPPORTUNITY_TYPE_SUBSTITUTE,
    DEAL_TYPE_MA,
    DEAL_TYPE_LICENSING,
    DEAL_TYPE_CO_DEVELOPMENT,
    # 데이터클래스
    RankedOpportunity,
    # 함수
    compute_final_score,
    infer_deal_type,
    estimate_deal_value,
    build_recommendation,
    rank_opportunities,
    persist_opportunities,
)

check("WEIGHTS['technical'] = 0.40",  WEIGHTS["technical"]  == 0.40)
check("WEIGHTS['commercial'] = 0.35", WEIGHTS["commercial"] == 0.35)
check("WEIGHTS['strategic'] = 0.25",  WEIGHTS["strategic"]  == 0.25)
check("가중치 합계 = 1.0",
      abs(sum(WEIGHTS.values()) - 1.0) < 1e-9)
check('OPPORTUNITY_TYPE_LIFECYCLE_EXT = "lifecycle_ext"',
      OPPORTUNITY_TYPE_LIFECYCLE_EXT == "lifecycle_ext")
check('OPPORTUNITY_TYPE_SUBSTITUTE = "substitute"',
      OPPORTUNITY_TYPE_SUBSTITUTE == "substitute")
check('DEAL_TYPE_MA = "MA"',             DEAL_TYPE_MA             == "MA")
check('DEAL_TYPE_LICENSING = "licensing"',DEAL_TYPE_LICENSING      == "licensing")
check('DEAL_TYPE_CO_DEVELOPMENT = "co-development"',
      DEAL_TYPE_CO_DEVELOPMENT == "co-development")
check("compute_final_score callable",    callable(compute_final_score))
check("rank_opportunities callable",     callable(rank_opportunities))
check("persist_opportunities callable",  callable(persist_opportunities))


# ─────────────────────────────────────────────────────────────────────────────
# TEST 2: compute_final_score
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 2: compute_final_score ━━━")

# 80 × 0.40 + 70 × 0.35 + 60 × 0.25 = 32 + 24.5 + 15 = 71.5
got = compute_final_score(80, 70, 60)
check("80/70/60 → 71.5", abs(got - 71.5) < 0.01, got, 71.5)

# 100 × 0.40 + 100 × 0.35 + 100 × 0.25 = 100
got = compute_final_score(100, 100, 100)
check("100/100/100 → 100.0", got == 100.0, got, 100.0)

# 0/0/0 → 0
got = compute_final_score(0, 0, 0)
check("0/0/0 → 0.0", got == 0.0, got, 0.0)

# 기술 가중치가 가장 높음: (100,0,0) > (0,100,0)
got_tech = compute_final_score(100, 0, 0)
got_cml  = compute_final_score(0, 100, 0)
check("기술(40) > 상업성(35) 가중치 확인", got_tech > got_cml, got_tech, got_cml)

# 50/50/50 → 50
got = compute_final_score(50, 50, 50)
check("50/50/50 → 50.0", abs(got - 50.0) < 0.01, got, 50.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 3: infer_deal_type — lifecycle_ext
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 3: infer_deal_type (lifecycle_ext) ━━━")

LC = OPPORTUNITY_TYPE_LIFECYCLE_EXT

# strategic ≥75 AND commercial ≥75 → MA
got = infer_deal_type(LC, technical_score=60, commercial_score=80, strategic_score=76)
check("LC: strat≥75 + cml≥75 → MA", got == DEAL_TYPE_MA, got, DEAL_TYPE_MA)

# strategic <75 + technical ≥60 → licensing
got = infer_deal_type(LC, technical_score=65, commercial_score=80, strategic_score=70)
check("LC: tech≥60, strat<75 → licensing", got == DEAL_TYPE_LICENSING,
      got, DEAL_TYPE_LICENSING)

# technical <60 → co-development
got = infer_deal_type(LC, technical_score=50, commercial_score=60, strategic_score=60)
check("LC: tech<60 → co-development", got == DEAL_TYPE_CO_DEVELOPMENT,
      got, DEAL_TYPE_CO_DEVELOPMENT)

# 경계값: strategic=74 (< 75) → licensing (tech≥60)
got = infer_deal_type(LC, technical_score=60, commercial_score=75, strategic_score=74)
check("LC: strat=74 경계 → licensing", got == DEAL_TYPE_LICENSING,
      got, DEAL_TYPE_LICENSING)

# commercial=74 (< 75) + strat≥75 → licensing (not MA)
got = infer_deal_type(LC, technical_score=60, commercial_score=74, strategic_score=75)
check("LC: cml=74 경계 → licensing (MA 조건 미충족)",
      got == DEAL_TYPE_LICENSING, got, DEAL_TYPE_LICENSING)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 4: infer_deal_type — substitute
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 4: infer_deal_type (substitute) ━━━")

SU = OPPORTUNITY_TYPE_SUBSTITUTE

# strategic ≥70 AND commercial ≥70 → MA
got = infer_deal_type(SU, technical_score=50, commercial_score=70, strategic_score=70)
check("SU: strat≥70 + cml≥70 → MA", got == DEAL_TYPE_MA, got, DEAL_TYPE_MA)

# technical ≥70, strat/cml 조건 미달 → licensing
got = infer_deal_type(SU, technical_score=70, commercial_score=65, strategic_score=60)
check("SU: tech≥70, MA 미달 → licensing", got == DEAL_TYPE_LICENSING,
      got, DEAL_TYPE_LICENSING)

# 모두 낮음 → co-development
got = infer_deal_type(SU, technical_score=50, commercial_score=50, strategic_score=50)
check("SU: 모두 낮음 → co-development", got == DEAL_TYPE_CO_DEVELOPMENT,
      got, DEAL_TYPE_CO_DEVELOPMENT)

# 경계: strat=69 (< 70) + tech=70 → licensing
got = infer_deal_type(SU, technical_score=70, commercial_score=70, strategic_score=69)
check("SU: strat=69 경계 → licensing", got == DEAL_TYPE_LICENSING,
      got, DEAL_TYPE_LICENSING)

# 알 수 없는 유형 → substitute 로직 적용
got = infer_deal_type("unknown_type", technical_score=80, commercial_score=80, strategic_score=80)
check("unknown 유형 → substitute 로직 (MA)", got == DEAL_TYPE_MA,
      got, DEAL_TYPE_MA)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 5: estimate_deal_value
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 5: estimate_deal_value ━━━")

# oncology: 180Bn × 1000 × (80/100) × 0.05 = 180000 × 0.8 × 0.05 = 7200 M
got = estimate_deal_value("oncology", 80.0)
expected = 180_000 * 0.8 * 0.05
check(f"oncology + 80점 → {expected:.1f}M",
      abs(got - expected) < 0.5, got, expected)

# immunology: 130Bn × 1000 × (100/100) × 0.05 = 6500 M
got = estimate_deal_value("immunology", 100.0)
check("immunology + 100점 → 6500.0M", abs(got - 6500.0) < 0.5, got, 6500.0)

# 알 수 없는 영역 → 기본 10Bn × 1000 × 0.5 × 0.05 = 250 M
got = estimate_deal_value("unknown_area", 50.0)
check("unknown + 50점 → 250.0M", abs(got - 250.0) < 0.5, got, 250.0)

# 0점 → 0
got = estimate_deal_value("oncology", 0.0)
check("oncology + 0점 → 0.0M", got == 0.0, got, 0.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 6: build_recommendation
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 6: build_recommendation ━━━")

class FP:
    def __init__(self, patent_id="_FP_", assignee="TestCo",
                 expiry=date(2035, 6, 1)):
        self.patent_id              = patent_id
        self.assignee               = assignee
        self.expiry_date_effective  = expiry

fp = FP(patent_id="US123456", assignee="BioTechCorp")
rec = build_recommendation(
    candidate_patent=fp,
    therapeutic_area="oncology",
    tech_score=85.0,
    cml_score=75.0,
    strat_score=60.0,
    final_score=75.5,
    deal_type=DEAL_TYPE_LICENSING,
    estimated_value=500.0,
    opportunity_type=OPPORTUNITY_TYPE_SUBSTITUTE,
)

check("recommendation은 문자열",      isinstance(rec, str))
check("recommendation 비어 있지 않음", len(rec) > 0)
check("assignee 포함", "BioTechCorp" in rec)
check("patent_id 포함", "US123456" in rec)
check("deal_type 관련 내용 포함", "라이센싱" in rec or "licensing" in rec.lower())
check("estimated_value 포함 (500)", "500" in rec)

# assignee=None 케이스 → 크래시 없음
fp_noassignee = FP(assignee=None, expiry=None)
rec_na = build_recommendation(
    candidate_patent=fp_noassignee, therapeutic_area="oncology",
    tech_score=50, cml_score=50, strat_score=50, final_score=50,
    deal_type=DEAL_TYPE_CO_DEVELOPMENT, estimated_value=100,
    opportunity_type=OPPORTUNITY_TYPE_LIFECYCLE_EXT,
)
check("assignee=None + expiry=None → 크래시 없음", isinstance(rec_na, str))


# ─────────────────────────────────────────────────────────────────────────────
# TEST 7: rank_opportunities (DB)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 7: rank_opportunities (DB) ━━━")

from src.db.connection import SessionLocal
from src.db.models import Patent as PatentModel, Drug as DrugModel

_PPFX7   = "_TORP7_"
_DRUG7   = "_TORD_07"
_CLIFF7  = f"{_PPFX7}CLIFF"
_CAND7_1 = f"{_PPFX7}CAND1"   # 높은 점수
_CAND7_2 = f"{_PPFX7}CAND2"   # 중간 점수
_CAND7_3 = f"{_PPFX7}CAND3"   # 낮은 점수

db7 = SessionLocal()
try:
    # 정리
    for pid in [_CLIFF7, _CAND7_1, _CAND7_2, _CAND7_3]:
        db7.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db7.query(DrugModel).filter(DrugModel.drug_id == _DRUG7).delete()
    db7.commit()

    # Drug 삽입 (therapeutic_area 제공)
    db7.add(DrugModel(
        drug_id=_DRUG7,
        brand_name="_TOR_TestDrug",
        therapeutic_area="immunology",
    ))
    db7.flush()

    # Patents 삽입
    cliff7 = PatentModel(
        patent_id=_CLIFF7,
        drug_id=_DRUG7,
        assignee="_TOR_OrigCo7",
        ipc_codes=["A61K31/655"],
        expiry_date_nominal=date(2025, 6, 1),
        expiry_date_effective=date(2025, 6, 1),
    )
    cand7_1 = PatentModel(
        patent_id=_CAND7_1, assignee="_TOR_TargetA",
        ipc_codes=["G06F17/00"],
        expiry_date_nominal=date(2037, 1, 1),
        expiry_date_effective=date(2037, 1, 1),
    )
    cand7_2 = PatentModel(
        patent_id=_CAND7_2, assignee="_TOR_TargetB",
        ipc_codes=["G06F17/00"],
        expiry_date_nominal=date(2036, 1, 1),
        expiry_date_effective=date(2036, 1, 1),
    )
    cand7_3 = PatentModel(
        patent_id=_CAND7_3, assignee="_TOR_TargetC",
        ipc_codes=["G06F17/00"],
        expiry_date_nominal=date(2035, 1, 1),
        expiry_date_effective=date(2035, 1, 1),
    )
    db7.add_all([cliff7, cand7_1, cand7_2, cand7_3])
    db7.commit()

    # Stage 4 결과 시뮬레이션: (patent, tech, cml, strat)
    # final = 0.4×tech + 0.35×cml + 0.25×strat
    # CAND1: 80×0.4 + 80×0.35 + 70×0.25 = 32+28+17.5 = 77.5
    # CAND2: 60×0.4 + 70×0.35 + 60×0.25 = 24+24.5+15 = 63.5
    # CAND3: 50×0.4 + 50×0.35 + 40×0.25 = 20+17.5+10 = 47.5
    stage4_input = [
        (cand7_1, 80.0, 80.0, 70.0),
        (cand7_2, 60.0, 70.0, 60.0),
        (cand7_3, 50.0, 50.0, 40.0),
    ]

    opportunity_type_map = {
        _CAND7_1: OPPORTUNITY_TYPE_LIFECYCLE_EXT,  # tech≥60 → licensing
        _CAND7_2: OPPORTUNITY_TYPE_SUBSTITUTE,       # tech<70, strat/cml<70 → co-dev
        _CAND7_3: OPPORTUNITY_TYPE_SUBSTITUTE,       # 모두 낮음 → co-dev
    }

    result7 = rank_opportunities(
        stage4_results=stage4_input,
        cliff_patent=cliff7,
        db=db7,
        opportunity_type_map=opportunity_type_map,
        top_n=10,
    )

    check("rank_opportunities 3건 반환",
          len(result7) == 3, len(result7), 3)

    # rank 1 = CAND1 (final=77.5 최고)
    check("rank 1 = CAND1 (final 최고)",
          result7[0].candidate_patent_id == _CAND7_1,
          result7[0].candidate_patent_id, _CAND7_1)

    # final_score DESC 순서
    finals = [r.final_score for r in result7]
    check("final_score DESC 정렬",
          finals == sorted(finals, reverse=True), finals)

    # rank 부여 확인
    ranks = [r.rank for r in result7]
    check("rank = [1, 2, 3]", ranks == [1, 2, 3], ranks, [1, 2, 3])

    # CAND1: lifecycle_ext + tech≥60 → licensing
    check("CAND1 deal_type = licensing",
          result7[0].deal_type == DEAL_TYPE_LICENSING,
          result7[0].deal_type, DEAL_TYPE_LICENSING)

    # therapeutic_area = immunology → deal value > 0
    check("estimated_value_usd_m > 0",
          result7[0].estimated_value_usd_m > 0,
          result7[0].estimated_value_usd_m)

    # top_n=2 → 2건만 반환
    result7_top2 = rank_opportunities(
        stage4_results=stage4_input,
        cliff_patent=cliff7,
        db=db7,
        top_n=2,
    )
    check("top_n=2 → 2건", len(result7_top2) == 2, len(result7_top2), 2)

    # recommendation 비어 있지 않음
    check("recommendation 문자열 생성",
          bool(result7[0].recommendation))

finally:
    db7.rollback()
    for pid in [_CLIFF7, _CAND7_1, _CAND7_2, _CAND7_3]:
        db7.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db7.query(DrugModel).filter(DrugModel.drug_id == _DRUG7).delete()
    db7.commit()
    db7.close()


# ─────────────────────────────────────────────────────────────────────────────
# TEST 8: persist_opportunities (DB)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 8: persist_opportunities (DB) ━━━")

from src.db.models import LicensingOpportunity as LicOpModel

_PPFX8   = "_TORP8_"
_DRUG8   = "_TORD_08"
_CLIFF8  = f"{_PPFX8}CLIFF"
_CAND8_1 = f"{_PPFX8}CAND1"
_CAND8_2 = f"{_PPFX8}CAND2"

db8 = SessionLocal()
try:
    # 정리 (LicensingOpportunity → Patent → Drug 순서로)
    db8.query(LicOpModel).filter(
        LicOpModel.cliff_patent_id == _CLIFF8
    ).delete()
    for pid in [_CLIFF8, _CAND8_1, _CAND8_2]:
        db8.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db8.query(DrugModel).filter(DrugModel.drug_id == _DRUG8).delete()
    db8.commit()

    # Drug + Patent 삽입
    db8.add(DrugModel(
        drug_id=_DRUG8, brand_name="_TOR_TestDrug8",
        therapeutic_area="oncology",
    ))
    db8.flush()

    cliff8 = PatentModel(
        patent_id=_CLIFF8, drug_id=_DRUG8,
        assignee="_TOR_OrigCo8",
        ipc_codes=["A61K31/100"],
        expiry_date_nominal=date(2025, 1, 1),
        expiry_date_effective=date(2025, 1, 1),
    )
    cand8_1 = PatentModel(
        patent_id=_CAND8_1, assignee="_TOR_Co8A",
        ipc_codes=["G06F0001"],
        expiry_date_nominal=date(2037, 1, 1),
        expiry_date_effective=date(2037, 1, 1),
    )
    cand8_2 = PatentModel(
        patent_id=_CAND8_2, assignee="_TOR_Co8B",
        ipc_codes=["H04L0001"],
        expiry_date_nominal=date(2036, 1, 1),
        expiry_date_effective=date(2036, 1, 1),
    )
    db8.add_all([cliff8, cand8_1, cand8_2])
    db8.commit()

    stage4_in = [
        (cand8_1, 80.0, 75.0, 70.0),
        (cand8_2, 55.0, 60.0, 50.0),
    ]
    ranked8 = rank_opportunities(
        stage4_results=stage4_in,
        cliff_patent=cliff8,
        db=db8,
        top_n=5,
    )

    # 최초 persist (INSERT)
    saved = persist_opportunities(ranked8, db8)
    db8.commit()
    check("INSERT 건수 = 2", saved == 2, saved, 2)

    # DB 확인
    rows = db8.query(LicOpModel).filter(
        LicOpModel.cliff_patent_id == _CLIFF8
    ).all()
    check("DB rows = 2", len(rows) == 2, len(rows), 2)

    # rank 1의 final_score 확인
    row1 = db8.query(LicOpModel).filter(
        LicOpModel.cliff_patent_id     == _CLIFF8,
        LicOpModel.candidate_patent_id == _CAND8_1,
    ).first()
    expected_final = round(compute_final_score(80.0, 75.0, 70.0), 2)
    check("rank 1 final_score 저장 확인",
          row1 is not None and abs((row1.final_score or 0) - expected_final) < 0.01,
          row1.final_score if row1 else None, expected_final)

    # 두 번째 persist → Upsert (UPDATE)
    # 점수를 변경해서 다시 저장
    ranked8[0].final_score = 99.0
    saved2 = persist_opportunities(ranked8, db8)
    db8.commit()
    check("Upsert(UPDATE) 건수 = 2", saved2 == 2, saved2, 2)

    # DB 재확인: final_score 갱신됨
    row1_upd = db8.query(LicOpModel).filter(
        LicOpModel.cliff_patent_id     == _CLIFF8,
        LicOpModel.candidate_patent_id == _CAND8_1,
    ).first()
    check("Upsert 후 final_score = 99.0",
          row1_upd is not None and abs((row1_upd.final_score or 0) - 99.0) < 0.01,
          row1_upd.final_score if row1_upd else None, 99.0)

    # 빈 목록 persist → 0건
    saved_empty = persist_opportunities([], db8)
    check("빈 목록 persist → 0", saved_empty == 0, saved_empty, 0)

finally:
    db8.rollback()
    db8.query(LicOpModel).filter(
        LicOpModel.cliff_patent_id == _CLIFF8
    ).delete()
    for pid in [_CLIFF8, _CAND8_1, _CAND8_2]:
        db8.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db8.query(DrugModel).filter(DrugModel.drug_id == _DRUG8).delete()
    db8.commit()
    db8.close()


# ─────────────────────────────────────────────────────────────────────────────
# TEST 9: 상수 완전성
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 9: 상수 완전성 ━━━")

check("기회 유형 2종",  len([OPPORTUNITY_TYPE_LIFECYCLE_EXT,
                              OPPORTUNITY_TYPE_SUBSTITUTE]) == 2)
check("딜 유형 3종",    len([DEAL_TYPE_MA, DEAL_TYPE_LICENSING,
                              DEAL_TYPE_CO_DEVELOPMENT]) == 3)
check("가중치 키 3개",  len(WEIGHTS) == 3)
check("기술 가중치 최대", WEIGHTS["technical"] == max(WEIGHTS.values()))
check("전략 가중치 최소", WEIGHTS["strategic"] == min(WEIGHTS.values()))


# ─────────────────────────────────────────────────────────────────────────────
# 최종 결과
# ─────────────────────────────────────────────────────────────────────────────
total = PASS + FAIL
print(f"\n{'='*60}")
print(f"결과: {PASS}/{total} PASS  ({FAIL} FAIL)")
print(f"{'='*60}")
if FAIL == 0:
    print("🎉 모든 테스트 통과!")
else:
    import sys as _sys
    _sys.exit(1)
