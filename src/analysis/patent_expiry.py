"""특허 유효 만료일 계산 모듈.

미국 특허 기준:
  유효 만료일 = 출원일 + 20년 + PTE(최대 5년) + PTA(심사 지연 보정)

PTE (Patent Term Extension): FDA 심사 지연 보정, 최대 1,825일(5년)
PTA (Patent Term Adjustment): USPTO 심사 지연 보정, 일 단위 가산
"""
from datetime import date, timedelta
from typing import Optional
from loguru import logger
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_
from ..db.models import Patent

MAX_PTE_DAYS = 1825  # 5년


def calc_nominal_expiry(filing_date: date) -> date:
    """명목 만료일 계산: 출원일 + 20년."""
    try:
        return filing_date.replace(year=filing_date.year + 20)
    except ValueError:
        # 2월 29일 처리
        return filing_date.replace(year=filing_date.year + 20, day=28)


def calc_effective_expiry(
    filing_date: date,
    pte_days: int = 0,
    pta_days: int = 0,
) -> date:
    """유효 만료일 계산 (PTE/PTA 보정 포함)."""
    nominal = calc_nominal_expiry(filing_date)
    pte_days = min(pte_days, MAX_PTE_DAYS)
    return nominal + timedelta(days=pte_days + pta_days)


def update_expiry_dates(db: Session) -> int:
    """filing_date는 있지만 expiry_date가 없는 특허들의 만료일을 계산한다."""
    patents = db.query(Patent).filter(
        Patent.filing_date.isnot(None),
        or_(
            Patent.expiry_date_nominal.is_(None),
            Patent.expiry_date_effective.is_(None),
        ),
    ).all()

    updated = 0
    for patent in patents:
        patent.expiry_date_nominal = calc_nominal_expiry(patent.filing_date)
        patent.expiry_date_effective = calc_effective_expiry(
            patent.filing_date,
            pte_days=patent.pte_days or 0,
            pta_days=patent.pta_days or 0,
        )
        updated += 1

    db.commit()
    logger.info(f"Updated expiry dates for {updated} patents")
    return updated


def get_expiring_patents(
    db: Session,
    start_year: int,
    end_year: int,
    therapeutic_area: Optional[str] = None,
) -> list[Patent]:
    """지정 기간 내 만료 예정 특허를 조회한다."""
    start_date = date(start_year, 1, 1)
    end_date = date(end_year, 12, 31)

    query = db.query(Patent).filter(
        Patent.expiry_date_effective >= start_date,
        Patent.expiry_date_effective <= end_date,
    )

    if therapeutic_area:
        query = query.join(Patent.drug).filter(
            Patent.drug.has(therapeutic_area=therapeutic_area)
        )

    return query.all()
