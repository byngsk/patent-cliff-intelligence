"""FDA Orange Book 데이터 수집 모듈.

FDA Orange Book에서 의약품-특허-만료일 매핑 데이터를 다운로드하고 DB에 적재한다.
공개 CSV: https://www.fda.gov/media/76860/download
"""
import io
import hashlib
from datetime import date, datetime
from pathlib import Path
from typing import Optional

import httpx
import pandas as pd
from loguru import logger
from sqlalchemy.orm import Session
from tenacity import retry, stop_after_attempt, wait_exponential

from ..db.models import Drug, Patent

FDA_ORANGE_BOOK_URL = "https://www.fda.gov/media/76860/download"
# Alternative mirror endpoint (products, patents, exclusivity are separate files)
FDA_OB_BASE = "https://www.fda.gov/media"
FDA_PRODUCTS_URL = "https://www.fda.gov/media/76860/download"   # products.txt in zip
FDA_PATENTS_URL = "https://www.fda.gov/media/76860/download"    # patent.txt in zip


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
def download_orange_book(data_dir: Path) -> Path:
    """FDA Orange Book ZIP 파일을 다운로드한다."""
    import zipfile

    out_path = data_dir / "orange_book.zip"
    if out_path.exists():
        logger.info("Orange Book already downloaded, using cached file")
        return out_path

    logger.info("Downloading FDA Orange Book...")
    with httpx.Client(follow_redirects=True, timeout=120) as client:
        response = client.get(FDA_ORANGE_BOOK_URL)
        response.raise_for_status()
        out_path.write_bytes(response.content)
    logger.info(f"Downloaded {len(response.content) / 1024:.1f} KB to {out_path}")
    return out_path


def parse_orange_book(zip_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """ZIP에서 products.txt와 patent.txt를 파싱한다."""
    import zipfile

    with zipfile.ZipFile(zip_path, "r") as zf:
        files = zf.namelist()
        logger.debug(f"Files in ZIP: {files}")

        # products.txt - 의약품 기본 정보
        product_file = next((f for f in files if "product" in f.lower()), None)
        patent_file = next((f for f in files if "patent" in f.lower()), None)

        if not product_file or not patent_file:
            raise ValueError(f"Expected product/patent files in ZIP, got: {files}")

        products_df = pd.read_csv(
            io.BytesIO(zf.read(product_file)),
            sep="~",
            encoding="latin-1",
            dtype=str,
            on_bad_lines="skip",
        )
        patents_df = pd.read_csv(
            io.BytesIO(zf.read(patent_file)),
            sep="~",
            encoding="latin-1",
            dtype=str,
            on_bad_lines="skip",
        )

    logger.info(f"Parsed {len(products_df)} products, {len(patents_df)} patent records")
    return products_df, patents_df


def _parse_date(val: Optional[str]) -> Optional[date]:
    if not val or pd.isna(val):
        return None
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%m/%d/%Y", "%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(str(val).strip(), fmt).date()
        except ValueError:
            continue
    return None


def _make_drug_id(appl_no: str, product_no: str) -> str:
    return f"FDA-{appl_no.strip()}-{product_no.strip()}"


def _make_patent_id(patent_no: str) -> str:
    pn = str(patent_no).strip().replace(",", "").replace(" ", "")
    if not pn.startswith("US"):
        pn = f"US{pn}"
    return pn


def load_to_db(db: Session, products_df: pd.DataFrame, patents_df: pd.DataFrame) -> dict:
    """파싱된 데이터를 DB에 upsert한다 (ON CONFLICT DO UPDATE 방식)."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from src.db.models import Drug as DrugModel, Patent as PatentModel

    stats = {"drugs_upserted": 0, "patents_upserted": 0}

    # Normalize columns
    products_df.columns = [c.strip().lower().replace(" ", "_") for c in products_df.columns]
    patents_df.columns = [c.strip().lower().replace(" ", "_") for c in patents_df.columns]

    logger.debug(f"Products columns: {list(products_df.columns)}")
    logger.debug(f"Patents columns: {list(patents_df.columns)}")

    # Upsert drugs (배치)
    drug_records = []
    for _, row in products_df.iterrows():
        appl_no = str(row.get("appl_no", "")).strip()
        product_no = str(row.get("product_no", "0")).strip()
        if not appl_no:
            continue
        drug_records.append({
            "drug_id": _make_drug_id(appl_no, product_no),
            "brand_name": (str(row.get("trade_name", "")).strip() or
                           str(row.get("tradename", "")).strip() or "UNKNOWN")[:500],
            "api_name": str(row.get("ingredient", "")).strip() or None,
            "originator": str(row.get("applicant_full_name", row.get("applicant", ""))).strip()[:500] or None,
            "approval_date": _parse_date(row.get("approval_date")),
            "nda_number": appl_no[:20],
        })

    if drug_records:
        for i in range(0, len(drug_records), 500):
            batch = drug_records[i:i+500]
            stmt = pg_insert(DrugModel).values(batch)
            stmt = stmt.on_conflict_do_update(
                index_elements=["drug_id"],
                set_={
                    "brand_name": stmt.excluded.brand_name,
                    "api_name": stmt.excluded.api_name,
                    "originator": stmt.excluded.originator,
                },
            )
            db.execute(stmt)
            db.commit()
        stats["drugs_upserted"] = len(drug_records)
        logger.info(f"Drugs upserted: {len(drug_records)}")

    # Build valid drug_id set for FK check
    valid_drug_ids = {r["drug_id"] for r in drug_records}

    # Upsert patents (배치, 중복 patent_id는 첫 번째 연결 유지)
    seen_patents: dict = {}
    for _, row in patents_df.iterrows():
        appl_no = str(row.get("appl_no", "")).strip()
        product_no = str(row.get("product_no", "0")).strip()
        patent_no = str(row.get("patent_no", "")).strip()
        if not patent_no or not appl_no:
            continue

        patent_id = _make_patent_id(patent_no)
        if patent_id in seen_patents:
            continue  # 같은 특허번호는 첫 번째 의약품 연결만 유지

        drug_id = _make_drug_id(appl_no, product_no)
        expiry_str = row.get("patent_expire_date_text") or row.get("expiration_date")

        seen_patents[patent_id] = {
            "patent_id": patent_id,
            "drug_id": drug_id if drug_id in valid_drug_ids else None,
            "expiry_date_effective": _parse_date(expiry_str),
            "expiry_date_nominal": _parse_date(expiry_str),
            "country": "US",
            "pte_days": 0,
            "pta_days": 0,
            "citation_count": 0,
            "is_improvement": False,
        }

    patent_records = list(seen_patents.values())
    if patent_records:
        for i in range(0, len(patent_records), 500):
            batch = patent_records[i:i+500]
            stmt = pg_insert(PatentModel).values(batch)
            stmt = stmt.on_conflict_do_update(
                index_elements=["patent_id"],
                set_={
                    "expiry_date_effective": stmt.excluded.expiry_date_effective,
                    "expiry_date_nominal": stmt.excluded.expiry_date_nominal,
                },
            )
            db.execute(stmt)
            db.commit()
        stats["patents_upserted"] = len(patent_records)
        logger.info(f"Patents upserted: {len(patent_records)}")

    logger.info(f"DB load complete: {stats}")
    return stats


def run(db: Session, data_dir: Path, force_download: bool = False) -> dict:
    """FDA Orange Book 전체 파이프라인 실행."""
    data_dir.mkdir(parents=True, exist_ok=True)

    if force_download:
        zip_path = data_dir / "orange_book.zip"
        if zip_path.exists():
            zip_path.unlink()

    zip_path = download_orange_book(data_dir)
    products_df, patents_df = parse_orange_book(zip_path)
    return load_to_db(db, products_df, patents_df)
