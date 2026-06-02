"""valuation_enricher.py 단위 테스트.

테스트 데이터 prefix: _TVE_ (test valuation enricher)
"""
import sys
import tempfile
import os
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

from src.analysis.valuation_enricher import (
    fetch_yfinance_market_cap,
    load_manual_csv,
    generate_enrichment_csv,
    resolve_valuation,
    build_enrichment_map,
    get_unresolved_companies,
    _KR_EXCHANGE_SUFFIXES,
    _VC_BACKED_COMPANY_TYPES,
)
from src.analysis.strategic_scorer import (
    VALUATION_SOURCE_YFINANCE,
    VALUATION_SOURCE_MANUAL_CSV,
    VALUATION_SOURCE_PROXY,
)

check("fetch_yfinance_market_cap callable",  callable(fetch_yfinance_market_cap))
check("load_manual_csv callable",            callable(load_manual_csv))
check("generate_enrichment_csv callable",    callable(generate_enrichment_csv))
check("resolve_valuation callable",          callable(resolve_valuation))
check("build_enrichment_map callable",       callable(build_enrichment_map))
check("get_unresolved_companies callable",   callable(get_unresolved_companies))
check("_KR_EXCHANGE_SUFFIXES 포함 .KS",     ".KS" in _KR_EXCHANGE_SUFFIXES)
check("_KR_EXCHANGE_SUFFIXES 포함 .KQ",     ".KQ" in _KR_EXCHANGE_SUFFIXES)
check("_VC_BACKED_COMPANY_TYPES 포함 startup",
      "startup" in _VC_BACKED_COMPANY_TYPES)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 2: fetch_yfinance_market_cap — 실패 케이스
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 2: fetch_yfinance_market_cap (실패 케이스) ━━━")

# 존재하지 않는 티커 → None
got = fetch_yfinance_market_cap("INVALID_TICKER_XYZ_999")
check("존재하지 않는 티커 → None", got is None, got, None)

# 빈 문자열 → None (yfinance 에러 처리)
got = fetch_yfinance_market_cap("")
check("빈 문자열 ticker → None", got is None, got, None)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 3: load_manual_csv
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 3: load_manual_csv ━━━")

# 임시 CSV 파일 생성
_CSV_CONTENT = """\
# 분석 대상: US123456 | 생성: 2026-01-01
# PitchBook 조회 후 빈 칸을 채워주세요
company_name,market_cap_usd_m,total_funding_usd_m,last_round_type,last_round_year,employees
"BioTech Alpha",150.5,,,,
"StartupBeta",,80.0,Series B,2023,200
"EmptyRow",,,,,
"""

with tempfile.NamedTemporaryFile(
    mode="w", suffix=".csv", delete=False, encoding="utf-8"
) as f:
    f.write(_CSV_CONTENT)
    _tmp_csv = f.name

try:
    data = load_manual_csv(_tmp_csv)

    check("BioTech Alpha 로드",         "BioTech Alpha" in data)
    check("BioTech Alpha market_cap",
          abs((data.get("BioTech Alpha", {}).get("market_cap_usd_m") or 0) - 150.5) < 0.01,
          data.get("BioTech Alpha", {}).get("market_cap_usd_m"), 150.5)

    check("StartupBeta total_funding",
          abs((data.get("StartupBeta", {}).get("total_funding_usd_m") or 0) - 80.0) < 0.01,
          data.get("StartupBeta", {}).get("total_funding_usd_m"), 80.0)
    check("StartupBeta last_round_type",
          data.get("StartupBeta", {}).get("last_round_type") == "Series B",
          data.get("StartupBeta", {}).get("last_round_type"), "Series B")
    check("EmptyRow 시 None 값",
          data.get("EmptyRow", {}).get("market_cap_usd_m") is None)

    # 존재하지 않는 파일
    data_missing = load_manual_csv("/nonexistent/path.csv")
    check("파일 미존재 → 빈 dict",  data_missing == {}, data_missing, {})

finally:
    os.unlink(_tmp_csv)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 4: generate_enrichment_csv
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 4: generate_enrichment_csv ━━━")

class FC:
    """Fake Company for CSV generation."""
    def __init__(self, name):
        self.name = name

companies_for_csv = [FC("Hanmi"), FC("AlvoTech"), FC("NovaBay")]
csv_str = generate_enrichment_csv(
    cliff_patent_id="US9876543",
    companies=companies_for_csv,
    run_date=date(2026, 3, 13),
)

check("generate_enrichment_csv → 문자열", isinstance(csv_str, str))
check("cliff_patent_id 포함",             "US9876543" in csv_str)
check("run_date 포함",                    "2026-03-13" in csv_str)
check("Hanmi 기업명 포함",                "Hanmi" in csv_str)
check("company_name 헤더 포함",           "company_name" in csv_str)
check("market_cap_usd_m 헤더 포함",       "market_cap_usd_m" in csv_str)

# 빈 기업 목록 → 헤더만 있음
csv_empty = generate_enrichment_csv("US000", [], date(2026, 1, 1))
check("빈 기업 목록 → 헤더만", "company_name" in csv_empty and "Hanmi" not in csv_empty)


# ─────────────────────────────────────────────────────────────────────────────
# TEST 5: resolve_valuation — manual_csv 경로
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 5: resolve_valuation (manual_csv 경로) ━━━")

class FakeCompany:
    """Fake Company for resolve_valuation tests."""
    def __init__(self, name="TestCo", is_listed=False, stock_code=None,
                 company_type="startup", patent_count=5):
        self.company_id   = f"_TVE_{name}"
        self.name         = name
        self.is_listed    = is_listed
        self.stock_code   = stock_code
        self.company_type = company_type
        self.patent_count = patent_count

# company = None → proxy
cap, src = resolve_valuation(None, None)
check("company=None → proxy",
      cap is None and src == VALUATION_SOURCE_PROXY, (cap, src))

# 비상장 + manual_csv 없음 → proxy
co_unlisted = FakeCompany("BioX", is_listed=False)
cap, src = resolve_valuation(co_unlisted, None)
check("비상장 + manual_csv 없음 → proxy",
      cap is None and src == VALUATION_SOURCE_PROXY, (cap, src))

# manual_csv 에 market_cap 있음 → manual_csv
manual = {"BioX": {"market_cap_usd_m": 300.0, "total_funding_usd_m": None}}
cap, src = resolve_valuation(co_unlisted, manual)
check("manual_csv market_cap → MANUAL_CSV + 300.0M",
      src == VALUATION_SOURCE_MANUAL_CSV and abs(cap - 300.0) < 0.01,
      (cap, src), (300.0, VALUATION_SOURCE_MANUAL_CSV))

# manual_csv 에 total_funding 만 있음 → market_cap = funding × 2.5
manual_funding = {"BioX": {"market_cap_usd_m": None, "total_funding_usd_m": 100.0}}
cap, src = resolve_valuation(co_unlisted, manual_funding)
check("manual_csv total_funding×2.5 → MANUAL_CSV + 250.0M",
      src == VALUATION_SOURCE_MANUAL_CSV and abs(cap - 250.0) < 0.01,
      (cap, src), (250.0, VALUATION_SOURCE_MANUAL_CSV))

# manual_csv 에 기업명 없음 → proxy
manual_other = {"OtherCo": {"market_cap_usd_m": 500.0}}
cap, src = resolve_valuation(co_unlisted, manual_other)
check("manual_csv 기업명 불일치 → proxy",
      cap is None and src == VALUATION_SOURCE_PROXY, (cap, src))


# ─────────────────────────────────────────────────────────────────────────────
# TEST 6: DB — build_enrichment_map
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 6: build_enrichment_map (DB) ━━━")

from src.db.connection import SessionLocal
from src.db.models import (
    Company as CompanyModel,
    CompanyPatentMatch as CPMModel,
    Patent as PatentModel,
    Drug as DrugModel,
)

_PFX6   = "_TVE6_"
_DRUG6  = "_TVED_06"
_P6_A   = f"{_PFX6}PA"   # CompanyPatentMatch 연결 있음
_P6_B   = f"{_PFX6}PB"   # assignee 이름 매칭
_P6_C   = f"{_PFX6}PC"   # 회사 없음
_CO6_A  = f"{_PFX6}COA"
_CO6_B  = f"{_PFX6}COB"

db6 = SessionLocal()
try:
    # ── 정리 ──
    db6.query(CPMModel).filter(CPMModel.patent_id.in_([_P6_A, _P6_B, _P6_C])).delete(synchronize_session=False)
    for pid in [_P6_A, _P6_B, _P6_C]:
        db6.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db6.query(DrugModel).filter(DrugModel.drug_id == _DRUG6).delete()
    for cid in [_CO6_A, _CO6_B]:
        db6.query(CompanyModel).filter(CompanyModel.company_id == cid).delete()
    db6.commit()

    # ── Company 삽입 ──
    co_a = CompanyModel(
        company_id=_CO6_A, name="_TVE_CompanyA",
        is_listed=False, stock_code=None,
        company_type="startup", patent_count=8,
    )
    co_b = CompanyModel(
        company_id=_CO6_B, name="_TVE_CompanyB",
        is_listed=False, stock_code=None,
        company_type="sme", patent_count=3,
    )
    db6.add_all([co_a, co_b])
    db6.flush()

    # ── Drug 삽입 ──
    db6.add(DrugModel(drug_id=_DRUG6, brand_name="_TVE_Drug6",
                      therapeutic_area="oncology"))
    db6.flush()

    # ── Patent 삽입 ──
    p_a = PatentModel(patent_id=_P6_A, country="US",
                      assignee="_TVE_CompanyA",
                      ipc_codes=["A61K"], drug_id=_DRUG6,
                      expiry_date_nominal=date(2030, 1, 1),
                      expiry_date_effective=date(2030, 1, 1))
    p_b = PatentModel(patent_id=_P6_B, country="KR",
                      assignee="_TVE_CompanyB",    # 이름 매칭으로 연결
                      ipc_codes=["C07D"],
                      expiry_date_nominal=date(2031, 1, 1),
                      expiry_date_effective=date(2031, 1, 1))
    p_c = PatentModel(patent_id=_P6_C, country=None,
                      assignee=None,
                      ipc_codes=[],
                      expiry_date_nominal=date(2032, 1, 1),
                      expiry_date_effective=date(2032, 1, 1))
    db6.add_all([p_a, p_b, p_c])
    db6.flush()

    # P_A 에 CompanyPatentMatch 추가
    db6.add(CPMModel(company_id=_CO6_A, patent_id=_P6_A,
                     base_patent_id=_P6_A))
    db6.commit()

    # manual_csv 없이 build_enrichment_map 호출
    emap = build_enrichment_map(
        candidates=[p_a, p_b, p_c],
        db=db6,
        manual_csv=None,
    )

    check("enrichment_map 키 3개", len(emap) == 3, len(emap), 3)

    # P_A: CompanyPatentMatch로 연결 → company 있음
    check("P_A company 조회 (CPM)",
          emap[_P6_A].get("company") is not None,
          emap[_P6_A].get("company"))
    check("P_A valuation_source = proxy",
          emap[_P6_A]["valuation_source"] == VALUATION_SOURCE_PROXY,
          emap[_P6_A]["valuation_source"])
    check("P_A is_vc_backed = True (startup)",
          emap[_P6_A]["is_vc_backed"] is True,
          emap[_P6_A]["is_vc_backed"])
    check("P_A geo_coverage = ['US']",
          emap[_P6_A]["geo_coverage"] == ["US"],
          emap[_P6_A]["geo_coverage"], ["US"])
    check("P_A has_ipr_history = False",
          emap[_P6_A]["has_ipr_history"] is False)

    # P_B: assignee 이름 매칭
    check("P_B company 조회 (assignee 매칭)",
          emap[_P6_B].get("company") is not None)
    check("P_B is_vc_backed = False (sme)",
          emap[_P6_B]["is_vc_backed"] is False,
          emap[_P6_B]["is_vc_backed"])

    # P_C: company 없음
    check("P_C company = None",
          emap[_P6_C].get("company") is None,
          emap[_P6_C].get("company"))
    # Patent.country 에 default="US" 가 있어 SQLAlchemy 가 None → "US" 로 대체함
    # → geo_coverage = ["US"] 또는 None 모두 허용
    p_c_geo = emap[_P6_C]["geo_coverage"]
    check("P_C geo_coverage = None 또는 ['US'] (country default 적용)",
          p_c_geo is None or p_c_geo == ["US"],
          p_c_geo)

    # manual_csv 주입하면 Tier 2 적용
    manual = {"_TVE_CompanyA": {"market_cap_usd_m": 180.0, "total_funding_usd_m": None}}
    emap2 = build_enrichment_map(
        candidates=[p_a],
        db=db6,
        manual_csv=manual,
    )
    check("manual_csv 주입 → MANUAL_CSV",
          emap2[_P6_A]["valuation_source"] == VALUATION_SOURCE_MANUAL_CSV,
          emap2[_P6_A]["valuation_source"])
    check("manual_csv 주입 → market_cap=180.0",
          abs((emap2[_P6_A]["market_cap_usd_m"] or 0) - 180.0) < 0.01,
          emap2[_P6_A]["market_cap_usd_m"])

finally:
    db6.rollback()
    db6.query(CPMModel).filter(CPMModel.patent_id.in_([_P6_A, _P6_B, _P6_C])).delete(synchronize_session=False)
    for pid in [_P6_A, _P6_B, _P6_C]:
        db6.query(PatentModel).filter(PatentModel.patent_id == pid).delete()
    db6.query(DrugModel).filter(DrugModel.drug_id == _DRUG6).delete()
    for cid in [_CO6_A, _CO6_B]:
        db6.query(CompanyModel).filter(CompanyModel.company_id == cid).delete()
    db6.commit()
    db6.close()


# ─────────────────────────────────────────────────────────────────────────────
# TEST 7: get_unresolved_companies
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 7: get_unresolved_companies ━━━")

class _FakeCo:
    def __init__(self, company_id, name):
        self.company_id = company_id
        self.name = name

_co1 = _FakeCo("C1", "Alpha")
_co2 = _FakeCo("C2", "Beta")

_emap_mixed = {
    "P1": {"valuation_source": VALUATION_SOURCE_PROXY,    "company": _co1},
    "P2": {"valuation_source": VALUATION_SOURCE_YFINANCE,  "company": _co2},
    "P3": {"valuation_source": VALUATION_SOURCE_PROXY,    "company": _co1},  # duplicate co1
    "P4": {"valuation_source": VALUATION_SOURCE_PROXY,    "company": None},  # no company
}

unresolved = get_unresolved_companies(_emap_mixed)
unresolved_ids = {c.company_id for c in unresolved}

check("unresolved 기업 수 = 1 (co1만, co2는 yfinance)",
      len(unresolved) == 1, len(unresolved), 1)
check("unresolved 에 co1(Alpha) 포함",
      "C1" in unresolved_ids, unresolved_ids)
check("unresolved 에 co2(Beta) 미포함",
      "C2" not in unresolved_ids, unresolved_ids)

# 모두 해결된 경우 → 빈 리스트
_emap_all_resolved = {
    "P1": {"valuation_source": VALUATION_SOURCE_YFINANCE,  "company": _co1},
    "P2": {"valuation_source": VALUATION_SOURCE_MANUAL_CSV,"company": _co2},
}
check("모두 resolved → 빈 리스트",
      get_unresolved_companies(_emap_all_resolved) == [])

# 빈 맵
check("빈 enrichment_map → 빈 리스트",
      get_unresolved_companies({}) == [])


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
    sys.exit(1)
