#!/usr/bin/env python3
"""
KR 특허 기회 발굴 파이프라인.

BB-* 약품에 연결된 cliff 특허의 IPC 코드로 KIPRIS를 검색하여
관련 한국 특허를 수집하고, technical_scorer로 기술 점수를 산출합니다.

결과는 improvement_patents + licensing_opportunities 테이블에 저장됩니다.

실행:
    DATABASE_URL=postgresql+psycopg2://byngsk@localhost/patent_cliff \\
    KIPRIS_API_KEY=your_key \\
    .venv/bin/python scripts/find_kr_opportunities.py [--top-n 10] [--min-score 45]
"""
import argparse
import re
import sys
from pathlib import Path
from typing import Optional

from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session
from tenacity import RetryError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / "config" / ".env")

import os
from src.db.connection import SessionLocal, init_db
from src.db.models import (
    Company, CompanyPatentMatch, ImprovementPatent,
    LicensingOpportunity, Patent,
)
from src.ingestion.kipris import KiprisClient
from src.analysis.technical_scorer import run_stage1, run_stage2


# ── 한국 기업명 클리닝 ─────────────────────────────────────────────────────────

_KR_LEGAL_SUFFIX = re.compile(
    r'(주식회사|㈜|\(주\)|유한회사|유한책임회사|합자회사|합명회사|사단법인|재단법인)\s*',
    re.UNICODE,
)
_KR_LEGAL_PREFIX = re.compile(
    r'^\s*(주식회사|㈜|\(주\))\s*',
    re.UNICODE,
)


def _clean_kr_assignee(raw: str) -> str:
    """KIPRIS 출원인명에서 법인 형태 접미·접두사 제거."""
    cleaned = _KR_LEGAL_PREFIX.sub('', raw)
    cleaned = _KR_LEGAL_SUFFIX.sub('', cleaned)
    return cleaned.strip()


# ── B: KIPRIS IPC 검색으로 KR 특허 수집 ──────────────────────────────────────

def _get_bb_ipc_codes(db: Session) -> list[str]:
    """BB-* drug에 연결된 모든 특허에서 유니크 IPC 코드 목록 추출."""
    rows = db.execute(text("""
        SELECT DISTINCT unnest(p.ipc_codes) AS ipc
        FROM patents p
        JOIN drugs d ON p.drug_id = d.drug_id
        WHERE d.drug_id LIKE 'BB-%'
          AND p.ipc_codes IS NOT NULL
          AND array_length(p.ipc_codes, 1) > 0
        ORDER BY ipc
    """)).fetchall()

    codes = [row.ipc.strip() for row in rows if row.ipc and row.ipc.strip()]
    logger.info(f"BB-* 특허에서 추출한 유니크 IPC 코드: {len(codes)}개")
    return codes


def _link_kr_patent_to_company(
    db: Session, patent: Patent, base_patent_id: str
) -> Optional[str]:
    """KR 특허의 assignee를 companies 테이블과 매칭.

    매칭 우선순위:
    1. 정확 일치 (법인 형태 접미사 제거 후)
    2. companies.name 포함 여부
    3. companies.name_en 포함 여부

    Returns:
        매칭된 company_id 또는 None
    """
    if not patent.assignee:
        return None

    cleaned = _clean_kr_assignee(patent.assignee)
    if not cleaned:
        return None

    # 1단계: 정확 일치
    company = db.execute(text("""
        SELECT company_id FROM companies
        WHERE country = 'KR'
          AND (
            LOWER(name) = LOWER(:cleaned)
            OR LOWER(name_en) = LOWER(:cleaned)
          )
        LIMIT 1
    """), {"cleaned": cleaned}).fetchone()

    # 2단계: companies.name이 assignee에 포함
    if not company and len(cleaned) >= 4:
        company = db.execute(text("""
            SELECT company_id FROM companies
            WHERE country = 'KR'
              AND (
                :assignee ILIKE '%' || name || '%'
                OR (name_en IS NOT NULL AND :assignee ILIKE '%' || name_en || '%')
              )
            LIMIT 1
        """), {"assignee": cleaned}).fetchone()

    if not company:
        return None

    company_id = company.company_id

    # CompanyPatentMatch 생성/갱신 (idempotent)
    existing_match = db.execute(text("""
        SELECT id FROM company_patent_matches
        WHERE company_id = :company_id AND patent_id = :patent_id
    """), {"company_id": company_id, "patent_id": patent.patent_id}).fetchone()

    if not existing_match:
        db.execute(text("""
            INSERT INTO company_patent_matches
                (company_id, patent_id, base_patent_id)
            VALUES (:company_id, :patent_id, :base_patent_id)
            ON CONFLICT DO NOTHING
        """), {
            "company_id":    company_id,
            "patent_id":     patent.patent_id,
            "base_patent_id": base_patent_id,
        })

    return company_id


def collect_kr_patents_by_bb_ipc(
    db: Session,
    client: KiprisClient,
    max_pages_per_ipc: int = 3,
) -> dict:
    """BB-* cliff 특허의 IPC 코드로 KIPRIS를 검색하여 KR 특허를 수집.

    BB drug에 연결된 모든 특허의 IPC 코드를 추출하고,
    각 코드로 KIPRIS search_by_ipc()를 호출합니다.

    Returns:
        {"ipc_codes_searched": int, "kr_patents_found": int}
    """
    ipc_codes = _get_bb_ipc_codes(db)
    if not ipc_codes:
        logger.warning("BB-* 특허에 IPC 코드가 없습니다. link_patents 스텝을 먼저 실행하세요.")
        return {"ipc_codes_searched": 0, "kr_patents_found": 0}

    ipc_searched  = 0
    kr_found      = 0

    for ipc_code in ipc_codes:
        logger.info(f"  KIPRIS IPC 검색: {ipc_code}")
        try:
            for page in range(1, max_pages_per_ipc + 1):
                raw = client.search_by_ipc(ipc_code, page=page)
                if not raw:
                    break

                items = client.parse_search_results(raw)
                if not items:
                    break

                saved = client.upsert_korean_patents(db, items)
                kr_found += saved

                total_count = client.get_total_count(raw)
                if page * 30 >= total_count:
                    break

            ipc_searched += 1

        except RetryError:
            logger.warning(f"  KIPRIS 재시도 초과: {ipc_code}")
        except Exception as e:
            logger.warning(f"  KIPRIS 검색 실패 [{ipc_code}]: {e}")

    logger.info(f"KIPRIS IPC 수집 완료: {ipc_searched}개 코드 검색, {kr_found}개 KR 특허 저장")
    return {"ipc_codes_searched": ipc_searched, "kr_patents_found": kr_found}


# ── C: 기술 점수 산출 및 DB 저장 ───────────────────────────────────────────────

def _save_improvement_patent(
    db: Session,
    cliff_patent: Patent,
    scored: dict,
) -> bool:
    """improvement_patents 테이블에 저장 (ON CONFLICT DO UPDATE)."""
    candidate: Patent = scored["candidate"]

    existing = db.execute(text("""
        SELECT id FROM improvement_patents
        WHERE base_patent_id = :base AND improvement_patent_id = :imp
    """), {"base": cliff_patent.patent_id, "imp": candidate.patent_id}).fetchone()

    if existing:
        db.execute(text("""
            UPDATE improvement_patents
            SET citation_score   = :cit,
                cpc_score        = :cpc,
                nlp_score        = :nlp,
                composite_score  = :total,
                assignee_country = 'KR'
            WHERE id = :id
        """), {
            "cit":   round(scored["citation_score"] / 15.0, 4),
            "cpc":   round(scored["ipc_score"] / 30.0, 4),
            "nlp":   round(scored["nlp_score"] / 30.0, 4),
            "total": scored["total"],
            "id":    existing.id,
        })
    else:
        db.execute(text("""
            INSERT INTO improvement_patents
                (base_patent_id, improvement_patent_id,
                 citation_score, cpc_score, nlp_score, composite_score, assignee_country)
            VALUES (:base, :imp, :cit, :cpc, :nlp, :total, 'KR')
        """), {
            "base": cliff_patent.patent_id,
            "imp":  candidate.patent_id,
            "cit":  round(scored["citation_score"] / 15.0, 4),
            "cpc":  round(scored["ipc_score"] / 30.0, 4),
            "nlp":  round(scored["nlp_score"] / 30.0, 4),
            "total": scored["total"],
        })
    return True


def _save_licensing_opportunity(
    db: Session,
    cliff_patent: Patent,
    scored: dict,
    rank: int,
    company_id: Optional[str],
) -> bool:
    """licensing_opportunities 테이블에 저장 (ON CONFLICT DO UPDATE)."""
    candidate: Patent = scored["candidate"]

    patterns     = scored.get("matched_patterns") or []
    opp_type     = scored.get("opportunity_type", "substitute")
    tech_score   = scored["total"]

    # 자동 recommendation 생성
    drug_info = db.execute(text("""
        SELECT d.brand_name, d.originator, d.revenue_usd_bn,
               EXTRACT(YEAR FROM p.expiry_date_effective) AS expiry_year
        FROM patents p
        JOIN drugs d ON p.drug_id = d.drug_id
        WHERE p.patent_id = :pid
        LIMIT 1
    """), {"pid": cliff_patent.patent_id}).fetchone()

    if drug_info:
        rec_text = (
            f"{drug_info.brand_name}({drug_info.originator}) "
            f"만료 {int(drug_info.expiry_year or 0)} "
            f"— {opp_type.replace('_', ' ')} 후보. "
            f"기술점수 {tech_score:.1f}/100. "
        )
        if patterns:
            rec_text += f"검출 패턴: {', '.join(patterns[:3])}."
    else:
        rec_text = f"{opp_type} 기회. 기술점수 {tech_score:.1f}/100."

    db.execute(text("""
        INSERT INTO licensing_opportunities
            (cliff_patent_id, candidate_patent_id, candidate_company_id,
             opportunity_type, technical_score, final_score,
             rank, evergreen_patterns, recommendation)
        VALUES (:cliff, :cand, :company,
                :opp_type, :tech, :final,
                :rank, :patterns, :rec)
        ON CONFLICT (cliff_patent_id, candidate_patent_id)
        DO UPDATE SET
            candidate_company_id = EXCLUDED.candidate_company_id,
            opportunity_type     = EXCLUDED.opportunity_type,
            technical_score      = EXCLUDED.technical_score,
            final_score          = EXCLUDED.final_score,
            rank                 = EXCLUDED.rank,
            evergreen_patterns   = EXCLUDED.evergreen_patterns,
            recommendation       = EXCLUDED.recommendation
    """), {
        "cliff":    cliff_patent.patent_id,
        "cand":     candidate.patent_id,
        "company":  company_id,
        "opp_type": opp_type,
        "tech":     tech_score,
        "final":    tech_score,
        "rank":     rank,
        "patterns": patterns if patterns else None,
        "rec":      rec_text,
    })
    return True


def run_scoring_for_bb_patents(
    db: Session,
    top_n_per_patent: int = 10,
    min_technical_score: float = 45.0,
) -> dict:
    """BB-* drug에 연결된 각 cliff 특허에 대해 기술 점수를 산출하고 DB에 저장.

    workflow:
      1. BB-* 연결 특허 조회 (ipc_codes가 있는 것만)
      2. run_stage1() → KR 후보 특허 집합
      3. run_stage2() → 기술 점수 산출
      4. 상위 top_n 결과를 improvement_patents + licensing_opportunities 에 저장

    Returns:
        {"cliff_patents_processed": int, "opportunities_saved": int, "skipped_no_ipc": int}
    """
    # BB-* drug에 연결된 cliff 특허 목록 (IPC 코드 있는 것만)
    cliff_patents = db.execute(text("""
        SELECT p.patent_id
        FROM patents p
        JOIN drugs d ON p.drug_id = d.drug_id
        WHERE d.drug_id LIKE 'BB-%'
          AND p.ipc_codes IS NOT NULL
          AND array_length(p.ipc_codes, 1) > 0
          AND p.expiry_date_effective IS NOT NULL
        ORDER BY d.revenue_usd_bn DESC NULLS LAST
    """)).fetchall()

    total_cliff = len(cliff_patents)
    logger.info(f"기술 점수 산출 대상 cliff 특허: {total_cliff}개")

    processed        = 0
    opportunities    = 0
    skipped_no_ipc   = 0

    for row in cliff_patents:
        cliff_patent = db.get(Patent, row.patent_id)
        if cliff_patent is None:
            continue

        logger.info(f"  [{processed + 1}/{total_cliff}] {cliff_patent.patent_id} 분석 중...")

        try:
            sub_cands, lce_cands = run_stage1(cliff_patent, db)
        except Exception as e:
            logger.warning(f"  Stage 1 실패 ({cliff_patent.patent_id}): {e}")
            skipped_no_ipc += 1
            continue

        if not sub_cands and not lce_cands:
            logger.debug(f"  Stage 1 후보 없음: {cliff_patent.patent_id}")
            processed += 1
            continue

        try:
            scored_results = run_stage2(
                cliff_patent, sub_cands, lce_cands, db,
                min_score=min_technical_score,
            )
        except Exception as e:
            logger.warning(f"  Stage 2 실패 ({cliff_patent.patent_id}): {e}")
            processed += 1
            continue

        # 상위 top_n 저장
        top_results = scored_results[:top_n_per_patent]
        for rank, scored in enumerate(top_results, start=1):
            candidate: Patent = scored["candidate"]

            # KR 기업 매칭
            company_id = _link_kr_patent_to_company(db, candidate, cliff_patent.patent_id)

            try:
                _save_improvement_patent(db, cliff_patent, scored)
                _save_licensing_opportunity(db, cliff_patent, scored, rank, company_id)
                opportunities += 1
            except Exception as e:
                logger.warning(
                    f"  저장 실패 ({cliff_patent.patent_id} → {candidate.patent_id}): {e}"
                )

        db.commit()
        processed += 1
        logger.info(
            f"  → Stage1: sub={len(sub_cands)}, lce={len(lce_cands)} | "
            f"Stage2 통과: {len(scored_results)} | 저장: {len(top_results)}"
        )

    logger.info(
        f"기술 점수 산출 완료: "
        f"처리={processed}, 기회저장={opportunities}, 스킵={skipped_no_ipc}"
    )
    return {
        "cliff_patents_processed": processed,
        "opportunities_saved":     opportunities,
        "skipped_no_ipc":          skipped_no_ipc,
    }


# ── 진입점 ─────────────────────────────────────────────────────────────────────

def run(
    db: Session,
    client: Optional[KiprisClient],
    top_n: int = 10,
    min_score: float = 45.0,
    collect: bool = True,
    score: bool = True,
) -> dict:
    """KR 기회 발굴 파이프라인 실행."""
    stats: dict = {}

    if collect and client:
        logger.info("=== Step B: KIPRIS IPC 검색 ===")
        collect_stats = collect_kr_patents_by_bb_ipc(db, client)
        stats.update(collect_stats)
    elif collect and not client:
        logger.warning("KIPRIS_API_KEY 없음 — KR 특허 수집 스킵")

    if score:
        logger.info("=== Step C: 기술 점수 산출 ===")
        score_stats = run_scoring_for_bb_patents(db, top_n_per_patent=top_n, min_technical_score=min_score)
        stats.update(score_stats)

    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="KR 특허 기회 발굴 파이프라인")
    parser.add_argument("--top-n",    type=int,   default=10,   help="cliff 특허당 저장할 최대 기회 수")
    parser.add_argument("--min-score", type=float, default=45.0, help="최소 기술 점수 (기본 45)")
    parser.add_argument("--no-collect", action="store_true", help="KIPRIS 수집 스킵 (점수 산출만)")
    parser.add_argument("--no-score",   action="store_true", help="점수 산출 스킵 (수집만)")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()

    kipris_key = os.getenv("KIPRIS_API_KEY")
    client     = KiprisClient(kipris_key) if (kipris_key and kipris_key != "your_kipris_api_key") else None

    try:
        run(
            db, client,
            top_n=args.top_n,
            min_score=args.min_score,
            collect=not args.no_collect,
            score=not args.no_score,
        )
    finally:
        db.close()
