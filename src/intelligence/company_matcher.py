"""국내 기업 매칭 및 투자 매력도 점수 산출 모듈.

5단계 매칭 프로세스:
  1. 한국 출원인 특허 필터링
  2. KIPRIS API로 법인 정보 조회
  3. 기업 유형 분류
  4. 투자 매력도 점수 산출
  5. 우선순위 목록 생성
"""
import math
from datetime import date
from typing import Optional
from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session
from ..db.models import Company, Patent, CompanyPatentMatch, PatentCliffScore

# CT.gov phase → 점수 가중치
_PHASE_WEIGHT = {
    "Phase 4":       1.0,
    "Phase 3":       1.0,
    "Phase 2":       0.55,
    "Phase 1":       0.25,
    "Early Phase 1": 0.12,
    "N/A":           0.05,
}


def compute_cliff_investment_score(
    cliff_drug_trials: list[dict],
    pipeline_breadth: int,
    patent_count: int = 0,
    is_listed: bool = False,
    founded_year: Optional[int] = None,
) -> float:
    """CT.gov 기반 투자 매력도 점수를 산출한다 (0~100점).

    구성 요소:
      - 임상 단계 × Cliff Score (최대 45점) : 가장 높은 임상 단계의 약물의 cliff_score
      - 파이프라인 넓이 (최대 20점)         : 타겟하는 cliff 약물 수
      - 특허 역량 (최대 20점)               : KIPRIS 국내 특허수 (log-정규화)
      - 기업 성숙도 (최대 15점)             : 설립연도, 상장 여부

    Args:
        cliff_drug_trials: [{drug_name, phase, cliff_score, ...}, ...]
        pipeline_breadth:  타겟 cliff 약물 수
        patent_count:      KIPRIS 국내 특허수
        is_listed:         상장 여부
        founded_year:      설립 연도
    """
    # 1. 임상 단계 × Cliff Score (45점)
    if cliff_drug_trials:
        clinical_score = max(
            _PHASE_WEIGHT.get(t.get("phase", "N/A"), 0.05)
            * (t.get("cliff_score", 0) / 100)
            * 45
            for t in cliff_drug_trials
        )
    else:
        clinical_score = 0.0

    # 2. 파이프라인 넓이 (20점)
    breadth_score = min(pipeline_breadth * 5.0, 20.0)

    # 3. 특허 역량 (20점) — log-정규화 (1000건 기준 만점)
    patent_score = min(
        math.log1p(patent_count) / math.log1p(1000) * 20.0, 20.0
    )

    # 4. 기업 성숙도 (15점)
    maturity = 8.0 if is_listed else 0.0
    if founded_year:
        age = date.today().year - founded_year
        maturity += min(age * 0.5, 7.0)

    total = clinical_score + breadth_score + patent_score + maturity
    return round(min(total, 100.0), 2)


def classify_company_type(
    name: str,
    employee_count: Optional[int],
    capital_bn: Optional[float],
    is_university: bool = False,
) -> str:
    """기업명/규모로 유형을 분류한다."""
    if is_university or any(kw in name for kw in ["대학교", "대학", "university", "college"]):
        return "university"
    if employee_count and employee_count > 500:
        return "large"
    if employee_count and employee_count > 50:
        return "sme"
    return "startup"


def compute_investment_score(
    patent_count: int,
    citation_count: int,
    founded_year: Optional[int],
    cliff_score: float,
    cpc_match_rate: float,
    has_clinical: bool = False,
    is_listed: bool = False,
) -> float:
    """투자 매력도 점수를 산출한다 (0~100점).

    구성 요소:
      - 특허 포트폴리오 강도 (특허 수 × 피인용 수) : 30점
      - 기업 성숙도 (설립 연도, 상장 여부)          : 20점
      - 기술-시장 적합도 (CPC 매칭률 × Cliff 점수) : 35점
      - 임상 파이프라인 존재 여부                   : 15점
    """
    # 1. 특허 포트폴리오 강도 (30점)
    patent_strength = min(patent_count * 2 + citation_count * 0.5, 30)

    # 2. 기업 성숙도 (20점)
    maturity = 0.0
    if founded_year:
        age = date.today().year - founded_year
        maturity = min(age * 1.5, 10)  # 최대 10점
    if is_listed:
        maturity += 10  # 상장 여부

    # 3. 기술-시장 적합도 (35점)
    market_fit = cpc_match_rate * (cliff_score / 100) * 35

    # 4. 임상 파이프라인 (15점)
    clinical = 15.0 if has_clinical else 0.0

    total = patent_strength + maturity + market_fit + clinical
    return round(min(total, 100.0), 2)


def match_companies_to_cliff(db: Session, year: int = None, top_n: int = 50) -> list[dict]:
    """Patent Cliff 영역과 국내 기업의 특허 포트폴리오를 매칭한다."""
    if year is None:
        year = date.today().year

    # 해당 연도 상위 Cliff 영역 조회
    cliff_scores = (
        db.query(PatentCliffScore)
        .filter(PatentCliffScore.year.between(year, year + 3))
        .order_by(PatentCliffScore.cliff_score.desc())
        .limit(10)
        .all()
    )

    if not cliff_scores:
        logger.warning("No cliff scores found. Run cliff_scorer first.")
        return []

    # 국내 기업의 개량 특허 후보 조회
    sql = text("""
        SELECT
            c.company_id,
            c.name,
            c.company_type,
            c.founded_year,
            c.patent_count,
            c.is_listed,
            c.clinical_pipeline,
            c.therapeutic_areas,
            COUNT(ip.id) as improvement_patent_count,
            AVG(ip.composite_score) as avg_improvement_score,
            SUM(p.citation_count) as total_citations,
            d.therapeutic_area,
            MAX(cs.cliff_score) as max_cliff_score
        FROM companies c
        JOIN improvement_patents ip ON TRUE
        JOIN patents p ON p.patent_id = ip.improvement_patent_id
            AND p.assignee ILIKE '%' || c.name || '%'
        LEFT JOIN patents bp ON bp.patent_id = ip.base_patent_id
        LEFT JOIN drugs d ON d.drug_id = bp.drug_id
        LEFT JOIN patent_cliff_scores cs ON cs.therapeutic_area = d.therapeutic_area
            AND cs.year BETWEEN :year AND :year_end
        WHERE c.country = 'KR'
        GROUP BY c.company_id, c.name, c.company_type, c.founded_year,
                 c.patent_count, c.is_listed, c.clinical_pipeline,
                 c.therapeutic_areas, d.therapeutic_area
        ORDER BY avg_improvement_score DESC
        LIMIT :n
    """)

    try:
        rows = db.execute(sql, {"year": year, "year_end": year + 3, "n": top_n}).fetchall()
        results = []
        for row in rows:
            r = dict(zip(row._mapping.keys(), row))
            r["investment_score"] = compute_investment_score(
                patent_count=r.get("patent_count") or 0,
                citation_count=r.get("total_citations") or 0,
                founded_year=r.get("founded_year"),
                cliff_score=r.get("max_cliff_score") or 1.0,
                cpc_match_rate=r.get("avg_improvement_score") or 0.0,
                has_clinical=bool(r.get("clinical_pipeline")),
                is_listed=bool(r.get("is_listed")),
            )
            results.append(r)
        results.sort(key=lambda x: x["investment_score"], reverse=True)
        return results
    except Exception as e:
        logger.error(f"Company matching query failed: {e}")
        return []


def update_company_scores(db: Session) -> int:
    """모든 국내 기업의 투자 매력도 점수를 갱신한다."""
    companies = db.query(Company).filter(Company.country == "KR").all()
    updated = 0
    year = date.today().year

    for company in companies:
        # 해당 기업의 개량 특허와 Cliff 점수를 조회
        sql = text("""
            SELECT AVG(ip.composite_score), MAX(cs.cliff_score)
            FROM improvement_patents ip
            JOIN patents p ON p.patent_id = ip.improvement_patent_id
                AND p.assignee ILIKE '%' || :name || '%'
            LEFT JOIN patents bp ON bp.patent_id = ip.base_patent_id
            LEFT JOIN drugs d ON d.drug_id = bp.drug_id
            LEFT JOIN patent_cliff_scores cs ON cs.therapeutic_area = d.therapeutic_area
                AND cs.year = :year
        """)
        try:
            row = db.execute(sql, {"name": company.name, "year": year}).fetchone()
            avg_score = row[0] or 0.0
            max_cliff = row[1] or 1.0

            company.investment_score = compute_investment_score(
                patent_count=company.patent_count or 0,
                citation_count=0,
                founded_year=company.founded_year,
                cliff_score=max_cliff,
                cpc_match_rate=avg_score,
                has_clinical=company.clinical_pipeline or False,
                is_listed=company.is_listed or False,
            )
            updated += 1
        except Exception as e:
            logger.debug(f"Score update failed for {company.name}: {e}")

    db.commit()
    logger.info(f"Updated investment scores for {updated} companies")
    return updated
