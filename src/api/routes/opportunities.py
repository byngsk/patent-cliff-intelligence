"""Licensing Opportunity API 라우터.

설계 문서 §8 에 명세된 엔드포인트를 구현한다.

엔드포인트:
    GET  /api/v1/opportunities
    GET  /api/v1/opportunities/drug/{drug_name}
    GET  /api/v1/opportunities/{opp_id}
    POST /api/v1/opportunities/analyze/prepare
    POST /api/v1/opportunities/analyze/finalize
    GET  /api/v1/opportunities/report/{cliff_patent_id}

2-Phase 분석 흐름:
    1. POST /analyze/prepare   — Stage 1~3 실행, session_id + CSV 템플릿 반환
    2. POST /analyze/finalize  — session_id 사용, Stage 4~5 실행, Top-N 결과 반환
"""

from __future__ import annotations

import base64
import uuid
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import Response
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...db.connection import get_db
from ...db.models import Drug, LicensingOpportunity, Patent
from ...analysis.commercial_scorer import stage3_filter
from ...analysis.opportunity_ranker import (
    persist_opportunities,
    rank_opportunities,
)
from ...analysis.strategic_scorer import stage4_score_all
from ...analysis.technical_scorer import run_stage1, run_stage2
from ...analysis.valuation_enricher import (
    build_enrichment_map,
    generate_enrichment_csv,
    get_unresolved_companies,
    load_manual_csv,
)

router = APIRouter(prefix="/api/v1/opportunities", tags=["opportunities"])

# ─── 인메모리 세션 스토어 (단일 프로세스용) ────────────────────────────────────
# 운영 환경에서는 Redis / DB 세션 테이블로 교체 권장
_SESSION_STORE: dict[str, dict] = {}


# ─── Request / Response 모델 ──────────────────────────────────────────────────

class OpportunityResponse(BaseModel):
    """단일 기회 응답 모델."""
    id:                   int
    cliff_patent_id:      str
    candidate_patent_id:  str
    candidate_company_id: Optional[str]
    opportunity_type:     str
    rank:                 Optional[int]

    technical_score:      Optional[float]
    commercial_score:     Optional[float]
    strategic_score:      Optional[float]
    final_score:          Optional[float]

    market_cap_usd_m:     Optional[float]
    valuation_source:     Optional[str]

    deal_type:            Optional[str]
    estimated_value_usd_m: Optional[float]
    evergreen_patterns:   Optional[list[str]]
    recommendation:       Optional[str]
    created_at:           Optional[datetime]

    class Config:
        from_attributes = True


class UnresolvedCompanyInfo(BaseModel):
    company_id: str
    name:       str


class PrepareRequest(BaseModel):
    cliff_patent_id:    str = Field(..., description="분석 대상 cliff patent ID")
    originator_company: str = Field(..., description="개발사 (Big Pharma) 이름")
    top_n:              int = Field(default=5, ge=1, le=50, description="결과 건수")


class PrepareResponse(BaseModel):
    session_id:              str
    cliff_patent_id:         str
    stage3_count:            int
    stage3_companies:        list[UnresolvedCompanyInfo]
    enrichment_csv_template: str   # base64 인코딩된 CSV 템플릿


class FinalizeRequest(BaseModel):
    session_id:     str = Field(..., description="prepare 단계에서 반환된 세션 ID")
    enrichment_csv: Optional[str] = Field(
        default=None,
        description="base64 인코딩된 재무 데이터 CSV (null 이면 Proxy 모드)",
    )


class FinalizeResponse(BaseModel):
    cliff_patent_id: str
    total_ranked:    int
    opportunities:   list[OpportunityResponse]


# ─── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _get_patent_or_404(patent_id: str, db: Session) -> Patent:
    p = db.query(Patent).filter(Patent.patent_id == patent_id).first()
    if not p:
        raise HTTPException(status_code=404, detail=f"Patent not found: {patent_id}")
    return p


def _opp_to_response(opp: LicensingOpportunity) -> OpportunityResponse:
    return OpportunityResponse(
        id=opp.id,
        cliff_patent_id=opp.cliff_patent_id,
        candidate_patent_id=opp.candidate_patent_id,
        candidate_company_id=opp.candidate_company_id,
        opportunity_type=opp.opportunity_type,
        rank=opp.rank,
        technical_score=opp.technical_score,
        commercial_score=opp.commercial_score,
        strategic_score=opp.strategic_score,
        final_score=opp.final_score,
        market_cap_usd_m=opp.market_cap_usd_m,
        valuation_source=opp.valuation_source,
        deal_type=opp.deal_type,
        estimated_value_usd_m=opp.estimated_value_usd_m,
        evergreen_patterns=opp.evergreen_patterns,
        recommendation=opp.recommendation,
        created_at=opp.created_at,
    )


def _run_stages_1_to_3(
    cliff_patent: Patent,
    db: Session,
) -> tuple[list, list, list, dict[str, str]]:
    """Stage 1~3 실행.

    Returns:
        (stage3_results, stage3_patents, unresolved_companies, opp_type_map)
    """
    # Stage 1
    substitute, lifecycle = run_stage1(cliff_patent, db, include_filter_d=True)

    # Stage 2
    stage2_results = run_stage2(cliff_patent, substitute, lifecycle, db)
    if not stage2_results:
        return [], [], [], {}

    stage2_tuples = [(d["candidate"], d["total"]) for d in stage2_results]
    opp_type_map  = {d["patent_id"]: d.get("opportunity_type", "substitute")
                     for d in stage2_results}

    # Stage 3
    stage3_results = stage3_filter(stage2_tuples, cliff_patent, db)
    if not stage3_results:
        return [], [], [], opp_type_map

    stage3_patents = [p for p, _, _ in stage3_results]

    # 임시 enrichment_map 으로 미확보 기업 추출
    tmp_enrichment = build_enrichment_map(stage3_patents, db)
    unresolved = get_unresolved_companies(tmp_enrichment)

    return stage3_results, stage3_patents, unresolved, opp_type_map


# ─── 엔드포인트 ───────────────────────────────────────────────────────────────

@router.get(
    "",
    response_model=list[OpportunityResponse],
    summary="저장된 기회 목록 조회",
)
def list_opportunities(
    cliff_patent_id: str = Query(..., description="Cliff patent ID"),
    top_n: int = Query(default=5, ge=1, le=50, description="결과 건수"),
    opportunity_type: Optional[str] = Query(
        default=None,
        description="기회 유형 필터 (lifecycle_ext | substitute)",
    ),
    db: Session = Depends(get_db),
) -> list[OpportunityResponse]:
    """저장된 분석 결과에서 Top-N 기회를 반환한다."""
    q = (
        db.query(LicensingOpportunity)
        .filter(LicensingOpportunity.cliff_patent_id == cliff_patent_id)
    )
    if opportunity_type:
        q = q.filter(LicensingOpportunity.opportunity_type == opportunity_type)

    opps = (
        q.order_by(LicensingOpportunity.final_score.desc())
        .limit(top_n)
        .all()
    )
    return [_opp_to_response(o) for o in opps]


@router.get(
    "/drug/{drug_name}",
    response_model=list[OpportunityResponse],
    summary="약품명으로 기회 탐색",
)
def list_opportunities_by_drug(
    drug_name: str,
    originator: Optional[str] = Query(default=None, description="개발사 이름 필터"),
    top_n: int = Query(default=5, ge=1, le=50),
    db: Session = Depends(get_db),
) -> list[OpportunityResponse]:
    """약품명(api_name 또는 brand_name)으로 cliff patent 를 찾아 기회를 조회한다."""
    drug_q = db.query(Drug).filter(
        Drug.api_name.ilike(f"%{drug_name}%")
        | Drug.brand_name.ilike(f"%{drug_name}%")
    )
    if originator:
        drug_q = drug_q.filter(Drug.originator.ilike(f"%{originator}%"))

    drugs = drug_q.all()
    if not drugs:
        raise HTTPException(status_code=404, detail=f"Drug not found: {drug_name}")

    drug_ids = [d.drug_id for d in drugs]
    cliff_patent_ids = [
        p.patent_id
        for p in db.query(Patent).filter(Patent.drug_id.in_(drug_ids)).all()
    ]
    if not cliff_patent_ids:
        raise HTTPException(
            status_code=404,
            detail=f"No patents found for drug: {drug_name}",
        )

    opps = (
        db.query(LicensingOpportunity)
        .filter(LicensingOpportunity.cliff_patent_id.in_(cliff_patent_ids))
        .order_by(LicensingOpportunity.final_score.desc())
        .limit(top_n)
        .all()
    )
    return [_opp_to_response(o) for o in opps]


@router.get(
    "/{opp_id}",
    response_model=OpportunityResponse,
    summary="특정 기회 상세 조회",
)
def get_opportunity(
    opp_id: int,
    db: Session = Depends(get_db),
) -> OpportunityResponse:
    """특정 기회의 상세 스코어 및 근거를 반환한다."""
    opp = db.query(LicensingOpportunity).get(opp_id)
    if not opp:
        raise HTTPException(status_code=404, detail=f"Opportunity not found: {opp_id}")
    return _opp_to_response(opp)


@router.post(
    "/analyze/prepare",
    response_model=PrepareResponse,
    summary="분석 Phase 1: Stage 1~3 실행 + 보강 CSV 템플릿 반환",
)
def analyze_prepare(
    req: PrepareRequest,
    db: Session = Depends(get_db),
) -> PrepareResponse:
    """Stage 1~3 를 실행하고 재무 데이터 보강용 CSV 템플릿을 반환한다.

    사용자는 CSV 에 PitchBook 등의 재무 데이터를 채운 뒤
    /analyze/finalize 에 base64 인코딩하여 전송한다.
    """
    cliff_patent = _get_patent_or_404(req.cliff_patent_id, db)

    stage3_results, stage3_patents, unresolved, opp_type_map = _run_stages_1_to_3(
        cliff_patent, db
    )

    if not stage3_results:
        raise HTTPException(
            status_code=422,
            detail=(
                "Stage 1~3 통과 후보 없음. "
                "cliff patent IPC 코드 및 DB 데이터를 확인하세요."
            ),
        )

    # 보강 CSV 템플릿 생성
    csv_content = generate_enrichment_csv(req.cliff_patent_id, unresolved)
    csv_b64 = base64.b64encode(csv_content.encode("utf-8")).decode("ascii")

    # 세션 저장
    session_id = str(uuid.uuid4())
    _SESSION_STORE[session_id] = {
        "cliff_patent_id":  req.cliff_patent_id,
        "top_n":            req.top_n,
        "stage3_results":   stage3_results,
        "stage3_patents":   stage3_patents,
        "opp_type_map":     opp_type_map,
        "created_at":       datetime.utcnow(),
    }

    logger.info(
        "analyze/prepare 완료 | session={} cliff={} stage3={}건 unresolved={}개",
        session_id, req.cliff_patent_id, len(stage3_results), len(unresolved),
    )

    return PrepareResponse(
        session_id=session_id,
        cliff_patent_id=req.cliff_patent_id,
        stage3_count=len(stage3_results),
        stage3_companies=[
            UnresolvedCompanyInfo(company_id=co.company_id, name=co.name)
            for co in unresolved
        ],
        enrichment_csv_template=csv_b64,
    )


@router.post(
    "/analyze/finalize",
    response_model=FinalizeResponse,
    summary="분석 Phase 2: Stage 4~5 실행 → Top-N 결과",
)
def analyze_finalize(
    req: FinalizeRequest,
    db: Session = Depends(get_db),
) -> FinalizeResponse:
    """Stage 4~5 를 실행하고 최종 Top-N 결과를 반환하여 DB 에 저장한다.

    enrichment_csv 가 null 이면 모든 기업을 Proxy 모드로 처리한다.
    """
    session = _SESSION_STORE.get(req.session_id)
    if not session:
        raise HTTPException(
            status_code=404,
            detail=f"session_id 미발견: {req.session_id}. /analyze/prepare 를 먼저 실행하세요.",
        )

    cliff_patent_id = session["cliff_patent_id"]
    cliff_patent    = _get_patent_or_404(cliff_patent_id, db)
    stage3_results  = session["stage3_results"]
    stage3_patents  = session["stage3_patents"]
    opp_type_map    = session["opp_type_map"]
    top_n           = session["top_n"]

    # 수동 CSV 디코딩
    manual_csv: dict | None = None
    if req.enrichment_csv:
        try:
            csv_bytes   = base64.b64decode(req.enrichment_csv)
            csv_content = csv_bytes.decode("utf-8")
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"enrichment_csv base64 디코딩 실패: {exc}",
            )

        # 임시 파일 없이 StringIO 를 직접 파싱하는 대신,
        # load_manual_csv 는 파일 경로를 요구하므로 임시 파일 작성
        import io, csv, tempfile, os
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".csv", delete=False, encoding="utf-8"
        ) as tmp:
            tmp.write(csv_content)
            tmp_path = tmp.name
        try:
            manual_csv = load_manual_csv(tmp_path)
        finally:
            os.unlink(tmp_path)

    # enrichment_map 빌드
    enrichment_map = build_enrichment_map(
        stage3_patents, db, manual_csv=manual_csv
    )

    # Stage 4: Strategic Score
    stage4_results = stage4_score_all(
        stage3_results, cliff_patent, db, enrichment_map=enrichment_map
    )

    # Stage 5: Ranking
    ranked = rank_opportunities(
        stage4_results, cliff_patent, db,
        opportunity_type_map=opp_type_map,
        enrichment_map=enrichment_map,
        top_n=top_n,
    )

    # DB 저장
    if ranked:
        saved = persist_opportunities(ranked, db)
        db.commit()
        logger.info(
            "analyze/finalize 완료 | session={} cliff={} ranked={}건 saved={}건",
            req.session_id, cliff_patent_id, len(ranked), saved,
        )

    # 세션 정리
    _SESSION_STORE.pop(req.session_id, None)

    # 저장된 행 조회해서 반환 (id 포함)
    saved_opps = (
        db.query(LicensingOpportunity)
        .filter(LicensingOpportunity.cliff_patent_id == cliff_patent_id)
        .order_by(LicensingOpportunity.final_score.desc())
        .limit(top_n)
        .all()
    )

    return FinalizeResponse(
        cliff_patent_id=cliff_patent_id,
        total_ranked=len(ranked),
        opportunities=[_opp_to_response(o) for o in saved_opps],
    )


@router.get(
    "/report/{cliff_patent_id}",
    summary="PDF 리포트 다운로드",
    responses={
        200: {
            "content": {"application/pdf": {}},
            "description": "PDF 리포트",
        },
    },
)
def download_report(
    cliff_patent_id: str,
    top_n: int = Query(default=5, ge=1, le=50),
    db: Session = Depends(get_db),
) -> Response:
    """licensing_opportunities 기반 PDF 리포트를 생성하여 반환한다.

    현재는 간단한 텍스트 기반 리포트를 반환한다.
    운영 시 reportlab / weasyprint 로 교체 권장.
    """
    cliff_patent = _get_patent_or_404(cliff_patent_id, db)

    opps = (
        db.query(LicensingOpportunity)
        .filter(LicensingOpportunity.cliff_patent_id == cliff_patent_id)
        .order_by(LicensingOpportunity.final_score.desc())
        .limit(top_n)
        .all()
    )
    if not opps:
        raise HTTPException(
            status_code=404,
            detail=(
                f"저장된 기회 없음: {cliff_patent_id}. "
                "/analyze/prepare → /analyze/finalize 를 먼저 실행하세요."
            ),
        )

    # ── 간이 PDF 내용 (텍스트 → reportlab 교체 가능) ─────────────────────────
    lines: list[str] = [
        "Patent Cliff Intelligence — Licensing Opportunity Report",
        f"Generated: {date.today()}",
        "=" * 60,
        f"Cliff Patent : {cliff_patent_id}",
        f"Assignee     : {cliff_patent.assignee or '미상'}",
        f"Expiry       : {cliff_patent.expiry_date_effective or '미상'}",
        f"Top-{top_n} Opportunities",
        "-" * 60,
    ]

    for i, o in enumerate(opps, start=1):
        lines.append(f"\n#{i}  {o.candidate_patent_id}")
        lines.append(f"    Type       : {o.opportunity_type}")
        lines.append(f"    Deal       : {o.deal_type}")
        lines.append(f"    Final Score: {o.final_score:.1f}")
        lines.append(f"    Est. Value : ${o.estimated_value_usd_m:,.0f}M" if o.estimated_value_usd_m else "    Est. Value : 미산출")
        if o.recommendation:
            for ln in o.recommendation.split("\n"):
                lines.append(f"    {ln}")

    lines.append("\n" + "=" * 60)
    lines.append("© Patent Cliff Intelligence System")

    report_text = "\n".join(lines).encode("utf-8")

    # 향후 reportlab PDF 생성으로 교체:
    # from reportlab.pdfgen import canvas
    # content_type = "application/pdf"

    return Response(
        content=report_text,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": (
                f"attachment; filename=report_{cliff_patent_id}.txt"
            ),
        },
    )
