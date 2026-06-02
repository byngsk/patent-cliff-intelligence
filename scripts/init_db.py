"""데이터베이스 초기화 스크립트."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv
# config/.env(실제 키) → 루트 .env(템플릿) 순서로 로드
_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(_ROOT / "config" / ".env")   # 실제 키 우선
load_dotenv(_ROOT / ".env")              # 템플릿 fallback (override=False)

# 모든 모델을 import해야 Base.metadata에 등록된다
import src.db.models  # noqa: F401  (DrugTarget, ClinicalTrial, LicensingOpportunity 포함)
from src.db.connection import init_db

TABLES = [
    "drugs",
    "patents",
    "companies",
    "patent_cliff_scores",
    "improvement_patents",
    "company_patent_matches",
    "drug_targets",           # ChEMBL MOA/타겟 캐시 (신규)
    "clinical_trials",        # ClinicalTrials.gov 파이프라인 (신규)
    "licensing_opportunities", # Stage 4 최종 기회 분석 결과 (신규)
]

if __name__ == "__main__":
    print("Initializing database...")
    init_db()
    print("Database initialized successfully.")
    print(f"Tables: {', '.join(TABLES)}")
