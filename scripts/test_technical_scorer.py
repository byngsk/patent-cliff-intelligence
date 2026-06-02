#!/usr/bin/env python3
"""technical_scorer.py 전체 테스트 스크립트.

실행 방법:
    cd /Users/byngsk/patent-cliff-intelligence
    python scripts/test_technical_scorer.py
"""

import sys
import traceback
from pathlib import Path
from datetime import date, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv
_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(_ROOT / "config" / ".env")
load_dotenv(_ROOT / ".env")

# ─── 진행 상황 추적 ────────────────────────────────────────────────────────────
PASS = 0
FAIL = 0

def ok(name: str) -> None:
    global PASS
    PASS += 1
    print(f"  ✅ PASS  {name}")

def fail(name: str, msg: str = "") -> None:
    global FAIL
    FAIL += 1
    print(f"  ❌ FAIL  {name}")
    if msg:
        print(f"          {msg[:300]}")


# ─────────────────────────────────────────────────────────────────────────────
# TEST 1: 임포트
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 1: 임포트 ━━━")
try:
    from src.analysis.technical_scorer import (
        _normalize_ipc,
        ipc_overlap_score,
        evergreening_score,
        citation_bonus_score,
        technical_score,
        expand_by_ipc,
        expand_by_lifecycle_extension,
        stage2_filter,
        run_stage1,
        run_stage2,
        _detect_opportunity_type,
        LCE_IPC_PREFIXES,
        LCE_KEYWORDS,
        EVERGREENING_PATTERNS,
        DEFAULT_MIN_TECHNICAL_SCORE,
    )
    ok("모든 공개 함수·상수 임포트")
except Exception as exc:
    fail("임포트", traceback.format_exc())
    sys.exit(1)


# ─────────────────────────────────────────────────────────────────────────────
# 헬퍼: 가짜 Patent 객체 (DB 없이 단위 테스트용)
# ─────────────────────────────────────────────────────────────────────────────
class FP:
    """Fake Patent stub."""
    def __init__(
        self,
        pid: str = "FAKE",
        ipc: list | None = None,
        abstract: str = "",
        claims: str = "",
        expiry: date | None = None,
        drug_id: str | None = None,
        citation_count: int = 0,
        embedding=None,
    ):
        self.patent_id              = pid
        self.ipc_codes              = ipc or []
        self.abstract               = abstract
        self.claims_text            = claims
        self.expiry_date_effective  = expiry
        self.drug_id                = drug_id
        self.citation_count         = citation_count
        self.embedding              = embedding
        self.drug                   = None


# ─────────────────────────────────────────────────────────────────────────────
# TEST 2: _normalize_ipc  &  ipc_overlap_score
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 2: _normalize_ipc / ipc_overlap_score ━━━")

# 2-A  _normalize_ipc 정규화 규칙 확인
try:
    assert _normalize_ipc("A61K 9/")   == "A61K9",    f"→ {_normalize_ipc('A61K 9/')!r}"
    assert _normalize_ipc("A61K31/")   == "A61K31",   f"→ {_normalize_ipc('A61K31/')!r}"
    assert _normalize_ipc("A61K31/655") == "A61K31/655"
    assert _normalize_ipc("a61p 29/00") == "A61P29/00"
    assert _normalize_ipc("C07K")       == "C07K"
    ok("_normalize_ipc 정규화 (공백·후행슬래시 제거, 대문자)")
except AssertionError as exc:
    fail("_normalize_ipc", str(exc))

# 2-B  점수 매핑 (cliff = A61K31/655, A61P29/00)
p_cliff  = FP(pid="C0", ipc=["A61K31/655", "A61P29/00"])

cases = [
    (FP(ipc=["A61K31/655"]),   30.0, "완전 일치 (10+ chars)"),
    (FP(ipc=["A61K31/"]),      20.0, "그룹 수준 trailing-/ 제거 후 6자리 → 20점"),
    (FP(ipc=["A61K31/00"]),    20.0, "그룹 수준 A61K31/00 공통 6자리 (A61K31)"),
    (FP(ipc=["A61K9/"]),       10.0, "서브클래스 수준 A61K (4자리) → 10점"),
    (FP(ipc=["A61K"]),         10.0, "서브클래스 A61K (4자리) → 10점"),
    (FP(ipc=["A"]),             3.0, "섹션 A (1자리) → 3점"),
    (FP(ipc=["C07K"]),          0.0, "불일치 → 0점"),
    (FP(ipc=[]),                0.0, "빈 IPC → 0점"),
]

for cand, expected, label in cases:
    try:
        got = ipc_overlap_score(p_cliff, cand)
        assert got == expected, f"기대 {expected}, 실제 {got}"
        ok(label)
    except AssertionError as exc:
        fail(label, str(exc))

# 2-C  다중 IPC 에서 최고값 선택
try:
    p_multi = FP(ipc=["C07K", "A61K31/655"])  # 최고 30점
    assert ipc_overlap_score(p_cliff, p_multi) == 30.0
    ok("다중 IPC → 최고값 선택")
except AssertionError as exc:
    fail("다중 IPC 최고값", str(exc))

# 2-D  A61P29/00 이 상대 cliff에서 30점 매칭
try:
    p_same_a61p = FP(ipc=["A61P29/00"])
    assert ipc_overlap_score(p_cliff, p_same_a61p) == 30.0
    ok("A61P29/00 완전 일치 (two-sided check)")
except AssertionError as exc:
    fail("A61P29/00 완전 일치", str(exc))


# ─────────────────────────────────────────────────────────────────────────────
# TEST 3: evergreening_score
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 3: evergreening_score ━━━")

try:
    # 새 제형: IPC A61K9 + 키워드 2개
    p_form = FP(
        ipc=["A61K9/10"],
        abstract="A sustained release nanoparticle formulation for extended delivery.",
    )
    s, names = evergreening_score(FP(), p_form)
    assert s == 25.0, f"기대 25.0, 실제 {s}"
    assert "새 제형 (서방형/나노/리포솜)" in names
    ok("새 제형 패턴 → 25점")
except AssertionError as exc:
    fail("새 제형 패턴", str(exc))

try:
    # 복합제: 키워드만 (IPC 무관)
    p_combo = FP(
        ipc=[],
        abstract="A combination therapy using co-administration of fixed-dose agents.",
    )
    s, names = evergreening_score(FP(), p_combo)
    assert s == 18.0, f"기대 18.0, 실제 {s}"
    assert "복합제 (combination therapy)" in names
    ok("복합제 패턴 → 18점")
except AssertionError as exc:
    fail("복합제 패턴", str(exc))

try:
    # 새 적응증: A61P IPC + 키워드
    p_ind = FP(
        ipc=["A61P35/00"],
        abstract="Use in treatment of cancer. A method of treating neoplasms.",
    )
    s, names = evergreening_score(FP(), p_ind)
    assert s >= 15.0, f"기대 >=15.0, 실제 {s}"
    ok(f"새 적응증 패턴 (A61P) → {s}점")
except AssertionError as exc:
    fail("새 적응증 패턴", str(exc))

try:
    # 신호 없음: G06F(정보처리) IPC + LCE/evergreen 키워드 없는 텍스트
    # 주의: C12N 은 "바이오베터" 패턴의 IPC hint 에 포함되어 있으므로 사용 불가
    p_none = FP(ipc=["G06F"], abstract="A database indexing system using binary trees.")
    s, names = evergreening_score(FP(), p_none)
    assert s == 0.0, f"기대 0.0, 실제 {s}; patterns={names}"
    assert names == [], f"기대 [], 실제 {names}"
    ok("신호 없음 (G06F IPC + 비-LCE 텍스트) → 0점, 빈 패턴 리스트")
except AssertionError as exc:
    fail("신호 없음", str(exc))

try:
    # 상한 = MAX_EVERGREEN_SCORE = 25.0
    p_all = FP(
        ipc=["A61K9/10"],
        abstract=(
            "A biobetter improved half-life pegylation glycoengineering "
            "sustained release nanoparticle liposome patch film "
            "inhalation transdermal subcutaneous combination co-administration "
            "fixed-dose synergistic method of treating use in pediatric geriatric."
        ),
    )
    s, _ = evergreening_score(FP(), p_all)
    assert s <= 25.0, f"상한 초과: {s}"
    ok(f"MAX_EVERGREEN_SCORE(25) 상한 준수 → {s}")
except AssertionError as exc:
    fail("MAX_EVERGREEN_SCORE 상한", str(exc))


# ─────────────────────────────────────────────────────────────────────────────
# TEST 4: citation_bonus_score (mock DB)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 4: citation_bonus_score (mock DB) ━━━")

try:
    from unittest.mock import MagicMock

    def _mock_db_no_record():
        """ImprovementPatent 레코드 없는 mock DB."""
        m = MagicMock()
        m.query.return_value.filter.return_value.first.return_value = None
        return m

    p_c = FP("CLIFF")

    # Fallback: citation_count 기반 (최대 8점)
    tests_cit = [(0, 0.0), (10, 4.0), (20, 8.0), (40, 8.0)]
    for cnt, expected in tests_cit:
        got = citation_bonus_score(p_c, FP(citation_count=cnt), _mock_db_no_record())
        assert abs(got - expected) < 0.01, f"count={cnt}: 기대 {expected}, 실제 {got}"
    ok("Fallback citation_count → 0~8점 (상한 8)")

    # Tier 1: ImprovementPatent 레코드 존재 → citation_score × 15
    for cs, expected in [(1.0, 15.0), (0.8, 12.0), (0.0, 0.0)]:
        mock_rec = MagicMock()
        mock_rec.citation_score = cs
        m = MagicMock()
        m.query.return_value.filter.return_value.first.return_value = mock_rec
        got = citation_bonus_score(p_c, FP(citation_count=50), m)
        assert abs(got - expected) < 0.01, f"cs={cs}: 기대 {expected}, 실제 {got}"
    ok("Tier 1 ImprovementPatent: cs×15 계산 (1.0→15, 0.8→12, 0→0)")

except AssertionError as exc:
    fail("citation_bonus_score", str(exc))
except Exception as exc:
    fail("citation_bonus_score", traceback.format_exc())


# ─────────────────────────────────────────────────────────────────────────────
# TEST 5: _detect_opportunity_type
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 5: _detect_opportunity_type ━━━")

try:
    # LCE IPC
    p_lce_ipc = FP(ipc=["A61K9/10"], abstract="simple patch")
    assert _detect_opportunity_type(p_lce_ipc) == "lifecycle_ext"
    ok("LCE IPC 신호 → lifecycle_ext")

    # LCE 키워드 2개
    p_lce_kw = FP(ipc=[], abstract="A combination co-administration therapy.")
    assert _detect_opportunity_type(p_lce_kw) == "lifecycle_ext"
    ok("LCE 키워드 2개 → lifecycle_ext")

    # LCE 키워드 1개만 (미달)
    p_one_kw = FP(ipc=[], abstract="A combination therapy only.")
    assert _detect_opportunity_type(p_one_kw) == "substitute"
    ok("LCE 키워드 1개 → substitute (미달)")

    # 비-LCE IPC + 비-LCE 텍스트
    p_sub = FP(ipc=["C07K"], abstract="A recombinant protein.")
    assert _detect_opportunity_type(p_sub) == "substitute"
    ok("비-LCE → substitute")

    # A61M 투여기기 IPC
    p_device = FP(ipc=["A61M15/00"], abstract="inhaler device")
    assert _detect_opportunity_type(p_device) == "lifecycle_ext"
    ok("A61M IPC (투여기기) → lifecycle_ext")

except AssertionError as exc:
    fail("_detect_opportunity_type", str(exc))


# ─────────────────────────────────────────────────────────────────────────────
# TEST 6: DB 연동 — expand_by_ipc + expand_by_lifecycle_extension
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 6: DB 연동 (expand_by_ipc / expand_by_lifecycle_extension) ━━━")
_TEST_IDS_T6: list[str] = []
_TEST_DRUG_T6 = "_TSDRG_T6"

try:
    import src.db.models  # noqa: F401
    from src.db.connection import SessionLocal
    from src.db.models import Drug, Patent

    db6 = SessionLocal()
    today = date.today()

    drug6 = Drug(
        drug_id=_TEST_DRUG_T6,
        brand_name="TestDrugT6",
        api_name="ibuprofen_test",
    )

    # cliff 특허: 만료 1년 후
    cliff6 = Patent(
        patent_id="_TSP_CLIFF_T6",
        drug_id=_TEST_DRUG_T6,
        ipc_codes=["A61K31/655", "A61P29/00"],
        expiry_date_effective=today + timedelta(days=365),
        abstract="ibuprofen_test compound",
        claims_text="ibuprofen_test treatment",
    )
    _TEST_IDS_T6.append("_TSP_CLIFF_T6")

    # IPC 일치 + 만료 충분 (cliff+3yr 이후) → Filter A 통과
    cand_ipc_ok = Patent(
        patent_id="_TSP_IPCO_T6",
        ipc_codes=["A61K31/00"],
        expiry_date_effective=today + timedelta(days=365 * 6),
        abstract="related compound",
    )
    _TEST_IDS_T6.append("_TSP_IPCO_T6")

    # IPC 불일치 (C07K) → Filter A 탈락
    cand_ipc_miss = Patent(
        patent_id="_TSP_IPCM_T6",
        ipc_codes=["C07K"],
        expiry_date_effective=today + timedelta(days=365 * 6),
        abstract="unrelated protein",
    )
    _TEST_IDS_T6.append("_TSP_IPCM_T6")

    # IPC 일치 but 만료 너무 짧음 (cliff+2yr → cutoff=cliff+4yr 미달)
    cand_ipc_soon = Patent(
        patent_id="_TSP_IPCS_T6",
        ipc_codes=["A61K31/00"],
        expiry_date_effective=today + timedelta(days=365 * 2),
        abstract="soon expiring",
    )
    _TEST_IDS_T6.append("_TSP_IPCS_T6")

    # LCE 후보: api_name 포함 + A61K9 IPC
    cand_lce = Patent(
        patent_id="_TSP_LCE_T6",
        ipc_codes=["A61K9/06"],
        expiry_date_effective=today + timedelta(days=365 * 4),
        abstract="ibuprofen_test sustained release nanoparticle formulation patch",
        claims_text="ibuprofen_test transdermal",
    )
    _TEST_IDS_T6.append("_TSP_LCE_T6")

    try:
        db6.add_all([drug6, cliff6, cand_ipc_ok, cand_ipc_miss, cand_ipc_soon, cand_lce])
        db6.commit()
        db6.refresh(cliff6)

        # --- expand_by_ipc ---
        result_a = expand_by_ipc(cliff6, db6, min_expiry_delta_years=3)
        ids_a = {p.patent_id for p in result_a}
        assert "_TSP_IPCO_T6" in ids_a,   f"Filter A: IPC 일치 누락 {ids_a}"
        assert "_TSP_IPCM_T6" not in ids_a, "Filter A: IPC 불일치 포함 오류"
        assert "_TSP_IPCS_T6" not in ids_a, "Filter A: 만료 짧은 건 포함 오류"
        ok(f"expand_by_ipc: IPC+만료 필터 ({len(result_a)}건)")

        # --- expand_by_lifecycle_extension ---
        result_d = expand_by_lifecycle_extension(cliff6, db6)
        ids_d = {p.patent_id for p in result_d}
        assert "_TSP_LCE_T6" in ids_d, f"Filter D: LCE 누락 {ids_d}"
        ok(f"expand_by_lifecycle_extension: api_name+IPC ({len(result_d)}건)")

        # 중복 없음 (결과 내 patent_id 유일)
        all_a = [p.patent_id for p in result_a]
        assert len(all_a) == len(set(all_a)), "expand_by_ipc 중복 발생"
        ok("expand_by_ipc 결과 중복 없음")

    finally:
        for pid in _TEST_IDS_T6:
            db6.query(Patent).filter_by(patent_id=pid).delete()
        db6.query(Drug).filter_by(drug_id=_TEST_DRUG_T6).delete()
        db6.commit()
        db6.close()

except AssertionError as exc:
    fail("DB expand", str(exc))
except Exception as exc:
    fail("DB expand", traceback.format_exc())


# ─────────────────────────────────────────────────────────────────────────────
# TEST 7: technical_score + stage2_filter  (NLP = 0 via empty cliff text)
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 7: technical_score + stage2_filter ━━━")
_TEST_IDS_T7: list[str] = []
_TEST_DRUG_T7 = "_TSDRG_T7"

try:
    from src.db.connection import SessionLocal
    from src.db.models import Drug, Patent

    db7 = SessionLocal()
    today = date.today()

    drug7 = Drug(drug_id=_TEST_DRUG_T7, brand_name="TestDrugT7", api_name="")

    # cliff: abstract/claims 비움 → build_embed_text=None → nlp_score=0.0 (no API call)
    cliff7 = Patent(
        patent_id="_TSP_CLIFF_T7",
        drug_id=_TEST_DRUG_T7,
        ipc_codes=["A61K31/655", "A61P29/00"],
        expiry_date_effective=today + timedelta(days=365),
        abstract="",
        claims_text="",
    )
    _TEST_IDS_T7.append("_TSP_CLIFF_T7")

    # 고점수 후보: IPC 30 + evergreen 25 + citation 8 = 63 (nlp=0)
    p_high7 = Patent(
        patent_id="_TSP_HIGH_T7",
        ipc_codes=["A61K31/655", "A61K9/10"],
        expiry_date_effective=today + timedelta(days=365 * 6),
        abstract="sustained release nanoparticle patch film formulation.",
        claims_text="Method of treating using sustained release nanoparticle patch.",
        citation_count=30,
    )
    _TEST_IDS_T7.append("_TSP_HIGH_T7")

    # 저점수 후보: IPC 0 + evergreen 0 + citation 0 = 0
    # 주의: C12N 은 "바이오베터" evergreening IPC hint 에 포함되므로 G06F 사용
    p_low7 = Patent(
        patent_id="_TSP_LOW_T7",
        ipc_codes=["G06F"],
        expiry_date_effective=today + timedelta(days=365 * 6),
        abstract="A database indexing algorithm.",
        claims_text="A binary tree data structure.",
        citation_count=0,
    )
    _TEST_IDS_T7.append("_TSP_LOW_T7")

    # 중간 점수 후보: IPC 20 + evergreen 18 + citation 0 = 38 (아슬아슬 45 미달)
    p_mid7 = Patent(
        patent_id="_TSP_MID_T7",
        ipc_codes=["A61K31/00"],  # group level → 20점
        expiry_date_effective=today + timedelta(days=365 * 6),
        abstract="A combination co-administration fixed-dose therapy compound.",
        claims_text="",
        citation_count=0,
    )
    _TEST_IDS_T7.append("_TSP_MID_T7")

    try:
        db7.add_all([drug7, cliff7, p_high7, p_low7, p_mid7])
        db7.commit()
        db7.refresh(cliff7)

        # --- technical_score: 고점수 후보 ---
        ts_high = technical_score(cliff7, p_high7, db7)
        assert ts_high["ipc_score"]       == 30.0, f"ipc: {ts_high['ipc_score']}"
        assert ts_high["evergreen_score"] == 25.0, f"ev:  {ts_high['evergreen_score']}"
        assert ts_high["citation_score"]  == 8.0,  f"cit: {ts_high['citation_score']}"
        assert ts_high["nlp_score"]       == 0.0,  f"nlp: {ts_high['nlp_score']}"
        assert ts_high["total"]           == 63.0, f"tot: {ts_high['total']}"
        assert ts_high["opportunity_type"] == "lifecycle_ext"
        ok(f"technical_score (high): ipc=30, ev=25, cit=8, nlp=0, total=63")

        # --- technical_score: 저점수 후보 ---
        ts_low = technical_score(cliff7, p_low7, db7)
        assert ts_low["ipc_score"]       == 0.0,  f"ipc: {ts_low['ipc_score']}"
        assert ts_low["evergreen_score"] == 0.0,  f"ev:  {ts_low['evergreen_score']}"
        assert ts_low["total"]           == 0.0,  f"tot: {ts_low['total']}"
        ok(f"technical_score (low):  ipc=0, ev=0, total=0")

        # --- technical_score: 중간 후보 ---
        ts_mid = technical_score(cliff7, p_mid7, db7)
        assert ts_mid["ipc_score"]       == 20.0, f"ipc: {ts_mid['ipc_score']}"
        assert ts_mid["evergreen_score"] == 18.0, f"ev:  {ts_mid['evergreen_score']}"
        assert ts_mid["total"]           == 38.0, f"tot: {ts_mid['total']}"
        ok(f"technical_score (mid):  ipc=20, ev=18, total=38")

        # --- stage2_filter: min_score=45 → high 통과, mid/low 탈락 ---
        filtered = stage2_filter([p_high7, p_mid7, p_low7], cliff7, db7, min_score=45.0)
        f_ids = [r["patent_id"] for r in filtered]
        assert "_TSP_HIGH_T7" in f_ids, f"high 미통과: {f_ids}"
        assert "_TSP_MID_T7"  not in f_ids, f"mid 통과 (38 < 45): {f_ids}"
        assert "_TSP_LOW_T7"  not in f_ids, f"low 통과: {f_ids}"
        # 내림차순 정렬 확인 (1개이므로 정렬 검사 생략 가능)
        ok(f"stage2_filter(45점): {len(filtered)}건 통과 (high만)")

        # --- stage2_filter: min_score=0 → 전부 통과 + 내림차순 정렬 ---
        filtered_all = stage2_filter([p_high7, p_mid7, p_low7], cliff7, db7, min_score=0)
        assert len(filtered_all) == 3
        totals = [r["total"] for r in filtered_all]
        assert totals == sorted(totals, reverse=True), f"정렬 오류: {totals}"
        ok(f"stage2_filter(0점): 3건 전부 통과, 내림차순 정렬 확인")

    finally:
        for pid in _TEST_IDS_T7:
            db7.query(Patent).filter_by(patent_id=pid).delete()
        db7.query(Drug).filter_by(drug_id=_TEST_DRUG_T7).delete()
        db7.commit()
        db7.close()

except AssertionError as exc:
    fail("technical_score/stage2_filter", str(exc))
except Exception as exc:
    fail("technical_score/stage2_filter", traceback.format_exc())


# ─────────────────────────────────────────────────────────────────────────────
# TEST 8: run_stage1 + run_stage2
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 8: run_stage1 + run_stage2 ━━━")
_TEST_IDS_T8: list[str] = []
_TEST_DRUG_T8 = "_TSDRG_T8"

try:
    from src.db.connection import SessionLocal
    from src.db.models import Drug, Patent

    db8 = SessionLocal()
    today = date.today()

    drug8 = Drug(drug_id=_TEST_DRUG_T8, brand_name="TestDrugT8", api_name="naproxen_test")

    cliff8 = Patent(
        patent_id="_TSP_CLIFF_T8",
        drug_id=_TEST_DRUG_T8,
        ipc_codes=["A61K31/655"],
        expiry_date_effective=today + timedelta(days=365),
        abstract="",
        claims_text="",
    )
    _TEST_IDS_T8.append("_TSP_CLIFF_T8")

    # Filter A 후보: IPC A61K31 일치 + 만료 충분
    sub8 = Patent(
        patent_id="_TSP_SUB_T8",
        ipc_codes=["A61K31/192"],
        expiry_date_effective=today + timedelta(days=365 * 6),
        abstract="anti-inflammatory naproxen_test analog",
        claims_text="compound B",
    )
    _TEST_IDS_T8.append("_TSP_SUB_T8")

    # Filter D 후보: naproxen_test + A61K9 LCE IPC + 만료 > cliff
    lce8 = Patent(
        patent_id="_TSP_LCE_T8",
        ipc_codes=["A61K9/06"],
        expiry_date_effective=today + timedelta(days=365 * 3),
        abstract="naproxen_test sustained release nanoparticle patch formulation.",
        claims_text="naproxen_test transdermal",
    )
    _TEST_IDS_T8.append("_TSP_LCE_T8")

    try:
        db8.add_all([drug8, cliff8, sub8, lce8])
        db8.commit()
        db8.refresh(cliff8)

        # --- run_stage1 ---
        subs, lcexts = run_stage1(cliff8, db8)
        sub_ids  = {p.patent_id for p in subs}
        lce_ids  = {p.patent_id for p in lcexts}

        # overlap 없음
        assert not (sub_ids & lce_ids), f"Stage1 overlap: {sub_ids & lce_ids}"
        ok(f"run_stage1: substitute={len(subs)}, lifecycle={len(lcexts)}, overlap 없음")

        # _TSP_LCE_T8 는 Filter D 로만 분류 (Filter A 결과에서 제거됨)
        # (IPC 불일치 가능 — A61K9 vs A61K31 prefix: "A61" 3자리 일치 → Filter A 에도 들어올 수 있음)
        assert "_TSP_LCE_T8" not in sub_ids, (
            f"LCE 건이 substitute 에 남아있음: {sub_ids}"
        )
        ok("run_stage1: Filter D 건이 substitute 에서 제거됨")

        # --- run_stage2 (min_score=0 → 전부 반환) ---
        results2 = run_stage2(cliff8, subs, lcexts, db8, min_score=0)
        assert isinstance(results2, list)
        # 각 항목에 필수 키 존재 확인
        for r in results2:
            for key in ("patent_id", "total", "ipc_score", "opportunity_type"):
                assert key in r, f"키 누락: {key}"
        ok(f"run_stage2(min=0): {len(results2)}건 반환, 필수 키 존재")

        # total 내림차순 정렬 확인
        if len(results2) > 1:
            tots = [r["total"] for r in results2]
            assert tots == sorted(tots, reverse=True), f"정렬 오류: {tots}"
            ok("run_stage2 결과 total 내림차순 정렬")

        # --- run_stage1 include_filter_d=False (Filter D 비활성) ---
        subs_only, lce_only = run_stage1(cliff8, db8, include_filter_d=False)
        assert lce_only == [], f"Filter D 비활성 시 lce 비어야 함: {lce_only}"
        ok("run_stage1(include_filter_d=False): lifecycle 빈 리스트")

    finally:
        for pid in _TEST_IDS_T8:
            db8.query(Patent).filter_by(patent_id=pid).delete()
        db8.query(Drug).filter_by(drug_id=_TEST_DRUG_T8).delete()
        db8.commit()
        db8.close()

except AssertionError as exc:
    fail("run_stage1/run_stage2", str(exc))
except Exception as exc:
    fail("run_stage1/run_stage2", traceback.format_exc())


# ─────────────────────────────────────────────────────────────────────────────
# TEST 9: 상수 완전성 검증
# ─────────────────────────────────────────────────────────────────────────────
print("\n━━━ TEST 9: 상수 완전성 ━━━")

try:
    # LCE_IPC_PREFIXES 는 모두 정규화된 상태여야 함 (공백·슬래시 없음)
    for pfx in LCE_IPC_PREFIXES:
        assert " " not in pfx, f"LCE_IPC_PREFIXES 공백 포함: {pfx!r}"
        assert not pfx.endswith("/"), f"LCE_IPC_PREFIXES 후행슬래시: {pfx!r}"
    ok(f"LCE_IPC_PREFIXES 정규화 완료 ({len(LCE_IPC_PREFIXES)}개)")

    # EVERGREENING_PATTERNS: IPC 힌트도 정규화 상태
    for name, ipc_hints, _, _ in EVERGREENING_PATTERNS:
        for h in ipc_hints:
            assert " " not in h, f"{name} IPC hint 공백: {h!r}"
            assert not h.endswith("/"), f"{name} IPC hint 후행슬래시: {h!r}"
    ok(f"EVERGREENING_PATTERNS IPC hints 정규화 완료 ({len(EVERGREENING_PATTERNS)}패턴)")

    # DEFAULT_MIN_TECHNICAL_SCORE = 45
    assert DEFAULT_MIN_TECHNICAL_SCORE == 45.0
    ok(f"DEFAULT_MIN_TECHNICAL_SCORE = {DEFAULT_MIN_TECHNICAL_SCORE}")

except AssertionError as exc:
    fail("상수 완전성", str(exc))


# ─────────────────────────────────────────────────────────────────────────────
# 결과 요약
# ─────────────────────────────────────────────────────────────────────────────
print(f"\n{'='*55}")
print(f"  결과: {PASS}개 PASS  /  {FAIL}개 FAIL")
if FAIL == 0:
    print("  ✅ 모든 테스트 통과!")
else:
    print("  ❌ 일부 테스트 실패 — 위 로그 확인")
print("=" * 55)
sys.exit(FAIL)
