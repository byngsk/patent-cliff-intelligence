"""Patent Cliff Intelligence System — FastAPI REST API."""
import os
from datetime import date
from typing import Optional
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException, Query, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from loguru import logger
from sqlalchemy.orm import Session
from sqlalchemy import text

from ..db.connection import get_db, init_db
from ..db.models import Patent, Drug, Company, PatentCliffScore, ImprovementPatent
from .routes.opportunities import router as opportunities_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Patent Cliff Intelligence API starting...")
    init_db()
    yield
    logger.info("API shutting down")


app = FastAPI(
    title="Patent Cliff Intelligence API",
    description="바이오테크 투자 인텔리전스를 위한 특허 만료 분석 API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── 라우터 등록 ──────────────────────────────────────────────────────────────
app.include_router(opportunities_router)


# ── Response Models ──────────────────────────────────────────────────────────

class CliffScoreResponse(BaseModel):
    therapeutic_area: str
    year: int
    cliff_score: float
    patent_count: int
    priority: str

class PatentResponse(BaseModel):
    patent_id: str
    assignee: Optional[str]
    expiry_date_effective: Optional[date]
    country: str
    ipc_codes: Optional[list[str]]
    drug_name: Optional[str]
    therapeutic_area: Optional[str]

class CompanyResponse(BaseModel):
    company_id: str
    name: str
    company_type: Optional[str]
    founded_year: Optional[int]
    patent_count: Optional[int]
    investment_score: Optional[float]
    is_listed: Optional[bool]
    therapeutic_areas: Optional[list[str]]

class ImprovementPatentResponse(BaseModel):
    base_patent_id: str
    improvement_patent_id: str
    composite_score: float
    citation_score: float
    cpc_score: float
    nlp_score: float
    assignee_country: Optional[str]

class PipelineStatus(BaseModel):
    status: str
    message: str


# ── Helper ───────────────────────────────────────────────────────────────────

def _priority_label(score: float) -> str:
    if score >= 80:
        return "High Priority"
    elif score >= 50:
        return "Medium Priority"
    return "Low Priority"


# ── Endpoints ────────────────────────────────────────────────────────────────

@app.get("/", tags=["health"])
def root():
    return {"status": "ok", "service": "Patent Cliff Intelligence API v1.0"}


@app.get("/health", tags=["health"])
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "healthy", "database": "connected"}
    except Exception as e:
        raise HTTPException(status_code=503, detail=str(e))


@app.get("/api/v1/cliff-scores", response_model=list[CliffScoreResponse], tags=["cliff"])
def get_cliff_scores(
    year: int = Query(default=date.today().year, description="대상 연도"),
    area: Optional[str] = Query(default=None, description="치료 영역 필터"),
    db: Session = Depends(get_db),
):
    """특정 연도 및 치료 영역의 Patent Cliff Score를 조회한다."""
    query = db.query(PatentCliffScore).filter(PatentCliffScore.year == year)
    if area:
        query = query.filter(PatentCliffScore.therapeutic_area.ilike(f"%{area}%"))
    scores = query.order_by(PatentCliffScore.cliff_score.desc()).all()

    return [
        CliffScoreResponse(
            therapeutic_area=s.therapeutic_area,
            year=s.year,
            cliff_score=s.cliff_score,
            patent_count=s.patent_count,
            priority=_priority_label(s.cliff_score),
        )
        for s in scores
    ]


@app.get("/api/v1/patents/expiring", response_model=list[PatentResponse], tags=["patents"])
def get_expiring_patents(
    start: str = Query(description="시작일 (YYYY-MM-DD)"),
    end: str = Query(description="종료일 (YYYY-MM-DD)"),
    area: Optional[str] = Query(default=None, description="치료 영역 필터"),
    db: Session = Depends(get_db),
):
    """기간 내 만료 예정 특허 목록을 조회한다."""
    try:
        start_date = date.fromisoformat(start)
        end_date = date.fromisoformat(end)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")

    query = db.query(Patent).filter(
        Patent.expiry_date_effective >= start_date,
        Patent.expiry_date_effective <= end_date,
    )

    if area:
        query = query.join(Patent.drug).filter(
            Drug.therapeutic_area.ilike(f"%{area}%")
        )

    patents = query.order_by(Patent.expiry_date_effective).limit(200).all()

    return [
        PatentResponse(
            patent_id=p.patent_id,
            assignee=p.assignee,
            expiry_date_effective=p.expiry_date_effective,
            country=p.country or "US",
            ipc_codes=p.ipc_codes,
            drug_name=p.drug.brand_name if p.drug else None,
            therapeutic_area=p.drug.therapeutic_area if p.drug else None,
        )
        for p in patents
    ]


@app.get(
    "/api/v1/improvement-patents",
    response_model=list[ImprovementPatentResponse],
    tags=["patents"],
)
def get_improvement_patents(
    base_patent: str = Query(description="기본 특허 번호"),
    min_score: float = Query(default=0.1, description="최소 종합 점수"),
    db: Session = Depends(get_db),
):
    """특정 기본 특허에 대한 개량 특허 후보를 조회한다."""
    records = (
        db.query(ImprovementPatent)
        .filter(
            ImprovementPatent.base_patent_id == base_patent,
            ImprovementPatent.composite_score >= min_score,
        )
        .order_by(ImprovementPatent.composite_score.desc())
        .limit(100)
        .all()
    )
    return [
        ImprovementPatentResponse(
            base_patent_id=r.base_patent_id,
            improvement_patent_id=r.improvement_patent_id,
            composite_score=r.composite_score,
            citation_score=r.citation_score,
            cpc_score=r.cpc_score,
            nlp_score=r.nlp_score,
            assignee_country=r.assignee_country,
        )
        for r in records
    ]


@app.get(
    "/api/v1/companies/scouting",
    response_model=list[CompanyResponse],
    tags=["companies"],
)
def get_scouting_companies(
    area: Optional[str] = Query(default=None, description="치료 영역 필터"),
    min_score: float = Query(default=0.0, description="최소 투자 매력도 점수"),
    company_type: Optional[str] = Query(default=None, description="기업 유형 (startup/sme/large/university)"),
    db: Session = Depends(get_db),
):
    """투자 후보 국내 기업 목록을 조회한다."""
    query = db.query(Company).filter(
        Company.country == "KR",
        Company.investment_score >= min_score,
    )
    if company_type:
        query = query.filter(Company.company_type == company_type)
    if area:
        query = query.filter(Company.therapeutic_areas.any(area))

    companies = query.order_by(Company.investment_score.desc()).limit(100).all()
    return [
        CompanyResponse(
            company_id=c.company_id,
            name=c.name,
            company_type=c.company_type,
            founded_year=c.founded_year,
            patent_count=c.patent_count,
            investment_score=c.investment_score,
            is_listed=c.is_listed,
            therapeutic_areas=c.therapeutic_areas,
        )
        for c in companies
    ]


@app.get(
    "/api/v1/companies/{company_id}/patents",
    response_model=list[PatentResponse],
    tags=["companies"],
)
def get_company_patents(company_id: str, db: Session = Depends(get_db)):
    """특정 기업의 보유 특허 포트폴리오를 조회한다."""
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    patents = (
        db.query(Patent)
        .filter(Patent.assignee.ilike(f"%{company.name}%"), Patent.country == "KR")
        .order_by(Patent.citation_count.desc())
        .limit(100)
        .all()
    )
    return [
        PatentResponse(
            patent_id=p.patent_id,
            assignee=p.assignee,
            expiry_date_effective=p.expiry_date_effective,
            country=p.country or "KR",
            ipc_codes=p.ipc_codes,
            drug_name=None,
            therapeutic_area=None,
        )
        for p in patents
    ]


@app.post("/api/v1/analysis/refresh", response_model=PipelineStatus, tags=["pipeline"])
def refresh_analysis(background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """데이터 수집 및 분석 파이프라인을 수동으로 트리거한다."""
    from pathlib import Path
    from ..ingestion import fda_orange_book
    from ..analysis import cliff_scorer

    def _run_pipeline():
        data_dir = Path(os.getenv("DATA_DIR", "./data"))
        try:
            logger.info("Pipeline started: FDA Orange Book")
            fda_orange_book.run(db, data_dir)
            logger.info("Pipeline: Computing cliff scores")
            cliff_scorer.compute_cliff_scores(db)
            logger.info("Pipeline completed successfully")
        except Exception as e:
            logger.error(f"Pipeline error: {e}")

    background_tasks.add_task(_run_pipeline)
    return PipelineStatus(status="started", message="분석 파이프라인이 백그라운드에서 실행 중입니다.")
