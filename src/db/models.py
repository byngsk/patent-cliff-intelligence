"""SQLAlchemy ORM models for Patent Cliff Intelligence System."""
from datetime import date, datetime
from typing import List, Optional
from sqlalchemy import (
    Column, String, Integer, Float, Date, DateTime,
    ForeignKey, Text, Boolean, ARRAY, UniqueConstraint
)
from sqlalchemy.orm import relationship
from pgvector.sqlalchemy import Vector
from .connection import Base


class Drug(Base):
    """블록버스터 의약품 정보."""
    __tablename__ = "drugs"

    drug_id = Column(String(50), primary_key=True)
    brand_name = Column(String(500), nullable=False)
    api_name = Column(Text)                 # Active Pharmaceutical Ingredient
    therapeutic_area = Column(String(100))
    originator = Column(String(500))        # 개발사 (Big Pharma)
    revenue_usd_bn = Column(Float)          # 연간 매출 (십억 달러)
    approval_date = Column(Date)            # FDA 승인일
    nda_number = Column(String(20))         # FDA NDA/ANDA 번호

    patents = relationship("Patent", back_populates="drug")


class Patent(Base):
    """특허 메타데이터 및 만료 정보."""
    __tablename__ = "patents"

    patent_id = Column(String(30), primary_key=True)   # 특허 번호 (US1234567B2)
    drug_id = Column(String(50), ForeignKey("drugs.drug_id"), nullable=True)
    assignee = Column(String(300))                      # 출원인/양수인
    filing_date = Column(Date)                          # 출원일
    expiry_date_nominal = Column(Date)                  # 명목 만료일 (출원일+20년)
    expiry_date_effective = Column(Date)                # 유효 만료일 (PTE/PTA 보정)
    pte_days = Column(Integer, default=0)               # Patent Term Extension (일)
    pta_days = Column(Integer, default=0)               # Patent Term Adjustment (일)
    ipc_codes = Column(ARRAY(String))                   # IPC 분류 코드
    cpc_codes = Column(ARRAY(String))                   # CPC 분류 코드
    country = Column(String(10), default="US")          # 등록 국가
    citation_count = Column(Integer, default=0)         # 피인용 수
    abstract = Column(Text)                             # 초록
    claims_text = Column(Text)                          # 청구항 텍스트
    embedding = Column(Vector(1536))                    # 청구항 임베딩 (OpenAI ada-002)
    is_improvement = Column(Boolean, default=False)     # 개량 특허 여부
    improvement_score = Column(Float)                   # 개량 특허 종합 점수
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    drug = relationship("Drug", back_populates="patents")
    cliff_scores = relationship("PatentCliffScore", back_populates="top_patent")


class Company(Base):
    """한국 바이오·스타트업 기업 정보."""
    __tablename__ = "companies"

    company_id = Column(String(50), primary_key=True)
    name = Column(String(200), nullable=False)
    name_en = Column(String(200))
    country = Column(String(10), default="KR")
    company_type = Column(String(20))       # startup / sme / large / university
    founded_year = Column(Integer)
    employee_count = Column(Integer)
    capital_krw_bn = Column(Float)          # 자본금 (십억원)
    patent_count = Column(Integer, default=0)
    investment_score = Column(Float)        # 투자 매력도 점수 (0~100)
    kipris_id = Column(String(50))          # KIPRIS 등록 ID
    dart_corp_code = Column(String(20))     # DART 기업 코드
    is_listed = Column(Boolean, default=False)  # 상장 여부
    stock_code = Column(String(20))         # 종목 코드
    therapeutic_areas = Column(ARRAY(String))   # 주력 치료 영역
    key_cpc_codes = Column(ARRAY(String))       # 핵심 CPC 분류
    clinical_pipeline = Column(Boolean, default=False)  # 임상 파이프라인 여부
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class PatentCliffScore(Base):
    """치료 영역별 Patent Cliff 점수."""
    __tablename__ = "patent_cliff_scores"

    score_id = Column(String(50), primary_key=True)
    therapeutic_area = Column(String(100), nullable=False)
    year = Column(Integer, nullable=False)
    cliff_score = Column(Float, nullable=False)      # Patent Cliff Score
    patent_count = Column(Integer, default=0)        # 만료 특허 수
    total_revenue_usd_bn = Column(Float, default=0)  # 총 관련 매출 (십억 달러)
    top_drug_id = Column(String(50), ForeignKey("patents.patent_id"), nullable=True)
    top_patent = relationship("Patent", back_populates="cliff_scores")
    calculated_at = Column(DateTime, default=datetime.utcnow)


class ImprovementPatent(Base):
    """개량 특허 후보 (기본 특허 → 개량 특허 관계)."""
    __tablename__ = "improvement_patents"

    id = Column(Integer, primary_key=True, autoincrement=True)
    base_patent_id = Column(String(30), ForeignKey("patents.patent_id"))
    improvement_patent_id = Column(String(30), ForeignKey("patents.patent_id"))
    citation_score = Column(Float, default=0)   # 인용 가중치 (0.40)
    cpc_score = Column(Float, default=0)        # CPC 유사도 (0.35)
    nlp_score = Column(Float, default=0)        # NLP 유사도 (0.25)
    composite_score = Column(Float, default=0)  # 종합 점수
    assignee_country = Column(String(10))
    created_at = Column(DateTime, default=datetime.utcnow)


class CompanyPatentMatch(Base):
    """국내 기업-개량특허 매칭 결과."""
    __tablename__ = "company_patent_matches"

    id = Column(Integer, primary_key=True, autoincrement=True)
    company_id = Column(String(50), ForeignKey("companies.company_id"))
    patent_id = Column(String(30), ForeignKey("patents.patent_id"))
    base_patent_id = Column(String(30))
    therapeutic_area = Column(String(100))
    cliff_score = Column(Float)
    match_score = Column(Float)             # 기업-특허 매칭 점수
    created_at = Column(DateTime, default=datetime.utcnow)


class DrugTarget(Base):
    """ChEMBL 약물 MOA/타겟 정보 캐시.

    expand_by_moa() (Filter B) 에서 동일 타겟/MOA 계열 약물 탐지에 사용.
    ChEMBL API 조회 결과를 캐싱하여 반복 호출 비용 제거.
    """
    __tablename__ = "drug_targets"

    # 정규화된 약물명을 PK로 사용 (소문자, 공백 제거)
    drug_name           = Column(String(255), primary_key=True)
    chembl_id           = Column(String(20), index=True)     # 예: CHEMBL1201572
    mechanism_of_action = Column(Text)                        # 예: "Tumor necrosis factor inhibitor"
    target_chembl_id    = Column(String(20), index=True)     # 타겟 단백질 ChEMBL ID
    target_name         = Column(Text)                        # 예: "Tumor necrosis factor"
    drug_type           = Column(String(50))                  # Small molecule / Antibody / Protein 등
    max_phase           = Column(Integer)                     # 4=Approved, 3=Ph3, 2=Ph2, 1=Ph1
    atc_code            = Column(String(20))                  # ATC 분류 코드 (예: L04AB04)
    updated_at          = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ClinicalTrial(Base):
    """ClinicalTrials.gov 임상시험 정보.

    Stage 3 상업성 평가의 '임상 단계 점수' 산출에 사용.
    기업-임상시험 매핑으로 파이프라인 현황 파악.
    """
    __tablename__ = "clinical_trials"

    nct_id              = Column(String(20), primary_key=True)  # 예: NCT01234567
    brief_title         = Column(Text)
    phase               = Column(String(20))          # Phase 1 / Phase 2 / Phase 3 / N/A
    overall_status      = Column(String(50))          # Recruiting / Completed / Active 등
    study_type          = Column(String(50))          # Interventional / Observational
    # 주요 개입 (약물명)
    intervention_name   = Column(Text)
    intervention_type   = Column(String(50))          # Drug / Biological / Device 등
    # 적응증
    condition           = Column(Text)
    # 스폰서/기업 연결
    sponsor             = Column(String(300))
    company_id          = Column(String(50), ForeignKey("companies.company_id"), nullable=True)
    # 날짜
    start_date          = Column(Date, nullable=True)
    completion_date     = Column(Date, nullable=True)
    primary_completion_date = Column(Date, nullable=True)
    # 메타
    enrollment          = Column(Integer)
    created_at          = Column(DateTime, default=datetime.utcnow)
    updated_at          = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class LicensingOpportunity(Base):
    """Stage 4 최종 기회 분석 결과.

    find_opportunities.py 및 API가 생성·조회하는 핵심 출력 테이블.
    """
    __tablename__ = "licensing_opportunities"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    cliff_patent_id     = Column(String(30), ForeignKey("patents.patent_id"), nullable=False)
    candidate_patent_id = Column(String(30), ForeignKey("patents.patent_id"), nullable=False)
    candidate_company_id = Column(String(50), ForeignKey("companies.company_id"), nullable=True)

    # 기회 유형
    opportunity_type    = Column(String(20), nullable=False)
    # "lifecycle_ext" : ① Lifecycle Extension (Filter D)
    # "substitute"    : ③ Substitute Licensing (Filter A/B/C)

    # 점수
    technical_score     = Column(Float)
    commercial_score    = Column(Float)
    strategic_score     = Column(Float)
    final_score         = Column(Float)

    # 재무 데이터 보강 결과
    market_cap_usd_m    = Column(Float, nullable=True)    # None = 데이터 미확보
    valuation_source    = Column(String(20))
    # "yfinance" / "manual_csv" / "proxy"

    # 딜 정보
    deal_type           = Column(String(20))              # "MA" / "licensing" / "co-development"
    estimated_value_usd_m = Column(Float)
    evergreen_patterns  = Column(ARRAY(String))
    recommendation      = Column(Text)

    # 순위 (cliff patent 기준)
    rank                = Column(Integer)

    created_at          = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        # cliff patent + candidate patent 조합은 유니크
        UniqueConstraint("cliff_patent_id", "candidate_patent_id"),
    )
