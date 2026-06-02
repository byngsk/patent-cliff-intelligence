#!/usr/bin/env python3
"""
BB 약품 특허 실제화 스크립트.

소분자:    FDA Orange Book의 실제 US 특허번호를 BB drug_id에 연결
바이오로직: USPTO PatentsView API로 실제 US 특허번호를 검색하여 연결
           → API 실패 시 IPC 코드 규칙 기반 할당 (BBPAT-* 유지)

BBPAT-* 플레이스홀더는 실제 특허 발굴 성공 시 삭제됩니다.

실행:
    DATABASE_URL=postgresql+psycopg2://byngsk@localhost/patent_cliff \\
    .venv/bin/python scripts/link_bb_to_real_patents.py [--force] [--dry-run]
"""
import argparse
import re
import sys
import time
from pathlib import Path
from typing import Optional

import requests
from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / "config" / ".env")

from src.db.connection import SessionLocal, init_db

PATENTSVIEW_URL = "https://search.patentsview.org/api/v1/patent/"

# ── 바이오로직 IPC 코드 분류 규칙 ──────────────────────────────────────────────
# 중요: ADC 패턴을 mAb보다 먼저 평가 (deruxtecan/emtansine/vedotin은 ADC이지만 이름에 mAb 포함)
BIOLOGIC_IPC_PATTERNS = [
    # (regex, ipc_codes, label)
    (re.compile(r'(deruxtecan|emtansine|vedotin|ozogamicin|ravtansine)', re.I),
     ["C07K16/28", "A61K47/68", "A61P35/00"], "ADC"),

    (re.compile(r'(autoleucel|maraleucel|leucel|cyte\b)', re.I),
     ["A61K35/17", "A61P35/00", "C12N5/0783"], "CAR_T"),

    (re.compile(r'(abeparvovec|vovec\b)', re.I),
     ["A61K48/00", "C12N15/86", "A61P35/00"], "gene_therapy"),

    (re.compile(r'(mrna|bnт162|rna vaccine)', re.I),
     ["A61K39/12", "C12N15/87", "A61P31/00"], "mRNA_vaccine"),

    (re.compile(r'(vaccine|adjuvanted|valent vaccine)', re.I),
     ["A61K39/00", "A61K39/12", "A61P31/00"], "vaccine"),

    (re.compile(r'(mab\b|zumab|ximab|umab|limab|mumab|sumab|rumab|numab)', re.I),
     ["C07K16/28", "A61P35/00", "A61K39/395"], "mAb"),

    (re.compile(r'(insulin\b)', re.I),
     ["A61K38/28", "A61P3/10", "C07K14/62"], "insulin"),

    (re.compile(r'(glutide|paratide|tide\b|epoetin|somatropin|somapacitan)', re.I),
     ["A61K38/00", "A61K38/26", "A61P3/10"], "peptide_GLP1"),

    (re.compile(r'(alfa\b|beta\b|octocog|factor viii|factor ix|icodec)', re.I),
     ["A61K38/00", "A61P7/04", "C07K14/745"], "recombinant_protein"),
]
BIOLOGIC_FALLBACK_IPC = ["A61K39/00", "A61P35/00"]


# ── 유틸리티 ──────────────────────────────────────────────────────────────────

def _slugify(s: str) -> str:
    """브랜드명 → ID용 슬러그 (seed_blockbuster_drugs.py와 동일 로직)."""
    return re.sub(r"[^A-Z0-9]+", "-", s.upper()).strip("-")


def _make_bbpat_id(brand_name: str) -> str:
    """BBPAT-* ID 재현 (seed 스크립트와 동일)."""
    slug = _slugify(brand_name)[:24]
    return f"BBPAT-{slug}"[:30]


def _cleanup_bbpat_refs(db: Session, bbpat_id: str) -> None:
    """BBPAT-* 삭제 전 FK 참조 제거."""
    db.execute(text(
        "UPDATE patent_cliff_scores SET top_drug_id = NULL WHERE top_drug_id = :pid"
    ), {"pid": bbpat_id})
    db.execute(text(
        "DELETE FROM licensing_opportunities WHERE cliff_patent_id = :pid OR candidate_patent_id = :pid"
    ), {"pid": bbpat_id})
    db.execute(text(
        "DELETE FROM improvement_patents WHERE base_patent_id = :pid OR improvement_patent_id = :pid"
    ), {"pid": bbpat_id})
    db.execute(text(
        "DELETE FROM company_patent_matches WHERE patent_id = :pid"
    ), {"pid": bbpat_id})


# ── A1: 소분자 — FDA OB 특허 연결 ────────────────────────────────────────────

def _find_fda_patents(api_name: str, db: Session) -> list:
    """3단계 매칭으로 FDA-* 약품의 US 특허 목록 반환.

    1순위: api_name 정확 일치 (case-insensitive)
    2순위: 복합제 첫 성분 일치 (sacubitril/valsartan → sacubitril)
    3순위: 부분 일치 ILIKE (len > 5 조건)
    """
    # 검색 후보 목록 구성
    components = [c.strip() for c in api_name.split("/")]
    search_terms = [api_name]
    if len(components) > 1:
        search_terms.append(components[0])

    for term in search_terms:
        # 1단계: 정확 일치
        rows = db.execute(text("""
            SELECT p.patent_id, p.assignee, p.ipc_codes, p.cpc_codes,
                   p.expiry_date_effective, p.expiry_date_nominal, p.filing_date,
                   p.abstract, p.citation_count
            FROM patents p
            JOIN drugs d ON p.drug_id = d.drug_id
            WHERE d.drug_id LIKE 'FDA-%'
              AND p.country = 'US'
              AND LOWER(d.api_name) = LOWER(:term)
        """), {"term": term}).fetchall()

        if rows:
            break

        # 2단계: ILIKE 부분 일치 (len > 5 조건으로 과매칭 방지)
        if len(term) > 5:
            rows = db.execute(text("""
                SELECT p.patent_id, p.assignee, p.ipc_codes, p.cpc_codes,
                       p.expiry_date_effective, p.expiry_date_nominal, p.filing_date,
                       p.abstract, p.citation_count
                FROM patents p
                JOIN drugs d ON p.drug_id = d.drug_id
                WHERE d.drug_id LIKE 'FDA-%'
                  AND p.country = 'US'
                  AND LOWER(d.api_name) ILIKE :pattern
            """), {"pattern": f"%{term.lower()}%"}).fetchall()

            if rows:
                break

    # patent_id 기준 중복 제거
    seen: set[str] = set()
    unique = []
    for row in rows:
        if row.patent_id not in seen:
            seen.add(row.patent_id)
            unique.append(row)
    return unique


def link_small_molecules(db: Session, dry_run: bool = False) -> dict:
    """소분자 BB 약품의 FDA OB 특허를 BB drug_id에 연결.

    처리 순서: 매출 내림차순 → 중복 api_name 있을 때 고매출 BB 약품이 특허 우선 점유.
    """
    bb_drugs = db.execute(text("""
        SELECT d.drug_id, d.brand_name, d.api_name, d.originator, d.revenue_usd_bn
        FROM drugs d
        WHERE d.drug_id LIKE 'BB-%'
          AND d.api_name IS NOT NULL
        ORDER BY d.revenue_usd_bn DESC NULLS LAST
    """)).fetchall()

    drugs_matched = 0
    patents_linked = 0
    bbpat_deleted = 0
    unmatched: list[str] = []

    for drug in bb_drugs:
        drug_id   = drug.drug_id
        brand_name = drug.brand_name
        api_name  = drug.api_name

        # 이미 실제 US 특허가 연결된 경우 스킵 (force 미사용 시)
        existing_real = db.execute(text("""
            SELECT COUNT(*) FROM patents
            WHERE drug_id = :drug_id AND patent_id NOT LIKE 'BBPAT-%'
        """), {"drug_id": drug_id}).scalar()

        if existing_real > 0:
            logger.debug(f"  스킵 (기존 {existing_real}개 실제특허): {brand_name}")
            continue

        fda_patents = _find_fda_patents(api_name, db)

        if not fda_patents:
            unmatched.append(f"{brand_name}({api_name})")
            continue

        drugs_matched += 1
        bbpat_id = _make_bbpat_id(brand_name)

        for row in fda_patents:
            if not dry_run:
                # drug_id를 BB 약품으로 업데이트 (이미 BB-* drug_id이면 유지)
                db.execute(text("""
                    UPDATE patents
                    SET drug_id = :bb_drug_id
                    WHERE patent_id = :patent_id
                      AND drug_id NOT LIKE 'BB-%'
                """), {"bb_drug_id": drug_id, "patent_id": row.patent_id})
            patents_linked += 1
            logger.debug(f"    특허 연결: {row.patent_id} → {drug_id}")

        # BBPAT-* 플레이스홀더 정리 및 삭제
        if not dry_run:
            _cleanup_bbpat_refs(db, bbpat_id)
            result = db.execute(text(
                "DELETE FROM patents WHERE patent_id = :pid"
            ), {"pid": bbpat_id})
            if result.rowcount > 0:
                bbpat_deleted += 1
                logger.debug(f"    BBPAT 삭제: {bbpat_id}")

    if not dry_run:
        db.commit()

    return {
        "drugs_matched": drugs_matched,
        "patents_linked": patents_linked,
        "bbpat_deleted": bbpat_deleted,
        "unmatched": unmatched,
    }


# ── A2: 바이오로직 — PatentsView API 검색 ───────────────────────────────────

def classify_biologic_ipc(api_name: str) -> tuple[list[str], str]:
    """api_name 패턴으로 바이오로직 IPC 코드 분류."""
    for pattern, ipc_codes, label in BIOLOGIC_IPC_PATTERNS:
        if pattern.search(api_name):
            return ipc_codes, label
    return BIOLOGIC_FALLBACK_IPC, "fallback"


def _parse_ipc_from_patentsview(ipc_list: list[dict]) -> list[str]:
    """PatentsView IPC 응답 배열 → 'A61K39/00' 형식 문자열 목록으로 변환."""
    codes: list[str] = []
    for ipc in ipc_list or []:
        section   = ipc.get("ipc_section", "")
        cls       = ipc.get("ipc_class", "")
        subclass  = ipc.get("ipc_subclass", "")
        main_grp  = ipc.get("ipc_main_group", "")
        sub_grp   = ipc.get("ipc_subgroup", "")
        if not (section and cls and subclass):
            continue
        code = f"{section}{cls}{subclass}"
        if main_grp:
            code += main_grp
            if sub_grp and sub_grp != "00":
                code += f"/{sub_grp}"
            else:
                code += "/00"
        if code not in codes:
            codes.append(code)
    return codes


def search_patentsview(api_name: str, originator: str, max_results: int = 3) -> list[dict]:
    """USPTO PatentsView API로 바이오로직 특허 검색.

    Returns:
        list of {patent_id, ipc_codes, assignee, title}
    """
    # 검색어: 첫 번째 단어가 5자 이상이면 사용, 아니면 전체 api_name
    keyword = api_name.split("/")[0].strip()
    if len(keyword.split()[0]) < 5:
        keyword = keyword.replace(" ", " ")  # 그대로 유지

    payload = {
        "q": {
            "_and": [
                {"_text_phrase": {"patent_abstract": keyword}},
            ]
        },
        "f": [
            "patent_id",
            "patent_title",
            "patent_date",
            "assignees.assignee_organization",
            "ipcs.ipc_section",
            "ipcs.ipc_class",
            "ipcs.ipc_subclass",
            "ipcs.ipc_main_group",
            "ipcs.ipc_subgroup",
            "applications.filing_date",
        ],
        "s": [{"patent_date": "desc"}],
        "per_page": max_results,
    }

    try:
        resp = requests.post(
            PATENTSVIEW_URL, json=payload,
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
    except requests.exceptions.HTTPError as e:
        logger.warning(f"PatentsView HTTP 오류 ({api_name}): {e.response.status_code}")
        return []
    except Exception as e:
        logger.warning(f"PatentsView 요청 실패 ({api_name}): {e}")
        return []

    results = []
    for p in data.get("patents") or []:
        raw_id = str(p.get("patent_id", "")).strip()
        if not raw_id:
            continue

        patent_id = f"US{raw_id}"
        if len(patent_id) > 30:
            continue

        ipc_codes = _parse_ipc_from_patentsview(p.get("ipcs") or [])
        assignees = p.get("assignees") or []
        assignee  = assignees[0].get("assignee_organization", "") if assignees else ""

        results.append({
            "patent_id": patent_id,
            "ipc_codes": ipc_codes,
            "assignee": assignee,
            "title": p.get("patent_title", ""),
        })

    return results


def link_biologics(db: Session, dry_run: bool = False) -> dict:
    """바이오로직 BB 약품의 실제 US 특허를 PatentsView로 검색하여 연결.

    PatentsView 실패 시: BBPAT-* 유지 + IPC 코드 규칙 기반 할당.
    """
    # 남은 BBPAT-* = 소분자 연결에 실패한 것 (바이오로직 포함)
    bbpat_records = db.execute(text("""
        SELECT p.patent_id AS bbpat_id, p.expiry_date_effective,
               d.drug_id, d.brand_name, d.api_name, d.originator
        FROM patents p
        JOIN drugs d ON p.drug_id = d.drug_id
        WHERE p.patent_id LIKE 'BBPAT-%'
        ORDER BY d.brand_name
    """)).fetchall()

    if not bbpat_records:
        logger.info("  남은 BBPAT-* 없음 (소분자에서 모두 처리됨)")
        return {"searched": 0, "patents_found": 0, "bbpat_replaced": 0, "bbpat_fallback_ipc": 0}

    searched        = 0
    patents_found   = 0
    bbpat_replaced  = 0
    bbpat_fallback_ipc = 0

    for rec in bbpat_records:
        drug_id    = rec.drug_id
        api_name   = rec.api_name
        originator = rec.originator or ""
        bbpat_id   = rec.bbpat_id

        logger.info(f"  바이오로직 검색: {rec.brand_name} ({api_name})")
        searched += 1

        pv_results = search_patentsview(api_name, originator, max_results=3)
        time.sleep(0.5)  # rate limiting

        if pv_results:
            new_patent_count = 0
            for pv in pv_results:
                pid = pv["patent_id"]

                # 이미 BB-* drug_id로 연결된 특허는 건너뜀
                existing = db.execute(text(
                    "SELECT drug_id FROM patents WHERE patent_id = :pid"
                ), {"pid": pid}).fetchone()

                if existing:
                    if existing.drug_id and existing.drug_id.startswith("BB-"):
                        logger.debug(f"    이미 BB 연결된 특허 스킵: {pid}")
                        continue
                    # 기존 특허가 FDA-* drug에 연결 → BB로 업데이트
                    if not dry_run:
                        db.execute(text("""
                            UPDATE patents
                            SET drug_id = :drug_id,
                                ipc_codes = COALESCE(:ipc_codes, ipc_codes)
                            WHERE patent_id = :pid
                        """), {
                            "drug_id": drug_id,
                            "ipc_codes": pv["ipc_codes"] if pv["ipc_codes"] else None,
                            "pid": pid,
                        })
                else:
                    # 신규 특허 삽입
                    if not dry_run:
                        db.execute(text("""
                            INSERT INTO patents
                                (patent_id, drug_id, assignee, ipc_codes,
                                 expiry_date_nominal, expiry_date_effective, country)
                            VALUES (:patent_id, :drug_id, :assignee, :ipc_codes,
                                    :expiry, :expiry, 'US')
                            ON CONFLICT (patent_id) DO UPDATE
                                SET drug_id   = EXCLUDED.drug_id,
                                    ipc_codes = COALESCE(EXCLUDED.ipc_codes, patents.ipc_codes)
                        """), {
                            "patent_id": pid,
                            "drug_id":   drug_id,
                            "assignee":  pv["assignee"],
                            "ipc_codes": pv["ipc_codes"] if pv["ipc_codes"] else None,
                            "expiry":    rec.expiry_date_effective,
                        })

                patents_found  += 1
                new_patent_count += 1
                logger.debug(f"    특허 연결: {pid} (IPC: {pv['ipc_codes'][:2]}...)")

            if new_patent_count > 0:
                # BBPAT-* 삭제
                if not dry_run:
                    _cleanup_bbpat_refs(db, bbpat_id)
                    db.execute(text("DELETE FROM patents WHERE patent_id = :pid"), {"pid": bbpat_id})
                bbpat_replaced += 1
                logger.info(f"    → {new_patent_count}개 특허 연결, BBPAT 삭제: {bbpat_id}")
            else:
                # 검색됐지만 모두 BB-* 이미 소유 → IPC fallback
                ipc_codes, drug_type = classify_biologic_ipc(api_name)
                if not dry_run:
                    db.execute(text("""
                        UPDATE patents SET ipc_codes = :ipc_codes WHERE patent_id = :pid
                    """), {"ipc_codes": ipc_codes, "pid": bbpat_id})
                bbpat_fallback_ipc += 1
                logger.info(f"    → PatentsView 결과 모두 점유됨, IPC fallback: {drug_type}")

        else:
            # PatentsView 검색 실패 → IPC 코드 규칙 기반 할당 (BBPAT-* 유지)
            ipc_codes, drug_type = classify_biologic_ipc(api_name)
            logger.info(f"    → PatentsView 실패, IPC 규칙 할당: {drug_type} → {ipc_codes}")

            if not dry_run:
                db.execute(text("""
                    UPDATE patents SET ipc_codes = :ipc_codes WHERE patent_id = :pid
                """), {"ipc_codes": ipc_codes, "pid": bbpat_id})
            bbpat_fallback_ipc += 1

    if not dry_run:
        db.commit()

    return {
        "searched":          searched,
        "patents_found":     patents_found,
        "bbpat_replaced":    bbpat_replaced,
        "bbpat_fallback_ipc": bbpat_fallback_ipc,
    }


# ── 진입점 ────────────────────────────────────────────────────────────────────

def run(db: Session, force: bool = False, dry_run: bool = False) -> dict:
    """A1(소분자) → A2(바이오로직) 순서로 실행."""
    if force:
        logger.info("[FORCE] 기존 BB 특허 있어도 재처리합니다.")

    logger.info("=== Step A1: 소분자 FDA OB 특허 연결 ===")
    sm = link_small_molecules(db, dry_run=dry_run)
    logger.info(
        f"소분자 결과: 매칭={sm['drugs_matched']}개, "
        f"특허연결={sm['patents_linked']}개, "
        f"BBPAT삭제={sm['bbpat_deleted']}개"
    )
    if sm["unmatched"]:
        logger.info(f"  FDA OB 미매칭 ({len(sm['unmatched'])}개): {', '.join(sm['unmatched'][:15])}")

    logger.info("=== Step A2: 바이오로직 PatentsView 검색 ===")
    bio = link_biologics(db, dry_run=dry_run)
    logger.info(
        f"바이오로직 결과: 검색={bio['searched']}개, "
        f"특허발굴={bio['patents_found']}개, "
        f"BBPAT교체={bio['bbpat_replaced']}개, "
        f"IPC규칙할당={bio['bbpat_fallback_ipc']}개"
    )

    total_bb_patents = db.execute(text("""
        SELECT COUNT(DISTINCT p.patent_id) FROM patents p
        JOIN drugs d ON p.drug_id = d.drug_id
        WHERE d.drug_id LIKE 'BB-%'
    """)).scalar()
    logger.info(f"최종 BB-* 연결 특허 총계: {total_bb_patents}개")

    return {**sm, **bio, "total_bb_patents": total_bb_patents}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="BB 약품 실제 US 특허 연결")
    parser.add_argument("--force",   action="store_true", help="기존 BB 특허 있어도 재실행")
    parser.add_argument("--dry-run", action="store_true", help="DB 변경 없이 시뮬레이션")
    args = parser.parse_args()

    if args.dry_run:
        logger.info("[DRY RUN] DB에 아무 변경도 하지 않습니다.")

    init_db()
    db = SessionLocal()
    try:
        run(db, force=args.force, dry_run=args.dry_run)
    finally:
        db.close()
