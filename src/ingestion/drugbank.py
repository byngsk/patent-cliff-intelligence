"""DrugBank 데이터 파싱 모듈.

DrugBank Open Data XML 파일에서 약물-유효성분-치료영역 매핑 정보를 파싱한다.
다운로드: https://go.drugbank.com/releases/latest#open-data (오픈 라이선스)
"""
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional
from loguru import logger
from sqlalchemy.orm import Session
from ..db.models import Drug

DRUGBANK_NS = {"db": "http://www.drugbank.ca"}


def parse_drugbank_xml(xml_path: Path) -> list[dict]:
    """DrugBank XML에서 의약품 정보를 파싱한다."""
    logger.info(f"Parsing DrugBank XML: {xml_path}")
    drugs = []

    # 대용량 XML을 위해 iterparse 사용
    context = ET.iterparse(str(xml_path), events=("start", "end"))
    current_drug = {}

    for event, elem in context:
        if event == "start" and elem.tag == "{http://www.drugbank.ca}drug":
            current_drug = {}

        elif event == "end":
            tag = elem.tag.replace("{http://www.drugbank.ca}", "")

            if tag == "drugbank-id" and elem.get("primary") == "true":
                current_drug["drug_id"] = elem.text

            elif tag == "name" and "drug_id" in current_drug and "brand_name" not in current_drug:
                current_drug["brand_name"] = elem.text

            elif tag == "cas-number":
                current_drug["cas_number"] = elem.text

            elif tag == "indication":
                current_drug["indication"] = elem.text or ""

            elif tag == "groups":
                groups = [g.text for g in elem.findall("{http://www.drugbank.ca}group") if g.text]
                current_drug["groups"] = groups

            elif tag == "drug" and current_drug.get("drug_id"):
                # 치료 영역 추출 (indication 텍스트에서)
                current_drug["therapeutic_area"] = _extract_therapeutic_area(
                    current_drug.get("indication", "")
                )
                if "approved" in current_drug.get("groups", []):
                    drugs.append(current_drug.copy())
                current_drug = {}

            elem.clear()  # 메모리 절약

    logger.info(f"Parsed {len(drugs)} approved drugs from DrugBank")
    return drugs


def _extract_therapeutic_area(indication: str) -> str:
    """indication 텍스트에서 치료 영역을 분류한다."""
    indication_lower = indication.lower()

    mapping = {
        "oncology": ["cancer", "tumor", "carcinoma", "leukemia", "lymphoma", "melanoma"],
        "cardiovascular": ["cardiovascular", "heart failure", "hypertension", "atrial fibrillation",
                          "coronary", "cholesterol", "anticoagulant", "antiplatelet"],
        "immunology": ["autoimmune", "rheumatoid arthritis", "inflammatory", "psoriasis",
                       "crohn", "ulcerative colitis", "lupus"],
        "neuroscience": ["alzheimer", "parkinson", "epilepsy", "depression", "schizophrenia",
                         "multiple sclerosis", "migraine", "neuropathy"],
        "metabolic": ["diabetes", "obesity", "metabolic", "thyroid", "insulin"],
        "infectious disease": ["infection", "bacterial", "viral", "hiv", "hepatitis",
                               "fungal", "antibiotic", "antiviral"],
        "respiratory": ["asthma", "copd", "pulmonary", "respiratory", "lung"],
        "rare disease": ["orphan", "rare disease", "genetic disorder"],
    }

    for area, keywords in mapping.items():
        if any(kw in indication_lower for kw in keywords):
            return area

    return "other"


def load_to_db(db: Session, drugs_data: list[dict]) -> int:
    """DrugBank 데이터를 DB에 upsert한다."""
    count = 0
    for item in drugs_data:
        drug_id = f"DB-{item['drug_id']}"
        existing = db.get(Drug, drug_id)
        drug = existing or Drug(drug_id=drug_id)

        drug.brand_name = item.get("brand_name", "")
        drug.therapeutic_area = item.get("therapeutic_area", "other")

        if not existing:
            db.add(drug)
        count += 1

    db.commit()
    logger.info(f"DrugBank: upserted {count} drugs")
    return count


def run(db: Session, xml_path: Path) -> int:
    """DrugBank 파이프라인 실행."""
    if not xml_path.exists():
        logger.warning(f"DrugBank XML not found at {xml_path}. Skipping.")
        logger.info("Download from: https://go.drugbank.com/releases/latest#open-data")
        return 0

    drugs_data = parse_drugbank_xml(xml_path)
    return load_to_db(db, drugs_data)
