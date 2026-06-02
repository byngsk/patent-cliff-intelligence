"""Stage 1 (후보군 확장) + Stage 2 (기술 유사도) 통합 모듈.

Stage 1 — Universe Building
    Filter A: IPC 코드 기반 확장          → expand_by_ipc()
    Filter D: 활성성분 개량형 탐지         → expand_by_lifecycle_extension()
    (Filter B/C 는 ChEMBL·EPO 의존 → chembl.py / espacenet.py 위임)

Stage 2 — Technical Relevance Score (0~100점)
    2-1. IPC 오버랩 점수        (0~30점)   → ipc_overlap_score()
    2-2. NLP 의미론적 유사도    (0~30점)   → nlp_score()
    2-3. Evergreening 패턴      (0~25점)   → evergreening_score()
    2-4. 인용 관계 보너스       (0~15점)   → citation_bonus_score()
    종합:                                  → technical_score()

Stage 2 필터 기준:  technical_score >= 45점  →  ~200건으로 압축
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from loguru import logger
from sqlalchemy.orm import Session

from ..db.models import ImprovementPatent, Patent
from .patent_embedder import (
    OpenAI,
    semantic_similarity_score as _nlp_raw,
)

# ─── 상수 ─────────────────────────────────────────────────────────────────────

# ──  Stage 1 Filter D (Lifecycle Extension) ─────────────────────────────────
LCE_IPC_PREFIXES: list[str] = [
    "A61K9",   # 제형 (서방형, 나노, 리포솜, 패치 등)   — "A61K 9/" 정규화 후
    "A61M",    # 투여 기기 (흡입기, 자동주사기, 패치 등)
    "A61P",    # 치료 적응증 (새 적응증 확대)
]

LCE_KEYWORDS: list[str] = [
    # 새 제형
    "sustained release", "extended release", "nanoparticle",
    "liposome", "microsphere", "film", "patch", "gel",
    # 새 투여경로
    "inhalation", "transdermal", "subcutaneous", "sublingual",
    "intranasal", "ophthalmic", "intravitreal",
    # 복합제
    "combination", "co-administration", "fixed-dose", "co-formulation",
    # 새 적응증
    "new indication", "use in treatment", "method of treating",
    "pediatric", "geriatric",
]

# ── Evergreening 패턴  (패턴명, IPC_접두사_정규화, 키워드, 최대점수) ─────────
EVERGREENING_PATTERNS: list[tuple[str, list[str], list[str], float]] = [
    (
        "새 제형 (서방형/나노/리포솜)",
        ["A61K9"],
        ["sustained release", "nanoparticle", "liposome", "patch", "film"],
        25.0,
    ),
    (
        "바이오베터 (biobetter)",
        ["C07K", "C12N"],
        ["improved half-life", "pegylation", "glycoengineering", "biobetter"],
        22.0,
    ),
    (
        "새 투여 경로 (경구→흡입, 주사→경피)",
        ["A61K9", "A61M"],
        ["inhalation", "transdermal", "subcutaneous", "sublingual"],
        20.0,
    ),
    (
        "복합제 (combination therapy)",
        [],
        ["combination", "co-administration", "fixed-dose", "synergistic"],
        18.0,
    ),
    (
        "새 적응증 (적응증 확대)",
        ["A61P"],
        ["treatment of", "use in", "method of treating", "new indication"],
        15.0,
    ),
    (
        "새 염/다형체 (salt/polymorph)",
        [],
        ["salt", "polymorph", "crystalline form", "hydrate", "solvate"],
        12.0,
    ),
    (
        "소아/노인 제형",
        [],
        ["pediatric", "geriatric", "juvenile", "elderly", "age-appropriate"],
        10.0,
    ),
]

# ── Stage 2 점수 상한 ──────────────────────────────────────────────────────────
MAX_IPC_SCORE        = 30.0
MAX_NLP_SCORE        = 30.0
MAX_EVERGREEN_SCORE  = 25.0
MAX_CITATION_SCORE   = 15.0

# Stage 2 통과 기준
DEFAULT_MIN_TECHNICAL_SCORE = 45.0


# ─── 유틸리티 ─────────────────────────────────────────────────────────────────
def _normalize_ipc(ipc: str) -> str:
    """IPC 코드에서 공백·후행 슬래시 제거 및 대문자 정규화.

    IPC 구조: Section(1) + Class(3) + Subclass(4) + Group(6) + "/" + Subgroup
    후행 "/" 는 Subgroup 없이 Main Group 까지만 명시한 경우로, 의미 있는 문자가
    아니므로 제거해야 공통 접두사 길이 계산이 올바르게 된다.

    Examples:
        "A61K 9/"   → "A61K9"      (후행 / 제거: Group 수준 = 5자리)
        "A61K31/"   → "A61K31"     (후행 / 제거: Group 수준 = 6자리)
        "A61K31/655" → "A61K31/655" (Subgroup 명시 → 변화 없음)
        "a61p 29/00" → "A61P29/00"  (공백 제거 + 대문자)
    """
    return ipc.replace(" ", "").upper().rstrip("/")


def _deduplicate(patents: list[Patent]) -> list[Patent]:
    """patent_id 기준 중복 제거."""
    seen: set[str] = set()
    result: list[Patent] = []
    for p in patents:
        if p.patent_id not in seen:
            seen.add(p.patent_id)
            result.append(p)
    return result


# ─── Stage 1: Filter A — IPC 기반 확장 ───────────────────────────────────────
def expand_by_ipc(
    cliff_patent: Patent,
    db: Session,
    *,
    min_expiry_delta_years: int = 3,
) -> list[Patent]:
    """Filter A: cliff 특허와 IPC 접두사(3자리+)가 겹치는 후보 특허를 수집.

    조건
    ----
    - 후보 만료일 > cliff 만료일 + ``min_expiry_delta_years`` 년
    - patent_id ≠ cliff_patent.patent_id
    - IPC 코드 3자리 이상 일치

    Returns
    -------
    중복 제거된 Patent 리스트
    """
    cliff_expiry = cliff_patent.expiry_date_effective
    if cliff_expiry is None:
        logger.warning(f"cliff 특허 만료일 없음: {cliff_patent.patent_id}")
        return []

    cutoff = cliff_expiry + timedelta(days=365 * min_expiry_delta_years)

    # DB에서 만료일 조건 + 한국 특허만 조회 (IPC 접두사 필터는 Python에서)
    # 목적: 라이선싱/투자 후보는 국내 기업 특허여야 의미가 있음
    candidates = (
        db.query(Patent)
        .filter(
            Patent.expiry_date_effective > cutoff,
            Patent.patent_id != cliff_patent.patent_id,
            Patent.ipc_codes.isnot(None),  # type: ignore[attr-defined]
            Patent.country == "KR",         # 한국 특허만
        )
        .all()
    )

    cliff_ipcs = [
        _normalize_ipc(ipc)
        for ipc in (cliff_patent.ipc_codes or [])
    ]
    if not cliff_ipcs:
        return []

    matched: list[Patent] = []
    for pat in candidates:
        cand_ipcs = [_normalize_ipc(ipc) for ipc in (pat.ipc_codes or [])]
        # 3자리 접두사(Section+Class 수준)가 하나라도 겹치면 후보
        if any(a[:3] == b[:3] for a in cliff_ipcs for b in cand_ipcs):
            matched.append(pat)

    result = _deduplicate(matched)
    logger.info(
        f"Filter A (IPC): {cliff_patent.patent_id} → "
        f"{len(result)}건 후보 (cutoff={cutoff})"
    )
    return result


# ─── Stage 1: Filter D — 활성성분 기반 Lifecycle Extension ───────────────────
def expand_by_lifecycle_extension(
    cliff_patent: Patent,
    db: Session,
) -> list[Patent]:
    """Filter D: 동일 활성성분명 + Lifecycle Extension IPC/키워드 보유 특허 수집.

    탐지 대상 A(Lifecycle Extension) 전용.

    조건
    ----
    1. cliff_patent 연결 Drug 의 api_name 이 후보 특허 abstract/claims_text 에 포함
    2. LCE_IPC_PREFIXES 중 하나+ 포함  OR  LCE_KEYWORDS 2개+ 포함
    3. 후보 만료일 > cliff 만료일  (개량 효과가 남아있어야 함)

    Returns
    -------
    중복 제거된 Patent 리스트 (opportunity_type="lifecycle_ext" 대상)
    """
    # Drug API 명 조회
    drug = getattr(cliff_patent, "drug", None)
    if drug is None and cliff_patent.drug_id:
        from ..db.models import Drug
        drug = db.query(Drug).filter_by(drug_id=cliff_patent.drug_id).first()

    drug_name: str = ""
    if drug and drug.api_name:
        drug_name = drug.api_name.lower().strip()

    cliff_expiry = cliff_patent.expiry_date_effective

    # 기본 조건: 만료일 > cliff 만료일, 한국 특허만
    q = db.query(Patent).filter(
        Patent.patent_id != cliff_patent.patent_id,
        Patent.country == "KR",  # 한국 특허만 (라이선싱 후보는 국내 기업)
    )
    if cliff_expiry:
        q = q.filter(Patent.expiry_date_effective > cliff_expiry)

    all_candidates = q.all()

    results: list[Patent] = []
    for pat in all_candidates:
        text = (
            f"{pat.abstract or ''} {pat.claims_text or ''}"
        ).lower()

        # 활성성분명 포함 여부 확인 (drug_name 없으면 pass)
        if drug_name and drug_name not in text:
            continue

        # LCE IPC 신호
        cand_ipcs_norm = [_normalize_ipc(ipc) for ipc in (pat.ipc_codes or [])]
        ipc_hit = any(
            any(ipc.startswith(prefix) for ipc in cand_ipcs_norm)
            for prefix in LCE_IPC_PREFIXES
        )

        # LCE 키워드 신호
        kw_hits = sum(1 for kw in LCE_KEYWORDS if kw in text)

        if ipc_hit or kw_hits >= 2:
            results.append(pat)

    result = _deduplicate(results)
    logger.info(
        f"Filter D (LCE): {cliff_patent.patent_id} "
        f"(drug={drug_name or 'N/A'}) → {len(result)}건 후보"
    )
    return result


# ─── Stage 2-1: IPC 오버랩 점수 (0~30점) ─────────────────────────────────────

def _ipc_score_pair(a: str, b: str) -> float:
    """두 정규화된 IPC 코드 쌍의 매칭 점수 (0/3/10/20/30점).

    IPC 계층 구조 기반 매칭:
        완전 일치 (Subgroup)        → 30점  A61K31/655 == A61K31/655
        Main Group 일치 (5자리+)   → 20점  A61K31/655 vs A61K31/00  (A61K31 공통)
        Subclass 일치 (4자리)       → 10점  A61K31/655 vs A61K9      (A61K 공통)
        Section 일치 (1자리)        →  3점  A61K31/655 vs A          (A 공통)
        불일치                      →  0점

    Notes:
        - 입력 a, b 는 _normalize_ipc() 적용 후의 값이어야 함 (공백/후행슬래시 제거)
        - Main Group 비교 시 코드를 '/' 앞부분으로 분리:
          "A61K31/655" → main="A61K31"
          "A61K31/00"  → main="A61K31"  ← 같은 Main Group이므로 20점
          "A61K9"      → main="A61K9"   ← 다른 Main Group
    """
    # 1) 완전 일치 (Subgroup 수준)
    if a == b:
        return 30.0

    # 2) Main Group 일치: '/' 앞부분이 같고 최소 5자리 이상 (A61K9 이상)
    a_main = a.split("/")[0]
    b_main = b.split("/")[0]
    if a_main == b_main and len(a_main) >= 5:
        return 20.0

    # 3) Subclass 일치: 앞 4자리 동일 (예: A61K)
    if len(a) >= 4 and len(b) >= 4 and a[:4] == b[:4]:
        return 10.0

    # 4) Section 일치: 첫 1자리 동일 (A, B, C, …)
    if a and b and a[0] == b[0]:
        return 3.0

    return 0.0


def ipc_overlap_score(
    cliff_patent: Patent,
    candidate_patent: Patent,
) -> float:
    """IPC 코드 최고 일치 수준에 따른 점수 (0~30점).

    매칭 수준 (IPC 계층 구조 기반)
    --------------------------------
    Subgroup 완전 일치 (A61K31/655 == A61K31/655) → 30점
    Main Group 일치   (A61K31/655 vs A61K31/00)  → 20점
    Subclass 일치     (A61K31/655 vs A61K9)       → 10점
    Section 일치      (A61K31/655 vs A)            →  3점
    불일치                                          →  0점

    모든 IPC 코드 쌍을 비교하여 최고 점수를 반환한다.
    """
    cliff_ipcs = [_normalize_ipc(ipc) for ipc in (cliff_patent.ipc_codes or [])]
    cand_ipcs  = [_normalize_ipc(ipc) for ipc in (candidate_patent.ipc_codes or [])]

    if not cliff_ipcs or not cand_ipcs:
        return 0.0

    best = 0.0
    for a in cliff_ipcs:
        for b in cand_ipcs:
            score = _ipc_score_pair(a, b)
            if score > best:
                best = score
                if best >= MAX_IPC_SCORE:  # 최대값 도달 → 조기 종료
                    return MAX_IPC_SCORE

    return best


# ─── Stage 2-2: NLP 의미론적 유사도 (0~30점) ─────────────────────────────────
def nlp_score(
    cliff_patent: Patent,
    candidate_patent: Patent,
    *,
    client: Optional[OpenAI] = None,
) -> float:
    """임베딩 코사인 유사도 × 30 (0~30점).

    DB에 embedding 이 저장되어 있으면 재사용, 없으면 실시간 API 호출.
    """
    return _nlp_raw(cliff_patent, candidate_patent, client=client)


# ─── Stage 2-3: Evergreening 패턴 매칭 (0~25점) ──────────────────────────────
def evergreening_score(
    cliff_patent: Patent,
    candidate_patent: Patent,
) -> tuple[float, list[str]]:
    """후보 특허에서 개량신약 전형 패턴을 탐지해 최고 점수 반환.

    Returns
    -------
    (score, matched_pattern_names)
        score: 0~25점 (탐지된 패턴 중 최고 점수, MAX_EVERGREEN_SCORE 상한)
        matched_pattern_names: 탐지된 모든 패턴명 리스트
    """
    text = (
        f"{candidate_patent.abstract or ''} "
        f"{candidate_patent.claims_text or ''}"
    ).lower()

    cand_ipcs_norm = [
        _normalize_ipc(ipc)
        for ipc in (candidate_patent.ipc_codes or [])
    ]

    max_score      = 0.0
    matched_names: list[str] = []

    for name, ipc_hints, keywords, score in EVERGREENING_PATTERNS:
        # IPC 신호
        ipc_match = (
            any(
                any(ipc.startswith(hint) for ipc in cand_ipcs_norm)
                for hint in ipc_hints
            )
            if ipc_hints else False
        )
        # 키워드 신호 (2개 이상)
        kw_count = sum(1 for kw in keywords if kw.lower() in text)
        kw_match = kw_count >= 2

        if ipc_match or kw_match:
            matched_names.append(name)
            if score > max_score:
                max_score = score

    return min(max_score, MAX_EVERGREEN_SCORE), matched_names


# ─── Stage 2-4: 인용 관계 보너스 (0~15점) ────────────────────────────────────
def citation_bonus_score(
    cliff_patent: Patent,
    candidate_patent: Patent,
    db: Session,
) -> float:
    """ImprovementPatent 테이블의 citation_score 로 보너스 산출.

    직접 인용 관계가 DB에 기록된 경우 최대 15점.
    기록 없으면 candidate 의 citation_count 로 간접 추정.

    산출 방식
    ----------
    1) ImprovementPatent(base=cliff, improvement=candidate) 레코드 존재
       → citation_score × 15  (citation_score 는 0~1 정규화)
    2) 없는 경우 → min(candidate.citation_count / 20, 1.0) × 8  (최대 8점)
    """
    record = (
        db.query(ImprovementPatent)
        .filter(
            ImprovementPatent.base_patent_id        == cliff_patent.patent_id,
            ImprovementPatent.improvement_patent_id == candidate_patent.patent_id,
        )
        .first()
    )

    if record is not None:
        # citation_score 는 0~1; MAX_CITATION_SCORE = 15
        return min(float(record.citation_score or 0) * MAX_CITATION_SCORE, MAX_CITATION_SCORE)

    # Fallback: citation_count proxy (최대 8점)
    citation_count = candidate_patent.citation_count or 0
    proxy = min(citation_count / 20.0, 1.0) * 8.0
    return round(proxy, 2)


# ─── Stage 2 종합 점수 ────────────────────────────────────────────────────────
def technical_score(
    cliff_patent: Patent,
    candidate_patent: Patent,
    db: Session,
    *,
    client: Optional[OpenAI] = None,
) -> dict:
    """Stage 2 기술 유사도 종합 점수를 계산한다.

    Returns
    -------
    {
        "ipc_score":         float,   # 0~30
        "nlp_score":         float,   # 0~30
        "evergreen_score":   float,   # 0~25
        "citation_score":    float,   # 0~15
        "total":             float,   # 0~100
        "matched_patterns":  list[str],
        "opportunity_type":  "lifecycle_ext" | "substitute",
    }
    """
    ipc    = ipc_overlap_score(cliff_patent, candidate_patent)
    nlp    = nlp_score(cliff_patent, candidate_patent, client=client)
    ev, patterns = evergreening_score(cliff_patent, candidate_patent)
    cit    = citation_bonus_score(cliff_patent, candidate_patent, db)

    total  = ipc + nlp + ev + cit
    # 이론적 최대는 100, 실수 합산 오차 방지
    total  = round(min(total, 100.0), 2)

    # 기회 유형 결정: LCE 패턴 탐지 여부 기반
    opp_type = _detect_opportunity_type(candidate_patent)

    return {
        "ipc_score":        round(ipc, 2),
        "nlp_score":        round(nlp, 2),
        "evergreen_score":  round(ev, 2),
        "citation_score":   round(cit, 2),
        "total":            total,
        "matched_patterns": patterns,
        "opportunity_type": opp_type,
    }


def _detect_opportunity_type(candidate_patent: Patent) -> str:
    """후보 특허의 LCE 신호를 분석해 기회 유형을 결정한다."""
    text = (
        f"{candidate_patent.abstract or ''} "
        f"{candidate_patent.claims_text or ''}"
    ).lower()

    cand_ipcs_norm = [
        _normalize_ipc(ipc)
        for ipc in (candidate_patent.ipc_codes or [])
    ]

    ipc_hit = any(
        any(ipc.startswith(prefix) for ipc in cand_ipcs_norm)
        for prefix in LCE_IPC_PREFIXES
    )
    kw_hits = sum(1 for kw in LCE_KEYWORDS if kw in text)

    return "lifecycle_ext" if (ipc_hit or kw_hits >= 2) else "substitute"


# ─── Stage 2 필터 (전체 후보군 → ~200건) ──────────────────────────────────────
def stage2_filter(
    candidates: list[Patent],
    cliff_patent: Patent,
    db: Session,
    *,
    min_score: float = DEFAULT_MIN_TECHNICAL_SCORE,
    client: Optional[OpenAI] = None,
) -> list[dict]:
    """Stage 2 기술 유사도 필터.

    후보 특허 리스트 각각에 대해 technical_score() 를 계산하고,
    ``min_score`` 이상인 것만 반환한다. 내림차순 정렬.

    Args:
        candidates:  Stage 1 에서 수집한 Patent 리스트
        cliff_patent: 분석 대상 cliff 특허
        db:           SQLAlchemy 세션
        min_score:    최소 기술 점수 (기본 45점)
        client:       OpenAI 클라이언트 (None 이면 자동 생성)

    Returns:
        [
          {
            "patent_id": str,
            "candidate": Patent,
            "ipc_score": float,
            "nlp_score": float,
            "evergreen_score": float,
            "citation_score": float,
            "total": float,
            "matched_patterns": list[str],
            "opportunity_type": str,
          },
          ...
        ]  — total 내림차순
    """
    logger.info(
        f"Stage 2 필터 시작: {len(candidates)}건 후보, "
        f"min_score={min_score}"
    )

    scored: list[dict] = []
    for pat in candidates:
        try:
            scores = technical_score(cliff_patent, pat, db, client=client)
        except Exception as exc:
            logger.warning(f"technical_score 계산 실패 ({pat.patent_id}): {exc}")
            continue

        if scores["total"] >= min_score:
            scored.append({"patent_id": pat.patent_id, "candidate": pat, **scores})

    scored.sort(key=lambda x: x["total"], reverse=True)
    logger.info(
        f"Stage 2 필터 완료: {len(scored)}건 통과 "
        f"(전체 {len(candidates)}건 중)"
    )
    return scored


# ─── Stage 1+2 파이프라인 진입점 ──────────────────────────────────────────────
def run_stage1(
    cliff_patent: Patent,
    db: Session,
    *,
    include_filter_d: bool = True,
) -> tuple[list[Patent], list[Patent]]:
    """Stage 1 Universe Building (Filter A + Filter D).

    Returns
    -------
    (substitute_candidates, lifecycle_ext_candidates)
        substitute_candidates:     Filter A 결과 (opportunity_type="substitute" 기본)
        lifecycle_ext_candidates:  Filter D 결과 (opportunity_type="lifecycle_ext")
    """
    substitute = expand_by_ipc(cliff_patent, db)
    lifecycle  = expand_by_lifecycle_extension(cliff_patent, db) if include_filter_d else []

    # Filter D 결과는 Filter A 에도 포함될 수 있으므로 substitute 에서 제거
    lce_ids = {p.patent_id for p in lifecycle}
    substitute = [p for p in substitute if p.patent_id not in lce_ids]

    logger.info(
        f"Stage 1 완료: substitute={len(substitute)}건, "
        f"lifecycle_ext={len(lifecycle)}건"
    )
    return substitute, lifecycle


def run_stage2(
    cliff_patent: Patent,
    substitute_candidates: list[Patent],
    lifecycle_ext_candidates: list[Patent],
    db: Session,
    *,
    min_score: float = DEFAULT_MIN_TECHNICAL_SCORE,
    client: Optional[OpenAI] = None,
) -> list[dict]:
    """Stage 2: 후보군 전체를 기술 점수로 필터링.

    substitute + lifecycle_ext 를 합산해 stage2_filter() 를 실행하고,
    opportunity_type 이 올바르게 부여된 결과를 반환한다.

    Returns
    -------
    technical_score dict 리스트 (total 내림차순)
    """
    all_candidates = substitute_candidates + lifecycle_ext_candidates
    if not all_candidates:
        logger.warning("Stage 2: 후보 없음")
        return []

    result = stage2_filter(
        all_candidates, cliff_patent, db,
        min_score=min_score, client=client,
    )
    return result
