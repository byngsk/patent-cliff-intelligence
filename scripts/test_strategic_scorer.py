"""strategic_scorer.py 단위 테스트.

Stage 4 전략적 적합성 평가 모든 함수를 검증한다.
테스트 데이터 prefix: _TSS_ (test strategic scorer)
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
# TEST 1: Import + 상수 검증
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 1: Import + 상수 ━━━")

from src.analysis.strategic_scorer import (
    # 밸류에이션 소스
    VALUATION_SOURCE_YFINANCE,
    VALUATION_SOURCE_MANUAL_CSV,
    VALUATION_SOURCE_PROXY,
    # 경쟁 구도
    COMPETITION_EXCLUSIVE,
    COMPETITION_LIMITED,
    COMPETITION_AUCTION,
    # private (직접 테스트)
    _geo_score,
    # 공개 함수
    deal_feasibility_score,
    portfolio_complementarity,
    patent_defensibility_score,
    competition_score,
    strategic_score,
    stage4_score_all,
)

check('VALUATION_SOURCE_YFINANCE = "yfinance"',   VALUATION_SOURCE_YFINANCE   == "yfinance")
check('VALUATION_SOURCE_MANUAL_CSV = "manual_csv"', VALUATION_SOURCE_MANUAL_CSV == "manual_csv")
check('VALUATION_SOURCE_PROXY = "proxy"',         VALUATION_SOURCE_PROXY      == "proxy")
check('COMPETITION_EXCLUSIVE = "exclusive"',       COMPETITION_EXCLUSIVE == "exclusive")
check('COMPETITION_LIMITED = "limited"',           COMPETITION_LIMITED   == "limited")
check('COMPETITION_AUCTION = "auction"',           COMPETITION_AUCTION   == "auction")
check("deal_feasibility_score callable",      callable(deal_feasibility_score))
check("portfolio_complementarity callable",   callable(portfolio_complementarity))
check("patent_defensibility_score callable",  callable(patent_defensibility_score))
check("competition_score callable",           callable(competition_score))
check("strategic_score callable",             callable(strategic_score))
check("stage4_score_all callable",            callable(stage4_score_all))


# ─────────────────────────────────────────────────────────────────────────────
# TEST 2: deal_feasibility_score — Proxy 모드 (market_cap 없음)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 2: deal_feasibility_score (Proxy 모드) ━━━")

class FC:
    """테스트용 Company 대역 (patent_count 만 필요)."""
    def __init__(self, patent_count=0):
        self.patent_count = patent_count

# company=None → patent_count=0 → 0점
got = deal_feasibility_score(None)
check("company=None → 0.0", got == 0.0, got, 0.0)

# patent_count=0 → 0점
got = deal_feasibility_score(FC(0))
check("patent_count=0 → 0.0", got == 0.0, got, 0.0)

# patent_count=5 → 10점 (5×2=10)
got = deal_feasibility_score(FC(5))
check("patent_count=5 → 10.0", got == 10.0, got, 10.0)

# patent_count=10 → 20점 (cap)
got = deal_feasibility_score(FC(10))
check("patent_count=10 → 20.0 (cap)", got == 20.0, got, 20.0)

# patent_count=15 → 20점 (cap 초과)
got = deal_feasibility_score(FC(15))
check("patent_count=15 → 20.0 (capped)", got == 20.0, got, 20.0)

# is_vc_backed=True + patent_count=5 → 10+5=15점
got = deal_feasibility_score(FC(5), is_vc_backed=True)
check("patent_count=5 + VC → 15.0", got == 15.0, got, 15.0)

# is_vc_backed=True + patent_count=10 → min(20+5, 20) = 20점
got = deal_feasibility_score(FC(10), is_vc_backed=True)
check("patent_count=10 + VC → 20.0 (VC cap)", got == 20.0, got, 20.0)

# has_licensing_history=True는 proxy 모드에서 무시
got = deal_feasibility_score(FC(5), has_licensing_history=True)
check("proxy + has_licensing_history 무시 → 10.0", got == 10.0, got, 10.0)

# market_cap=None + source="yfinance" → still Proxy (market_cap is None)
got = deal_feasibility_score(FC(3), market_cap_usd_m=None,
                              valuation_source=VALUATION_SOURCE_YFINANCE)
check("market_cap=None + yfinance src → proxy 모드 (6.0)", got == 6.0, got, 6.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 3: deal_feasibility_score — Tier 모드 (실제 시총 데이터)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 3: deal_feasibility_score (Tier 모드) ━━━")

def _tier(cap, source=VALUATION_SOURCE_YFINANCE, vc=False, lic=False):
    return deal_feasibility_score(
        None, market_cap_usd_m=cap, valuation_source=source,
        is_vc_backed=vc, has_licensing_history=lic,
    )

# 시총 구간별 기본 점수
got = _tier(100)
check("시총 100M (<200) → 35.0",  got == 35.0, got, 35.0)

got = _tier(300)
check("시총 300M (<500) → 25.0",  got == 25.0, got, 25.0)

got = _tier(1000)
check("시총 1000M (<2000) → 15.0", got == 15.0, got, 15.0)

got = _tier(3000)
check("시총 3000M (≥2000) → 5.0",  got == 5.0, got, 5.0)

# 라이센싱 이력 보너스 (+15, cap 35)
got = _tier(100, lic=True)
check("100M + licensing → 35.0 (이미 cap)",  got == 35.0, got, 35.0)

got = _tier(300, lic=True)
check("300M + licensing → 35.0 (25+15→cap)", got == 35.0, got, 35.0)

got = _tier(3000, lic=True)
check("3000M + licensing → 20.0 (5+15)",      got == 20.0, got, 20.0)

# VC 보너스 (+10, cap 35)
got = _tier(1000, vc=True)
check("1000M + VC → 25.0 (15+10)",  got == 25.0, got, 25.0)

# 두 보너스 합산 cap 35
got = _tier(1000, vc=True, lic=True)
check("1000M + VC + licensing → 35.0 (15+10+15→cap)", got == 35.0, got, 35.0)

# manual_csv 소스도 Tier 모드
got = deal_feasibility_score(
    None, market_cap_usd_m=200,
    valuation_source=VALUATION_SOURCE_MANUAL_CSV,
)
check("manual_csv + 200M (<500) → 25.0", got == 25.0, got, 25.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 4: _geo_score — 순수 함수
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 4: _geo_score ━━━")

check("geo=None → 3.0",              _geo_score(None)                      == 3.0)
check("geo=[] → 3.0",                _geo_score([])                        == 3.0)
check("geo=['US'] → 3.0",            _geo_score(["US"])                    == 3.0)
check("geo=['EU'] → 0.0 (US 없음)",  _geo_score(["EU"])                    == 0.0)
check("geo=['US','EU'] → 6.0",       _geo_score(["US", "EU"])              == 6.0)
check("geo=['US','EP'] → 6.0",       _geo_score(["US", "EP"])              == 6.0)
check("geo=['US','EU','JP'] → 10.0", _geo_score(["US", "EU", "JP"])        == 10.0)
check("geo=['US','EP','EU','JP'] → 10.0",
      _geo_score(["US", "EP", "EU", "JP"])                                  == 10.0)
check("geo=['US','EU','JPN'] → 10.0 (JPN 정규화)",
      _geo_score(["US", "EU", "JPN"])                                       == 10.0)
check("geo=['US','JP'] → 3.0 (EU 없어 6점 못 됨)",
      _geo_score(["US", "JP"])                                              == 3.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 5: patent_defensibility_score — 순수 함수
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 5: patent_defensibility_score ━━━")

class FP:
    """테스트용 Patent 대역 (country 만 필요)."""
    def __init__(self, country="US", *, patent_id="_FP_", assignee=None, ipc=None):
        self.patent_id  = patent_id
        self.country    = country
        self.assignee   = assignee
        self.ipc_codes  = ipc

# IPR 없음 + US+EU+JP → 10 + 10 = 20점 (최대)
got = patent_defensibility_score(FP("US"), geo_coverage=["US", "EU", "JP"],
                                  has_ipr_history=False)
check("IPR 없음 + US+EU+JP → 20.0 (최대)", got == 20.0, got, 20.0)

# IPR 있음 + US+EU+JP → 0 + 10 = 10점
got = patent_defensibility_score(FP("US"), geo_coverage=["US", "EU", "JP"],
                                  has_ipr_history=True)
check("IPR 있음 + US+EU+JP → 10.0", got == 10.0, got, 10.0)

# IPR 없음 + US+EU → 10 + 6 = 16점
got = patent_defensibility_score(FP("US"), geo_coverage=["US", "EU"],
                                  has_ipr_history=False)
check("IPR 없음 + US+EU → 16.0", got == 16.0, got, 16.0)

# IPR 없음 + geo=None, country=US → 10 + 3 = 13점 (country 폴백)
got = patent_defensibility_score(FP("US"), geo_coverage=None,
                                  has_ipr_history=False)
check("IPR 없음 + geo=None, country=US → 13.0 (폴백)", got == 13.0, got, 13.0)

# IPR 있음 + geo=None, country=US → 0 + 3 = 3점
got = patent_defensibility_score(FP("US"), geo_coverage=None,
                                  has_ipr_history=True)
check("IPR 있음 + geo=None → 3.0", got == 3.0, got, 3.0)

# IPR 없음 + EU만 → 10 + 0 = 10점 (US 없음)
got = patent_defensibility_score(FP("EU"), geo_coverage=["EU"],
                                  has_ipr_history=False)
check("IPR 없음 + EU만 → 10.0 (geo 0점)", got == 10.0, got, 10.0)

# IPR 없음 + geo=None, country=None → 10 + 3 = 13점 (기본 3점)
got = patent_defensibility_score(FP(None), geo_coverage=None,
                                  has_ipr_history=False)
check("IPR 없음 + geo=None, country=None → 13.0 (기본)", got == 13.0, got, 13.0)

# 완전 최소: IPR 있음 + geo=["EU"] → 0 + 0 = 0점
got = patent_defensibility_score(FP("EU"), geo_coverage=["EU"],
                                  has_ipr_history=True)
check("IPR 있음 + EU만 → 0.0 (최소)", got == 0.0, got, 0.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 6: competition_score
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 6: competition_score ━━━")

check('"exclusive" → 15.0', competition_score(COMPETITION_EXCLUSIVE) == 15.0)
check('"limited" → 8.0',    competition_score(COMPETITION_LIMITED)   == 8.0)
check('"auction" → 2.0',    competition_score(COMPETITION_AUCTION)   == 2.0)
check('"unknown" → 8.0 (fallback limited)',
      competition_score("unknown_value") == 8.0)
check("default 인수 없음 → 8.0",
      competition_score() == 8.0)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 7: portfolio_complementarity (DB)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 7: portfolio_complementarity (DB) ━━━")

from src.db.connection import SessionLocal
from src.db.models import Patent as PatentModel

_ORIG7    = "_TSS_OrigCo7"
_PPFX7   = "_TSSP7_"

# cliff patent과 originator 포트폴리오 특허 (DB에 저장해야 함)
_ORIG_PATENTS_7 = [
    # OrigCo7: A61K(서브클래스), C07D(서브클래스) 보유
    (f"{_PPFX7}OR01", _ORIG7, ["A61K31/655", "C07D0010"]),  # A61K + C07D
    (f"{_PPFX7}OR02", _ORIG7, ["A61K9/10"]),                # A61K
]

_CLIFF7 = f"{_PPFX7}CLIFF"
_CAND7A = f"{_PPFX7}CAND_A"   # A61K만 → 완전 중복 (0점)
_CAND7B = f"{_PPFX7}CAND_B"   # G06F만 → 신규 공백 (30점)
_CAND7C = f"{_PPFX7}CAND_C"   # A61K + G06F → 부분 보완 (15점)
_CLIFF7_NOASSIGN = f"{_PPFX7}CLIFF_NA"  # assignee=None → 30점

db7 = SessionLocal()
try:
    # 정리
    for pid in [_CLIFF7, _CLIFF7_NOASSIGN, _CAND7A, _CAND7B, _CAND7C]:
        db7.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    for pid, *_ in _ORIG_PATENTS_7:
        db7.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db7.commit()

    # originator 포트폴리오 삽입
    for pid, assignee, ipc in _ORIG_PATENTS_7:
        db7.add(PatentModel(
            patent_id=pid,
            assignee=assignee,
            ipc_codes=ipc,
            expiry_date_nominal=date(2030, 1, 1),
            expiry_date_effective=date(2030, 1, 1),
        ))
    db7.commit()

    # cliff_patent (DB에 있어야 originator 쿼리가 동작)
    cliff_7 = PatentModel(
        patent_id=_CLIFF7,
        assignee=_ORIG7,
        ipc_codes=["A61K31/100"],
        expiry_date_nominal=date(2025, 6, 1),
        expiry_date_effective=date(2025, 6, 1),
    )

    cliff_na = PatentModel(
        patent_id=_CLIFF7_NOASSIGN,
        assignee=None,
        ipc_codes=["A61K31/100"],
        expiry_date_nominal=date(2025, 6, 1),
        expiry_date_effective=date(2025, 6, 1),
    )

    # Candidate A: A61K만 → candidate_sub={A61K}, originator_sub⊇{A61K,C07D}
    # overlap = 1/1 = 1.0 > 0.8 → 0점
    cand_a = PatentModel(
        patent_id=_CAND7A,
        assignee="_TSS_TargetCo",
        ipc_codes=["A61K31/200"],
        expiry_date_nominal=date(2035, 1, 1),
        expiry_date_effective=date(2035, 1, 1),
    )
    got_a = portfolio_complementarity(cliff_7, cand_a, db7)
    check("Candidate A (overlap=1.0) → 0.0", got_a == 0.0, got_a, 0.0)

    # Candidate B: G06F만 → overlap = 0/1 = 0.0 ≤ 0.4 → 30점
    cand_b = PatentModel(
        patent_id=_CAND7B,
        assignee="_TSS_TargetCo",
        ipc_codes=["G06F0001"],
        expiry_date_nominal=date(2035, 1, 1),
        expiry_date_effective=date(2035, 1, 1),
    )
    got_b = portfolio_complementarity(cliff_7, cand_b, db7)
    check("Candidate B (overlap=0.0) → 30.0", got_b == 30.0, got_b, 30.0)

    # Candidate C: A61K + G06F → candidate_sub={A61K,G06F}, originator_sub⊇{A61K,C07D}
    # overlap = 1/2 = 0.5 > 0.4 → 15점
    cand_c = PatentModel(
        patent_id=_CAND7C,
        assignee="_TSS_TargetCo",
        ipc_codes=["A61K31/200", "G06F0001"],
        expiry_date_nominal=date(2035, 1, 1),
        expiry_date_effective=date(2035, 1, 1),
    )
    got_c = portfolio_complementarity(cliff_7, cand_c, db7)
    check("Candidate C (overlap=0.5) → 15.0", got_c == 15.0, got_c, 15.0)

    # Candidate with ipc_codes=None → 15점 (데이터 없음)
    cand_noipc = PatentModel(
        patent_id=f"{_PPFX7}CAND_NOIPC",
        assignee="_TSS_TargetCo",
        ipc_codes=None,
        expiry_date_nominal=date(2035, 1, 1),
        expiry_date_effective=date(2035, 1, 1),
    )
    got_ni = portfolio_complementarity(cliff_7, cand_noipc, db7)
    check("Candidate ipc=None → 15.0 (중립)", got_ni == 15.0, got_ni, 15.0)

    # cliff_patent with assignee=None → originator_ipcs={} → 30점
    got_na = portfolio_complementarity(cliff_na, cand_a, db7)
    check("cliff assignee=None → 30.0 (originator 데이터 없음)", got_na == 30.0, got_na, 30.0)

finally:
    db7.rollback()
    for pid in [_CLIFF7, _CLIFF7_NOASSIGN, _CAND7A, _CAND7B, _CAND7C,
                f"{_PPFX7}CAND_NOIPC"]:
        db7.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    for pid, *_ in _ORIG_PATENTS_7:
        db7.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db7.commit()
    db7.close()


# ─────────────────────────────────────────────────────────────────────────────
# TEST 8: strategic_score 종합 (DB)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 8: strategic_score 종합 (DB) ━━━")
# 시나리오:
#   Company: patent_count=5 → Proxy → deal_feasibility = 5×2 = 10점
#   Cliff patent assignee="_TSS_OrigCo8" → originator 특허 IPC: A61K, C07D
#   Candidate IPC: G06F → overlap=0/1=0.0 → complementarity = 30점
#   geo_coverage=["US","EU","JP"] + has_ipr_history=False → defensibility = 20점
#   competition_status="exclusive" → 15점
#   → TOTAL = 10 + 30 + 20 + 15 = 75점

from src.db.models import Company as CompanyModel

_ORIG8       = "_TSS_OrigCo8"
_PPFX8       = "_TSSP8_"
_CMP8        = "_TSSCMP8_"

_ORIG_PATS8 = [
    (f"{_PPFX8}OR01", _ORIG8, ["A61K31/655"]),
    (f"{_PPFX8}OR02", _ORIG8, ["C07D0010"]),
]
_CLIFF8 = f"{_PPFX8}CLIFF"
_CAND8  = f"{_PPFX8}CAND"

db8 = SessionLocal()
try:
    # 정리
    for pid in [_CLIFF8, _CAND8]:
        db8.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    for pid, *_ in _ORIG_PATS8:
        db8.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db8.query(CompanyModel).filter(CompanyModel.company_id == _CMP8).delete()
    db8.commit()

    # Company 삽입
    company8 = CompanyModel(
        company_id=_CMP8,
        name="_TSS기업8",
        patent_count=5,
    )
    db8.add(company8)
    db8.flush()  # FK 참조 가능 상태로 반영

    # originator 포트폴리오
    for pid, assignee, ipc in _ORIG_PATS8:
        db8.add(PatentModel(
            patent_id=pid, assignee=assignee,
            ipc_codes=ipc,
            expiry_date_nominal=date(2025, 1, 1),
            expiry_date_effective=date(2025, 1, 1),
        ))
    db8.commit()

    cliff8 = PatentModel(
        patent_id=_CLIFF8, assignee=_ORIG8,
        ipc_codes=["A61K31/100"],
        expiry_date_nominal=date(2025, 6, 1),
        expiry_date_effective=date(2025, 6, 1),
    )
    cand8 = PatentModel(
        patent_id=_CAND8, assignee="_TSS_TargetCo8",
        ipc_codes=["G06F17/00"],
        expiry_date_nominal=date(2038, 1, 1),
        expiry_date_effective=date(2038, 1, 1),
        country="US",
    )

    total8, bd8 = strategic_score(
        cliff_patent=cliff8,
        candidate_patent=cand8,
        company=company8,
        db=db8,
        # Proxy 모드 (기본값)
        geo_coverage=["US", "EU", "JP"],
        has_ipr_history=False,
        competition_status=COMPETITION_EXCLUSIVE,
    )

    check("total = 75.0",
          total8 == 75.0, total8, 75.0)
    check("deal_feasibility_score = 10.0 (patent_count=5, proxy)",
          bd8["deal_feasibility_score"] == 10.0,
          bd8["deal_feasibility_score"], 10.0)
    check("portfolio_complementarity = 30.0 (G06F 신규)",
          bd8["portfolio_complementarity"] == 30.0,
          bd8["portfolio_complementarity"], 30.0)
    check("patent_defensibility_score = 20.0 (US+EU+JP, no IPR)",
          bd8["patent_defensibility_score"] == 20.0,
          bd8["patent_defensibility_score"], 20.0)
    check("competition_score = 15.0 (exclusive)",
          bd8["competition_score"] == 15.0,
          bd8["competition_score"], 15.0)
    check("breakdown valuation_source = proxy",
          bd8["valuation_source"] == VALUATION_SOURCE_PROXY)
    check("breakdown competition_status = exclusive",
          bd8["competition_status"] == COMPETITION_EXCLUSIVE)

finally:
    db8.rollback()
    for pid in [_CLIFF8, _CAND8]:
        db8.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    for pid, *_ in _ORIG_PATS8:
        db8.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db8.query(CompanyModel).filter(CompanyModel.company_id == _CMP8).delete()
    db8.commit()
    db8.close()


# ─────────────────────────────────────────────────────────────────────────────
# TEST 9: stage4_score_all + enrichment_map (DB)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 9: stage4_score_all + enrichment_map (DB) ━━━")
# 3개 후보:
#   P1: Proxy 기본 (patent_count=0) → deal=0, comp=30, def=13, compet=8 → 51점
#   P2: enrichment으로 보강 (Tier: cap=150M, geo=US+EU+JP, exclusive) → 35+30+20+15=100점
#   P3: Proxy + VC backed (patent_count=3, vc=True) → 3+5=8→6+5=11? wait...
#       patent_count=3 → 6, vc → min(6+5, 20)=11, comp=0(A61K overlap), def=13, compet=8 → 32점
#
# stage3_results[(P1,50,60), (P2,45,55), (P3,48,52)]
# 예상 strategic 정렬: P2(100) > P1(51) > P3 (0+30+13+8=51 for P3? let me recalc)
# P3: deal=11, comp=0(A61K), def=13(US default), compet=8 → 32점
# P1: deal=0(no company), comp=30, def=13, compet=8 → 51점
# P2: 100점 (enriched)
# Sort: P2, P1, P3

_PPFX9   = "_TSSP9_"
_ORIG9   = "_TSS_OrigCo9"
_CMP9    = "_TSSCMP9_"

_ORIG_PATS9 = [
    # OrigCo9: A61K subclass만 보유
    (f"{_PPFX9}OR01", _ORIG9, ["A61K31/655"]),
]
_CLIFF9  = f"{_PPFX9}CLIFF"
_CAND9_1 = f"{_PPFX9}CAND1"   # G06F → comp=30
_CAND9_2 = f"{_PPFX9}CAND2"   # G06F → comp=30 (enriched with yfinance 150M)
_CAND9_3 = f"{_PPFX9}CAND3"   # A61K → comp=0 (complete overlap)

db9 = SessionLocal()
try:
    # 정리
    for pid in [_CLIFF9, _CAND9_1, _CAND9_2, _CAND9_3]:
        db9.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    for pid, *_ in _ORIG_PATS9:
        db9.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db9.query(CompanyModel).filter(CompanyModel.company_id == _CMP9).delete()
    db9.commit()

    # Company for P3
    company9 = CompanyModel(
        company_id=_CMP9,
        name="_TSS기업9",
        patent_count=3,
    )
    db9.add(company9)
    db9.flush()

    for pid, assignee, ipc in _ORIG_PATS9:
        db9.add(PatentModel(
            patent_id=pid, assignee=assignee,
            ipc_codes=ipc,
            expiry_date_nominal=date(2025, 1, 1),
            expiry_date_effective=date(2025, 1, 1),
        ))

    cliff9 = PatentModel(
        patent_id=_CLIFF9, assignee=_ORIG9,
        ipc_codes=["A61K31/100"],
        expiry_date_nominal=date(2025, 6, 1),
        expiry_date_effective=date(2025, 6, 1),
    )

    p9_1 = PatentModel(
        patent_id=_CAND9_1, assignee="_TSS_Co9a",
        ipc_codes=["G06F17/00"],
        expiry_date_nominal=date(2036, 1, 1),
        expiry_date_effective=date(2036, 1, 1),
        country="US",
    )
    p9_2 = PatentModel(
        patent_id=_CAND9_2, assignee="_TSS_Co9b",
        ipc_codes=["G06F17/00"],
        expiry_date_nominal=date(2037, 1, 1),
        expiry_date_effective=date(2037, 1, 1),
        country="US",
    )
    p9_3 = PatentModel(
        patent_id=_CAND9_3, assignee="_TSS_Co9c",
        ipc_codes=["A61K31/200"],
        expiry_date_nominal=date(2035, 1, 1),
        expiry_date_effective=date(2035, 1, 1),
        country="US",
    )

    db9.commit()

    stage3_input = [
        (p9_1, 50.0, 60.0),
        (p9_2, 45.0, 55.0),
        (p9_3, 48.0, 52.0),
    ]

    # enrichment_map: P2에만 Tier 데이터 주입
    enrichment_map = {
        _CAND9_2: {
            "company":              None,
            "market_cap_usd_m":     150.0,          # <200M → 35점
            "valuation_source":     VALUATION_SOURCE_YFINANCE,
            "is_vc_backed":         False,
            "has_licensing_history": False,
            "geo_coverage":         ["US", "EU", "JP"],  # 10점
            "has_ipr_history":      False,               # 10점
            "competition_status":   COMPETITION_EXCLUSIVE,  # 15점
        }
    }

    results9 = stage4_score_all(stage3_input, cliff9, db9, enrichment_map)

    # 결과 검증
    check("stage4 결과 3건",
          len(results9) == 3, len(results9), 3)

    # P2 enriched: 35 + 30 + 20 + 15 = 100점
    strat_p2 = results9[0][3]
    check("P2 enriched 최고점 = 100.0",
          strat_p2 == 100.0, strat_p2, 100.0)

    # DESC 정렬 확인
    scores_desc = [r[3] for r in results9]
    check("strategic_score DESC 정렬",
          scores_desc == sorted(scores_desc, reverse=True),
          scores_desc)

    # 4-tuple 확인
    check("결과가 4-tuple (patent, tech, cml, strat)",
          len(results9[0]) == 4)

    # enrichment 없는 경우 (빈 맵)
    results_no_enrich = stage4_score_all(stage3_input, cliff9, db9, enrichment_map={})
    check("enrichment_map={} → 정상 동작 (3건)",
          len(results_no_enrich) == 3, len(results_no_enrich), 3)

    # enrichment_map=None → 기본값 사용
    results_none_enrich = stage4_score_all(stage3_input, cliff9, db9, enrichment_map=None)
    check("enrichment_map=None → 기본값 사용 (3건)",
          len(results_none_enrich) == 3, len(results_none_enrich), 3)

finally:
    db9.rollback()
    for pid in [_CLIFF9, _CAND9_1, _CAND9_2, _CAND9_3]:
        db9.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    for pid, *_ in _ORIG_PATS9:
        db9.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db9.query(CompanyModel).filter(CompanyModel.company_id == _CMP9).delete()
    db9.commit()
    db9.close()


# ─────────────────────────────────────────────────────────────────────────────
# TEST 10: 상수 완전성 + 최대 합계 = 100
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 10: 상수 완전성 ━━━")

from src.analysis.strategic_scorer import (
    _MAX_DEAL_FEASIBILITY,
    _MAX_COMPLEMENTARITY,
    _MAX_DEFENSIBILITY,
    _MAX_COMPETITION,
    _COMPETITION_SCORES,
)

max_total = _MAX_DEAL_FEASIBILITY + _MAX_COMPLEMENTARITY + _MAX_DEFENSIBILITY + _MAX_COMPETITION
check("최대 합계 = 100점",
      max_total == 100.0, max_total, 100.0)
check("_MAX_DEAL_FEASIBILITY = 35",   _MAX_DEAL_FEASIBILITY == 35.0)
check("_MAX_COMPLEMENTARITY = 30",    _MAX_COMPLEMENTARITY  == 30.0)
check("_MAX_DEFENSIBILITY = 20",      _MAX_DEFENSIBILITY    == 20.0)
check("_MAX_COMPETITION = 15",        _MAX_COMPETITION      == 15.0)
check("_COMPETITION_SCORES 3종",      len(_COMPETITION_SCORES) == 3)
check("exclusive 최고점 = 15",
      _COMPETITION_SCORES[COMPETITION_EXCLUSIVE] == 15.0)
check("auction 최저점 = 2",
      _COMPETITION_SCORES[COMPETITION_AUCTION]   == 2.0)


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
