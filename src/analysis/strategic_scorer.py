"""Stage 4 전략적 적합성 평가 (Strategic Fit Score, 최대 100점).

Stage 3 를 통과한 ~30건의 후보에 대해 딜 실행 가능성을 평가한다.
Stage 4 는 Hard 필터 없이 점수만 산출하며, 최종 Top-N 선정은
opportunity_ranker.py 에서 가중 평균 최종 점수(final_score)로 결정한다.

┌──────────────────────────────────────────────────────────────────────┐
│ Stage 4 Strategic Fit Score (최대 100점)                             │
│                                                                      │
│ 4-1. 접근 용이성   0 ~ 35점  (비상장 스타트업 우선, 상장사 낮음)    │
│ 4-2. 기술 보완성   0 ~ 30점  (originator 포트폴리오 공백)           │
│ 4-3. 특허 방어성   0 ~ 20점  (IPR 이력 없음 + 지리 커버리지)        │
│ 4-4. 경쟁 구도     0 ~ 15점  (독점 협상 가능 여부)                  │
│                                                                      │
│ 재무 데이터(시가총액 등)는 점수에 반영하지 않는다.                   │
│ yfinance 조회 결과는 상장 여부(is_listed) 표시용으로만 사용한다.    │
└──────────────────────────────────────────────────────────────────────┘
"""

from __future__ import annotations

from loguru import logger
from sqlalchemy.orm import Session

from ..db.models import Company, Patent

# ─── 경쟁 구도 상수 ──────────────────────────────────────────────────────────
COMPETITION_EXCLUSIVE = "exclusive"   # 독점 협상 가능 → 15점
COMPETITION_LIMITED   = "limited"     # 경쟁 입찰자 1~2사 예상 → 8점
COMPETITION_AUCTION   = "auction"     # 경매/공개 프로세스 진행 중 → 2점

_COMPETITION_SCORES: dict[str, float] = {
    COMPETITION_EXCLUSIVE: 15.0,
    COMPETITION_LIMITED:    8.0,
    COMPETITION_AUCTION:    2.0,
}

# ─── 점수 상한선 ─────────────────────────────────────────────────────────────
_MAX_DEAL_FEASIBILITY    = 35.0
_MAX_COMPLEMENTARITY     = 30.0
_MAX_DEFENSIBILITY       = 20.0
_MAX_COMPETITION         = 15.0


# ─── 4-1. 접근 용이성 (비상장 스타트업 우선) ─────────────────────────────────

def deal_feasibility_score(
    company: Company | None,
    is_listed: bool = False,
    is_vc_backed: bool = False,
    has_licensing_history: bool = False,
) -> float:
    """인수·라이센싱 접근 용이성 점수 산출 (0~35점).

    company_type 기반으로 기업을 구분한다.
    국내 비상장 스타트업이 라이센싱/인수 접근성이 가장 높다.

    기업 유형별 기본 점수:
        unlisted  (국내 비상장) → 30점  (인수·라이센싱 가장 유연)
        university (대학/연구기관) → 20점  (기술이전 채널 존재)
        listed    (국내 상장사)   →  8점  (시총 높고 거버넌스 복잡)
        foreign   (외국계 법인)   →  5점  (본사 의사결정·법적 장벽)
        정보 없음                 → 15점  (중간값)

    보너스:
        라이센싱 이력 있음 → +10점 (cap 35)
        VC/PE 지원 여부    →  +5점 (cap 35)

    Args:
        company:               기업 ORM 객체 (None 허용)
        is_listed:             yfinance 조회로 판별한 상장 여부
        is_vc_backed:          VC/PE 지원 여부 (exit 니즈)
        has_licensing_history: 과거 라이센싱 딜 이력

    Returns:
        0~35점 (float)
    """
    # company_type 기반 기본 점수
    if company is None:
        base = 15.0  # 정보 없음 → 중간값
    else:
        ctype = (company.company_type or "")
        if ctype == "비상장":
            base = 30.0   # 국내 비상장 → 최우선
        elif ctype == "대학기관":
            base = 20.0   # 대학/연구기관 → 기술이전 채널
        elif ctype == "상장사":
            base = 8.0    # 국내 상장사 → 인수 비용 높음
        elif ctype == "외국계":
            base = 5.0    # 외국계 법인 → 본사 승인·법적 장벽
        else:
            # fallback: is_listed 기준
            base = 8.0 if is_listed else 15.0

    # 보너스
    if has_licensing_history:
        base = min(base + 10.0, _MAX_DEAL_FEASIBILITY)
    if is_vc_backed:
        base = min(base + 5.0, _MAX_DEAL_FEASIBILITY)

    return base


# ─── 4-2. 기술 보완성 ────────────────────────────────────────────────────────

def _get_originator_ipc_subclasses(cliff_patent: Patent, db: Session) -> set[str]:
    """cliff 특허 양수인(originator)의 전체 IPC Subclass(4자리) 집합 조회.

    originator 의 기존 포트폴리오를 대표하는 IPC Subclass 집합을 반환.
    데이터 없거나 양수인 미지정 시 빈 집합 반환.
    """
    if not cliff_patent.assignee:
        return set()

    patents = (
        db.query(Patent)
        .filter(
            Patent.assignee == cliff_patent.assignee,
            Patent.ipc_codes.isnot(None),
        )
        .all()
    )

    return {
        code[:4]
        for p in patents
        for code in (p.ipc_codes or [])
        if len(code) >= 4
    }


def portfolio_complementarity(
    cliff_patent: Patent,
    candidate_patent: Patent,
    db: Session,
) -> float:
    """기술 보완성 점수: originator 포트폴리오 공백을 채우는 정도 (0~30점).

    originator(cliff_patent.assignee) 의 IPC Subclass 와
    candidate_patent 의 IPC Subclass 를 비교한다.

    중복 비율 = |originator_sub ∩ candidate_sub| / |candidate_sub|

        > 0.8  → 중복 (이미 보유)  →  0점
        > 0.4  → 부분 보완          → 15점
        ≤ 0.4  → 신규 공백 채움     → 30점

    originator 데이터 없거나 candidate IPC 없으면 기본값 15점 반환.

    Returns:
        0.0 / 15.0 / 30.0
    """
    candidate_ipcs = {
        code[:4]
        for code in (candidate_patent.ipc_codes or [])
        if len(code) >= 4
    }
    if not candidate_ipcs:
        return 15.0  # 데이터 없음 → 중립(부분 보완)

    originator_ipcs = _get_originator_ipc_subclasses(cliff_patent, db)
    if not originator_ipcs:
        return 30.0  # originator 데이터 없음 → 신규 공백 가정

    overlap = len(originator_ipcs & candidate_ipcs) / max(len(candidate_ipcs), 1)

    if overlap > 0.8:  return 0.0   # 완전 중복
    if overlap > 0.4:  return 15.0  # 부분 보완
    return 30.0                      # 신규 공백 채움


# ─── 4-3. 특허 방어성 ────────────────────────────────────────────────────────

_GEO_COVERAGE_SCORES: dict[frozenset, float] = {
    # US + EU + JP 모두 커버
    frozenset({"US", "EU", "JP"}):        10.0,
    frozenset({"US", "EU", "EP", "JP"}):  10.0,
    # US + EU
    frozenset({"US", "EU"}):               6.0,
    frozenset({"US", "EP"}):               6.0,
    frozenset({"US", "EU", "EP"}):         6.0,
    # US만
    frozenset({"US"}):                     3.0,
}

def _geo_score(geo_coverage: list[str] | None) -> float:
    """지리적 커버리지 → 점수 (0/3/6/10점).

    geo_coverage: 특허 패밀리가 등록된 국가 코드 목록
                  None 또는 빈 목록 → 단독 US 특허로 간주 → 3점
    """
    if not geo_coverage:
        return 3.0

    # "EP" / "EU" 표준화 포함하여 frozenset 생성
    covered = frozenset(g.upper() for g in geo_coverage)

    # JP 변형 처리
    if "JP" in covered or "JPN" in covered:
        covered = (covered - {"JPN"}) | {"JP"}

    # 정확 매칭 먼저
    for key, val in _GEO_COVERAGE_SCORES.items():
        if key <= covered:   # covered 가 key 를 포함(superset)하면 인정
            return val        # 더 높은 점수가 먼저 나오도록 정렬 불필요(고정 표)

    # 위 조건 중 가장 점수 높은 것 반환
    best = 3.0 if "US" in covered else 0.0
    for key, val in _GEO_COVERAGE_SCORES.items():
        if key <= covered:
            best = max(best, val)
    return best


def patent_defensibility_score(
    candidate_patent: Patent,
    geo_coverage: list[str] | None = None,
    has_ipr_history: bool = False,
) -> float:
    """특허 방어성 점수 (0~20점).

    | 항목                     | 조건                   | 점수  |
    |---|---|---|
    | IPR(무효심판) 이력 없음  | has_ipr_history=False  | +10점 |
    | 지리적 커버리지          | US + EU + JP 모두      | +10점 |
    |                          | US + EU만              |  +6점 |
    |                          | US만                   |  +3점 |
    |                          | 기타 / 없음            |   0점 |

    Args:
        candidate_patent: 평가 대상 특허
        geo_coverage:     특허 패밀리 등록 국가 목록
                          None → 해당 특허의 country 필드 기반 추정
        has_ipr_history:  IPR(무효심판) 제기 이력 여부 (True = 이력 있음 = 0점)

    Returns:
        0~20점 (float)
    """
    # IPR 이력 점수 (이력 없으면 +10)
    ipr_score = 0.0 if has_ipr_history else 10.0

    # geo_coverage 미제공 시 Patent.country 로 추정
    if geo_coverage is None and candidate_patent.country:
        geo_coverage = [candidate_patent.country]

    geo = _geo_score(geo_coverage)

    return ipr_score + geo


# ─── 4-4. 경쟁 구도 ─────────────────────────────────────────────────────────

def competition_score(competition_status: str = COMPETITION_LIMITED) -> float:
    """경쟁 구도 점수 (0~15점).

    | 상황                             | competition_status | 점수  |
    |---|---|---|
    | 독점 협상 가능                   | "exclusive"        | 15점  |
    | 경쟁 입찰자 1~2사 예상           | "limited"          |  8점  |
    | 경매/공개 프로세스 진행 중       | "auction"          |  2점  |

    알 수 없는 값: "limited" 기본값(8점) 적용.
    """
    return _COMPETITION_SCORES.get(competition_status, _COMPETITION_SCORES[COMPETITION_LIMITED])


# ─── 종합 점수 ────────────────────────────────────────────────────────────────

def strategic_score(
    cliff_patent: Patent,
    candidate_patent: Patent,
    company: Company | None,
    db: Session,
    is_listed: bool = False,
    is_vc_backed: bool = False,
    has_licensing_history: bool = False,
    geo_coverage: list[str] | None = None,
    has_ipr_history: bool = False,
    competition_status: str = COMPETITION_LIMITED,
) -> tuple[float, dict]:
    """Stage 4 전략적 적합성 종합 점수 산출 (0~100점).

    4가지 하위 점수를 합산하여 최대 100점을 반환한다:
        4-1. deal_feasibility_score     (0~35점) — 비상장 스타트업 우선
        4-2. portfolio_complementarity  (0~30점)
        4-3. patent_defensibility_score (0~20점)
        4-4. competition_score          (0~15점)

    재무 데이터(시가총액)는 점수에 반영하지 않는다.
    is_listed 는 yfinance 조회 결과로, 접근 용이성 판단에만 사용한다.

    Args:
        cliff_patent:          만료 특허 (originator 포트폴리오 출처)
        candidate_patent:      평가 대상 특허
        company:               candidate 소유 기업 (None 허용)
        db:                    DB 세션
        is_listed:             yfinance 상장 여부 (True=상장사)
        is_vc_backed:          VC/PE 지원 여부
        has_licensing_history: 과거 라이센싱 딜 이력
        geo_coverage:          특허 패밀리 등록 국가 목록
        has_ipr_history:       IPR 무효심판 이력
        competition_status:    경쟁 구도 ("exclusive"/"limited"/"auction")

    Returns:
        (total_score, breakdown)
        breakdown = {
            "deal_feasibility_score":      float,  # 0~35
            "portfolio_complementarity":   float,  # 0~30
            "patent_defensibility_score":  float,  # 0~20
            "competition_score":           float,  # 0~15
            "total":                       float,  # 0~100
            "is_listed":                   bool,
            "competition_status":          str,
        }
    """
    # 4-1. 접근 용이성 (비상장 스타트업 우선)
    s_deal = deal_feasibility_score(
        company=company,
        is_listed=is_listed,
        is_vc_backed=is_vc_backed,
        has_licensing_history=has_licensing_history,
    )

    # 4-2. 기술 보완성
    s_comp = portfolio_complementarity(cliff_patent, candidate_patent, db)

    # 4-3. 특허 방어성
    s_def = patent_defensibility_score(
        candidate_patent=candidate_patent,
        geo_coverage=geo_coverage,
        has_ipr_history=has_ipr_history,
    )

    # 4-4. 경쟁 구도
    s_comp_land = competition_score(competition_status)

    total = s_deal + s_comp + s_def + s_comp_land

    breakdown = {
        "deal_feasibility_score":     s_deal,
        "portfolio_complementarity":  s_comp,
        "patent_defensibility_score": s_def,
        "competition_score":          s_comp_land,
        "total":                      total,
        "is_listed":                  is_listed,
        "competition_status":         competition_status,
    }

    logger.debug(
        "strategic_score | candidate={} | deal={} comp={} def={} compet={} | TOTAL={:.1f}",
        candidate_patent.patent_id,
        s_deal, s_comp, s_def, s_comp_land,
        total,
    )

    return total, breakdown


# ─── Stage 4 전체 점수 산출 ──────────────────────────────────────────────────

def stage4_score_all(
    stage3_results: list[tuple[Patent, float, float]],
    cliff_patent: Patent,
    db: Session,
    enrichment_map: dict[str, dict] | None = None,
) -> list[tuple[Patent, float, float, float]]:
    """Stage 3 결과 전체에 Stage 4 점수를 산출하여 반환.

    Stage 4 는 Hard 필터 없이 전체 후보에 전략 점수를 매긴다.
    최종 Top-N 선정은 opportunity_ranker.py 에서 수행한다.

    Args:
        stage3_results:  Stage 3 출력 [(patent, tech_score, cml_score), ...]
        cliff_patent:    만료 특허
        db:              DB 세션
        enrichment_map:  {patent_id: {...}} 전략 데이터 보강 맵.
                         각 항목 지원 키:
                           "company"            : Company ORM 객체
                           "is_listed"          : bool  (yfinance 상장 여부)
                           "is_vc_backed"       : bool
                           "has_licensing_history": bool
                           "geo_coverage"       : list[str]
                           "has_ipr_history"    : bool
                           "competition_status" : str

    Returns:
        [(patent, tech_score, cml_score, strategic_score), ...]
        strategic_score DESC 정렬.
    """
    results: list[tuple[Patent, float, float, float]] = []

    for candidate, tech_score, cml_score in stage3_results:
        enrichment = (enrichment_map or {}).get(candidate.patent_id, {})

        score, breakdown = strategic_score(
            cliff_patent=cliff_patent,
            candidate_patent=candidate,
            company=enrichment.get("company"),
            db=db,
            is_listed=enrichment.get("is_listed", False),
            is_vc_backed=enrichment.get("is_vc_backed", False),
            has_licensing_history=enrichment.get("has_licensing_history", False),
            geo_coverage=enrichment.get("geo_coverage"),
            has_ipr_history=enrichment.get("has_ipr_history", False),
            competition_status=enrichment.get("competition_status", COMPETITION_LIMITED),
        )

        results.append((candidate, tech_score, cml_score, score))
        logger.debug(
            "stage4 | {} | tech={:.1f} cml={:.1f} str={:.1f}",
            candidate.patent_id, tech_score, cml_score, score,
        )

    results.sort(key=lambda t: t[3], reverse=True)

    logger.info(
        "stage4_score_all: {}건 점수 산출 완료",
        len(results),
    )
    return results
