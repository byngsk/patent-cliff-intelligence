"""최종 기회 랭킹 및 DB 저장 (opportunity_ranker).

Stage 4 까지 산출된 세 가지 점수를 가중 평균하여 final_score 를 산출하고,
deal_type 추론 / deal_value 추정 / recommendation 텍스트 생성 후
licensing_opportunities 테이블에 Upsert 저장한다.

┌──────────────────────────────────────────────────────────────────────┐
│ 최종 점수 가중치                                                       │
│   technical_score  × 0.40  (기술 연관성)                              │
│   commercial_score × 0.35  (상업화 가능성)                            │
│   strategic_score  × 0.25  (딜 실행 가능성)                           │
│   ─────────────────────────                                           │
│   = final_score (0~100)                                               │
│                                                                      │
│ 주요 공개 함수                                                         │
│   compute_final_score()   : 가중 평균 산출                             │
│   infer_deal_type()       : "MA" / "licensing" / "co-development"     │
│   estimate_deal_value()   : 간이 딜 사이즈 추정 (USD M)                │
│   rank_opportunities()    : Top-N 랭킹 산출                            │
│   persist_opportunities() : licensing_opportunities 테이블 저장        │
└──────────────────────────────────────────────────────────────────────┘
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from loguru import logger
from sqlalchemy.orm import Session

from ..db.models import LicensingOpportunity, Patent
from .commercial_scorer import MARKET_SIZE_USD_BN, get_therapeutic_area
from .strategic_scorer import COMPETITION_LIMITED

# ─── 가중치 ───────────────────────────────────────────────────────────────────
WEIGHTS: dict[str, float] = {
    "technical":  0.40,
    "commercial": 0.35,
    "strategic":  0.25,
}

# ─── 기회 유형 상수 ──────────────────────────────────────────────────────────
OPPORTUNITY_TYPE_LIFECYCLE_EXT = "lifecycle_ext"
# ① 새 제형 / 새 투여경로 / 복합제 / 새 적응증  → Filter D (활성성분 기반)

OPPORTUNITY_TYPE_SUBSTITUTE = "substitute"
# ③ 동일 MOA/치료영역 대체 약품               → Filter A/B/C (IPC/MOA/인용)

# ─── 딜 유형 상수 ────────────────────────────────────────────────────────────
DEAL_TYPE_MA              = "MA"
DEAL_TYPE_LICENSING       = "licensing"
DEAL_TYPE_CO_DEVELOPMENT  = "co-development"


# ─── 랭킹 결과 데이터클래스 ──────────────────────────────────────────────────

@dataclass
class RankedOpportunity:
    """Stage 1~4 점수 합산 후 랭킹된 단일 기회.

    `rank_opportunities()` 반환값의 원소이며, `persist_opportunities()`
    에서 `LicensingOpportunity` ORM 행으로 변환되어 DB 에 저장된다.
    """
    rank:                   int
    candidate_patent:       Patent

    cliff_patent_id:        str
    candidate_patent_id:    str
    candidate_company_id:   Optional[str]

    # 기회 유형
    opportunity_type:       str   # "lifecycle_ext" / "substitute"

    # 점수 (0~100)
    technical_score:        float
    commercial_score:       float
    strategic_score:        float
    final_score:            float

    # 상장 여부 (yfinance 판별, 점수 미반영 — 표시용)
    is_listed:              bool = False

    # 출력
    evergreen_patterns:     list[str] = field(default_factory=list)
    deal_type:              str  = DEAL_TYPE_CO_DEVELOPMENT
    estimated_value_usd_m:  float = 0.0
    recommendation:         str  = ""


# ─── 핵심 계산 함수 ──────────────────────────────────────────────────────────

def compute_final_score(
    technical_score: float,
    commercial_score: float,
    strategic_score: float,
) -> float:
    """세 점수를 가중 평균하여 최종 점수(0~100) 산출.

    Returns:
        0~100 (float)
    """
    return (
        technical_score  * WEIGHTS["technical"]  +
        commercial_score * WEIGHTS["commercial"] +
        strategic_score  * WEIGHTS["strategic"]
    )


def infer_deal_type(
    opportunity_type: str,
    technical_score: float,
    commercial_score: float,
    strategic_score: float,
) -> str:
    """점수 패턴과 기회 유형으로부터 딜 유형을 추론.

    Lifecycle Extension (lifecycle_ext):
        strategic ≥75 AND commercial ≥75 → M&A  (플랫폼 기술 통째 인수)
        technical ≥60                    → 라이센싱
        그 외                             → 공동 임상개발

    Substitute Licensing (substitute):
        strategic ≥70 AND commercial ≥70 → M&A
        technical ≥70                    → 라이센싱
        그 외                             → 공동개발

    Returns:
        "MA" / "licensing" / "co-development"
    """
    if opportunity_type == OPPORTUNITY_TYPE_LIFECYCLE_EXT:
        if strategic_score >= 75 and commercial_score >= 75:
            return DEAL_TYPE_MA
        if technical_score >= 60:
            return DEAL_TYPE_LICENSING
        return DEAL_TYPE_CO_DEVELOPMENT

    # substitute (기본)
    if strategic_score >= 70 and commercial_score >= 70:
        return DEAL_TYPE_MA
    if technical_score >= 70:
        return DEAL_TYPE_LICENSING
    return DEAL_TYPE_CO_DEVELOPMENT


def estimate_deal_value(
    therapeutic_area: str,
    final_score: float,
) -> float:
    """간이 딜 사이즈 추정 (USD M).

    공식:
        base(USD M) = MARKET_SIZE_USD_BN[area] × 1000  (기본 10 Bn × 1000)
        value       = base × (final_score / 100) × 0.05

    (시장 규모의 5% 프리미엄 + 점수 비례)
    실제 딜에서는 DCF 모델 사용 권장.

    Returns:
        예상 딜 가치 (USD M, float)
    """
    base_bn = MARKET_SIZE_USD_BN.get(therapeutic_area, 10.0)
    base_m  = base_bn * 1000.0
    return round(base_m * (final_score / 100.0) * 0.05, 1)


def build_recommendation(
    candidate_patent: Patent,
    therapeutic_area: str,
    tech_score: float,
    cml_score: float,
    strat_score: float,
    final_score: float,
    deal_type: str,
    estimated_value: float,
    opportunity_type: str,
) -> str:
    """텍스트 기반 추천 이유 생성.

    Returns:
        한 단락 분량의 추천 요약 문자열
    """
    assignee = candidate_patent.assignee or "미상"
    pat_id   = candidate_patent.patent_id
    expiry   = (
        candidate_patent.expiry_date_effective.strftime("%Y-%m")
        if candidate_patent.expiry_date_effective else "미상"
    )

    type_label = {
        OPPORTUNITY_TYPE_LIFECYCLE_EXT: "라이프사이클 연장 (새 제형/적응증)",
        OPPORTUNITY_TYPE_SUBSTITUTE:    "대체 라이센싱 (동일 MOA/치료영역)",
    }.get(opportunity_type, opportunity_type)

    deal_label = {
        DEAL_TYPE_MA:             "M&A 추천",
        DEAL_TYPE_LICENSING:      "라이센싱 계약 추천",
        DEAL_TYPE_CO_DEVELOPMENT: "공동 임상개발 추천",
    }.get(deal_type, deal_type)

    score_str = (
        f"기술 {tech_score:.0f}점 / 상업성 {cml_score:.0f}점 / "
        f"전략성 {strat_score:.0f}점 → 최종 {final_score:.1f}점"
    )

    return (
        f"[{type_label}] {assignee}의 특허 {pat_id} (만료: {expiry})\n"
        f"{score_str}\n"
        f"치료 영역: {therapeutic_area} | 딜 유형: {deal_label} | "
        f"예상 규모: ${estimated_value:,.0f}M"
    )


# ─── 메인 랭킹 함수 ──────────────────────────────────────────────────────────

def rank_opportunities(
    stage4_results: list[tuple[Patent, float, float, float]],
    cliff_patent: Patent,
    db: Session,
    opportunity_type_map: dict[str, str] | None = None,
    enrichment_map: dict[str, dict] | None = None,
    top_n: int = 10,
) -> list[RankedOpportunity]:
    """Stage 4 결과를 최종 점수로 랭킹하여 Top-N 반환.

    Stage 4 이미 strategic_score DESC 로 정렬되어 있으나,
    여기서 final_score(가중 평균) 기준으로 재정렬 후 Top-N 선정한다.

    Args:
        stage4_results:      [(patent, tech_score, cml_score, strat_score), ...]
        cliff_patent:        만료 특허 (therapeutic_area 추출용)
        db:                  DB 세션
        opportunity_type_map: {patent_id: "lifecycle_ext"/"substitute"}
                              미제공 시 모두 "substitute" 기본값
        enrichment_map:      {patent_id: {company, market_cap_usd_m, ...}}
                             strategic_scorer 에서 사용한 것과 동일 구조
        top_n:               상위 N건 반환 (기본 10)

    Returns:
        list[RankedOpportunity]  (final_score DESC, 1-indexed rank)
    """
    opp_map    = opportunity_type_map or {}
    enrich_map = enrichment_map or {}

    # therapeutic_area 한 번만 조회
    therapeutic_area = get_therapeutic_area(cliff_patent, db)

    scored: list[tuple[float, RankedOpportunity]] = []

    for candidate, tech_score, cml_score, strat_score in stage4_results:
        pid        = candidate.patent_id
        enrichment = enrich_map.get(pid, {})
        opp_type   = opp_map.get(pid, OPPORTUNITY_TYPE_SUBSTITUTE)

        final = compute_final_score(tech_score, cml_score, strat_score)
        deal  = infer_deal_type(opp_type, tech_score, cml_score, strat_score)
        value = estimate_deal_value(therapeutic_area, final)

        company = enrichment.get("company")
        company_id: str | None = (
            company.company_id if company is not None else None
        )

        evergreen: list[str] = enrichment.get("evergreen_patterns", [])

        rec = build_recommendation(
            candidate_patent=candidate,
            therapeutic_area=therapeutic_area,
            tech_score=tech_score,
            cml_score=cml_score,
            strat_score=strat_score,
            final_score=final,
            deal_type=deal,
            estimated_value=value,
            opportunity_type=opp_type,
        )

        ranked_opp = RankedOpportunity(
            rank=0,   # 나중에 설정
            candidate_patent=candidate,
            cliff_patent_id=cliff_patent.patent_id,
            candidate_patent_id=pid,
            candidate_company_id=company_id,
            opportunity_type=opp_type,
            technical_score=round(tech_score,  2),
            commercial_score=round(cml_score,  2),
            strategic_score=round(strat_score, 2),
            final_score=round(final, 2),
            is_listed=enrichment.get("is_listed", False),
            evergreen_patterns=evergreen,
            deal_type=deal,
            estimated_value_usd_m=value,
            recommendation=rec,
        )
        scored.append((final, ranked_opp))

    # final_score DESC 정렬 → Top-N 선택
    scored.sort(key=lambda t: t[0], reverse=True)
    top = scored[:top_n]

    # rank 부여 (1-indexed)
    result: list[RankedOpportunity] = []
    for i, (_, opp) in enumerate(top, start=1):
        opp.rank = i
        result.append(opp)
        logger.debug(
            "rank #{} | {} | final={:.1f} deal={} value=${:.0f}M",
            i, opp.candidate_patent_id,
            opp.final_score, opp.deal_type,
            opp.estimated_value_usd_m,
        )

    logger.info(
        "rank_opportunities: {}건 → Top-{} 선정 완료",
        len(stage4_results), len(result),
    )
    return result


# ─── DB 저장 ─────────────────────────────────────────────────────────────────

def persist_opportunities(
    ranked: list[RankedOpportunity],
    db: Session,
) -> int:
    """RankedOpportunity 목록을 licensing_opportunities 테이블에 Upsert 저장.

    UniqueConstraint(cliff_patent_id, candidate_patent_id) 를 준수하기 위해
    기존 행이 존재하면 UPDATE, 없으면 INSERT 한다.

    Args:
        ranked: rank_opportunities() 반환값
        db:     DB 세션 (commit 을 호출하지 않으므로 호출자가 commit 필요)

    Returns:
        저장(insert + update) 건수
    """
    saved = 0

    for opp in ranked:
        # 기존 행 조회
        existing: LicensingOpportunity | None = (
            db.query(LicensingOpportunity)
            .filter(
                LicensingOpportunity.cliff_patent_id     == opp.cliff_patent_id,
                LicensingOpportunity.candidate_patent_id == opp.candidate_patent_id,
            )
            .first()
        )

        if existing:
            # UPDATE
            existing.candidate_company_id  = opp.candidate_company_id
            existing.opportunity_type      = opp.opportunity_type
            existing.technical_score       = opp.technical_score
            existing.commercial_score      = opp.commercial_score
            existing.strategic_score       = opp.strategic_score
            existing.final_score           = opp.final_score
            existing.evergreen_patterns    = opp.evergreen_patterns
            existing.deal_type             = opp.deal_type
            existing.estimated_value_usd_m = opp.estimated_value_usd_m
            existing.recommendation        = opp.recommendation
            existing.rank                  = opp.rank
            logger.debug("UPDATE licensing_opportunity | cliff={} cand={}",
                         opp.cliff_patent_id, opp.candidate_patent_id)
        else:
            # INSERT
            row = LicensingOpportunity(
                cliff_patent_id        = opp.cliff_patent_id,
                candidate_patent_id    = opp.candidate_patent_id,
                candidate_company_id   = opp.candidate_company_id,
                opportunity_type       = opp.opportunity_type,
                technical_score        = opp.technical_score,
                commercial_score       = opp.commercial_score,
                strategic_score        = opp.strategic_score,
                final_score            = opp.final_score,
                evergreen_patterns     = opp.evergreen_patterns,
                deal_type              = opp.deal_type,
                estimated_value_usd_m  = opp.estimated_value_usd_m,
                recommendation         = opp.recommendation,
                rank                   = opp.rank,
            )
            db.add(row)
            logger.debug("INSERT licensing_opportunity | cliff={} cand={}",
                         opp.cliff_patent_id, opp.candidate_patent_id)

        saved += 1

    logger.info("persist_opportunities: {} 건 저장 완료 (commit 대기 중)", saved)
    return saved
