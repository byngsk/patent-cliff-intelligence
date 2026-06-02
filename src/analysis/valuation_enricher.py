"""재무 데이터 보강 모듈 (valuation_enricher).

yfinance 를 이용해 기업의 상장 여부(is_listed)만 자동 판별한다.
재무 데이터(시가총액 등)는 점수에 반영하지 않는다.

┌──────────────────────────────────────────────────────────────────────┐
│ 상장 여부 판별 로직                                                   │
│   - company.stock_code 존재 → yfinance 조회 시도                     │
│   - 조회 성공 → 상장사 (is_listed=True)                              │
│   - 조회 실패 / stock_code 없음 → 비상장 스타트업 (is_listed=False)  │
└──────────────────────────────────────────────────────────────────────┘

주요 공개 함수:
    fetch_yfinance_market_cap()  : yfinance 상장 여부 조회 (bool)
    check_listed_status()        : Company → is_listed bool 반환
    build_enrichment_map()       : 후보 특허 목록 → enrichment_map 빌드
"""
from __future__ import annotations

from typing import Optional

from loguru import logger
from sqlalchemy.orm import Session

from ..db.models import Company, CompanyPatentMatch, Patent
from .strategic_scorer import COMPETITION_LIMITED


# ─── 상수 ─────────────────────────────────────────────────────────────────────

# 한국 주식 거래소 suffix (yfinance 조회용)
# stock_code 는 숫자 6자리(예: "141080") 또는 영숫자 혼합(예: "0009K0") 모두 허용
_KR_EXCHANGE_SUFFIXES: list[str] = [".KS", ".KQ"]

# VC 지원 가능성이 높은 기업 유형 (한글 타입 기준)
_VC_BACKED_COMPANY_TYPES: frozenset[str] = frozenset({"비상장"})


# ─── yfinance 상장 여부 조회 ───────────────────────────────────────────────────

def fetch_yfinance_market_cap(ticker: str) -> Optional[float]:
    """yfinance 로 시가총액 조회 (USD M). 상장 판별용.

    Returns:
        시가총액 USD M (float), 조회 실패 시 None
    """
    try:
        import yfinance as yf   # lazy import (선택적 의존성)
        info = yf.Ticker(ticker).fast_info
        cap = getattr(info, "market_cap", None)
        if cap and cap > 0:
            return round(cap / 1_000_000, 1)
    except Exception as exc:
        logger.debug("yfinance fetch failed | ticker={} | {}", ticker, exc)
    return None


def _fetch_kr_market_cap(stock_code: str) -> Optional[float]:
    """한국 주식 코드로 시총 조회 (KOSPI .KS → KOSDAQ .KQ 순).

    - 숫자 6자리 코드 (예: "141080") 와 영숫자 혼합 코드 (예: "0009K0") 모두 지원.
    - 이미 suffix 가 포함된 코드 (예: "141080.KQ") 는 suffix 를 제거 후 재시도.
    - 두 거래소 모두 실패 시 코드를 그대로 ticker 로 사용해 한 번 더 시도.
    """
    # suffix 중복 방지: 이미 .KS/.KQ 로 끝나면 제거
    base = stock_code
    for s in _KR_EXCHANGE_SUFFIXES:
        if base.upper().endswith(s):
            base = base[: -len(s)]
            break

    for suffix in _KR_EXCHANGE_SUFFIXES:
        cap = fetch_yfinance_market_cap(f"{base}{suffix}")
        if cap is not None:
            return cap

    # 마지막 수단: suffix 없이 원본 코드 그대로 시도 (일부 ETF·특수 종목)
    if base != stock_code:
        cap = fetch_yfinance_market_cap(stock_code)
        if cap is not None:
            return cap

    return None


def check_listed_status(company: Optional[Company]) -> bool:
    """yfinance 조회로 기업의 상장 여부를 판별한다.

    - company.stock_code 존재 AND yfinance 조회 성공 → True (상장사)
    - 그 외 → False (비상장 / 스타트업)

    재무 데이터(시가총액)는 점수에 사용하지 않으며 참고 표시용으로만 쓰인다.
    """
    if company is None:
        return False

    # DB 에 이미 상장 정보가 있으면 yfinance 스킵
    if company.is_listed and company.stock_code:
        cap = _fetch_kr_market_cap(company.stock_code)
        listed = cap is not None
        logger.debug(
            "check_listed | {} | stock_code={} | listed={}",
            company.name, company.stock_code, listed,
        )
        return listed

    return False


# ─── Company 조회 헬퍼 ────────────────────────────────────────────────────────

def _get_company_for_patent(patent: Patent, db: Session) -> Optional[Company]:
    """patent_id 로 연결된 Company ORM 객체 반환.

    우선순위:
    1. CompanyPatentMatch 테이블 조회
    2. Company.name 이 patent.assignee 와 일치하는 경우
    """
    match: CompanyPatentMatch | None = (
        db.query(CompanyPatentMatch)
        .filter(CompanyPatentMatch.patent_id == patent.patent_id)
        .first()
    )
    if match and match.company_id:
        company = db.query(Company).get(match.company_id)
        if company:
            return company

    if patent.assignee:
        company = (
            db.query(Company)
            .filter(Company.name == patent.assignee)
            .first()
        )
        if company:
            return company

    return None


def _is_vc_backed(company: Company) -> bool:
    """비상장 유형이면 VC 지원 가능성이 높다고 간주."""
    if not company:
        return False
    return (company.company_type or "") in _VC_BACKED_COMPANY_TYPES


def _get_geo_coverage(patent: Patent) -> Optional[list[str]]:
    """특허 지리적 커버리지 추정 (현재는 단일 country 값)."""
    if patent.country:
        return [patent.country]
    return None


# ─── 메인 보강 함수 ──────────────────────────────────────────────────────────

def build_enrichment_map(
    candidates: list[Patent],
    db: Session,
    competition_status_map: Optional[dict[str, str]] = None,
    has_ipr_map: Optional[dict[str, bool]] = None,
) -> dict[str, dict]:
    """후보 특허 목록으로부터 enrichment_map 빌드.

    stage4_score_all() 의 enrichment_map 인자와 동일한 구조를 반환한다.
    재무 데이터(시가총액)는 포함하지 않으며, is_listed 상장 여부만 포함한다.

    Args:
        candidates:             Stage 3 통과 후보 Patent ORM 목록
        db:                     DB 세션
        competition_status_map: {patent_id: "exclusive"/"limited"/"auction"}
        has_ipr_map:            {patent_id: True/False} IPR 이력 맵

    Returns:
        enrichment_map: {
            patent_id: {
                "company":               Company | None,
                "is_listed":             bool,       # yfinance 상장 판별
                "is_vc_backed":          bool,
                "has_licensing_history": bool,
                "geo_coverage":          list[str] | None,
                "has_ipr_history":       bool,
                "competition_status":    str,
                "evergreen_patterns":    list[str],
            }
        }
    """
    comp_status_map = competition_status_map or {}
    ipr_map         = has_ipr_map or {}
    enrichment: dict[str, dict] = {}

    listed_count = 0

    for patent in candidates:
        pid      = patent.patent_id
        company  = _get_company_for_patent(patent, db)
        is_listed = check_listed_status(company)
        vc_backed = _is_vc_backed(company) if company else False
        geo       = _get_geo_coverage(patent)
        ipr_hist  = ipr_map.get(pid, False)
        comp_st   = comp_status_map.get(pid, COMPETITION_LIMITED)

        if is_listed:
            listed_count += 1

        enrichment[pid] = {
            "company":               company,
            "is_listed":             is_listed,
            "is_vc_backed":          vc_backed,
            "has_licensing_history": False,   # 딜 이력 테이블 미구현 → 보수적 기본값
            "geo_coverage":          geo,
            "has_ipr_history":       ipr_hist,
            "competition_status":    comp_st,
            "evergreen_patterns":    [],
        }

        logger.debug(
            "enrich | {} | company={} is_listed={} vc={}",
            pid,
            company.name if company else None,
            is_listed,
            vc_backed,
        )

    logger.info(
        "build_enrichment_map: {}건 보강 완료 (상장사={} 비상장={})",
        len(enrichment),
        listed_count,
        len(enrichment) - listed_count,
    )
    return enrichment
