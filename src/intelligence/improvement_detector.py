"""개량 특허 탐지 모듈.

3단계 방법론:
  1. Forward Citation Analysis     (가중치 0.40)
  2. CPC Classification Clustering (가중치 0.35)
  3. NLP Similarity Scoring        (가중치 0.25)

종합 점수 = (인용 × 0.40) + (CPC × 0.35) + (NLP × 0.25)
"""
import os
from typing import Optional
import numpy as np
from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session
from ..db.models import Patent, ImprovementPatent


CITATION_WEIGHT = 0.40
CPC_WEIGHT = 0.35
NLP_WEIGHT = 0.25


def _get_embedding(text_content: str) -> Optional[list[float]]:
    """OpenAI API를 통해 텍스트 임베딩을 생성한다."""
    api_key = os.getenv("OPENAI_API_KEY", "")
    if not api_key or api_key == "your_openai_api_key":
        logger.debug("OpenAI API key not configured, skipping embedding")
        return None
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key)
        response = client.embeddings.create(
            model="text-embedding-3-small",
            input=text_content[:8000],  # 토큰 제한
        )
        return response.data[0].embedding
    except Exception as e:
        logger.warning(f"Embedding error: {e}")
        return None


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """코사인 유사도를 계산한다."""
    a_arr = np.array(a)
    b_arr = np.array(b)
    norm_a = np.linalg.norm(a_arr)
    norm_b = np.linalg.norm(b_arr)
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return float(np.dot(a_arr, b_arr) / (norm_a * norm_b))


def detect_improvement_patents(
    db: Session,
    base_patent: Patent,
    candidate_patent_ids: list[str],
) -> list[dict]:
    """후보 특허들에 대해 개량 특허 점수를 계산한다."""
    results = []

    base_cpc = set(base_patent.cpc_codes or [])
    base_ipc = set(base_patent.ipc_codes or [])

    # 기본 특허 임베딩 (없으면 생성)
    base_embedding = list(base_patent.embedding) if base_patent.embedding is not None else None
    if base_embedding is None and base_patent.claims_text:
        base_embedding = _get_embedding(base_patent.claims_text)
        if base_embedding:
            base_patent.embedding = base_embedding
            db.commit()

    for cand_id in candidate_patent_ids:
        cand = db.get(Patent, cand_id)
        if not cand or cand.patent_id == base_patent.patent_id:
            continue

        # 1. Citation Score: 인용 관계 여부 (0 or 1 → 0~1 범위)
        citation_score = 0.0
        existing_link = db.execute(
            text("SELECT 1 FROM improvement_patents WHERE base_patent_id=:b AND improvement_patent_id=:i LIMIT 1"),
            {"b": base_patent.patent_id, "i": cand.patent_id},
        ).fetchone()
        if existing_link:
            citation_score = 1.0

        # 2. CPC Similarity Score
        cand_cpc = set(cand.cpc_codes or [])
        cand_ipc = set(cand.ipc_codes or [])
        if base_cpc and cand_cpc:
            # CPC 서브그룹(4단계)까지 일치하는 비율
            base_sub = {c[:8] for c in base_cpc}
            cand_sub = {c[:8] for c in cand_cpc}
            overlap = len(base_sub & cand_sub)
            cpc_score = overlap / max(len(base_sub), 1)
        elif base_ipc and cand_ipc:
            base_sub = {c[:7] for c in base_ipc}
            cand_sub = {c[:7] for c in cand_ipc}
            overlap = len(base_sub & cand_sub)
            cpc_score = overlap / max(len(base_sub), 1)
        else:
            cpc_score = 0.0

        # 3. NLP Similarity Score
        nlp_score = 0.0
        if base_embedding and cand.claims_text:
            cand_embedding = list(cand.embedding) if cand.embedding is not None else None
            if cand_embedding is None:
                cand_embedding = _get_embedding(cand.claims_text)
                if cand_embedding:
                    cand.embedding = cand_embedding
                    db.commit()
            if cand_embedding:
                nlp_score = max(0.0, _cosine_similarity(base_embedding, cand_embedding))

        composite = (
            citation_score * CITATION_WEIGHT
            + cpc_score * CPC_WEIGHT
            + nlp_score * NLP_WEIGHT
        )

        if composite > 0.1:  # 최소 점수 필터
            results.append({
                "base_patent_id": base_patent.patent_id,
                "improvement_patent_id": cand.patent_id,
                "assignee": cand.assignee,
                "assignee_country": cand.country,
                "citation_score": round(citation_score, 3),
                "cpc_score": round(cpc_score, 3),
                "nlp_score": round(nlp_score, 3),
                "composite_score": round(composite, 3),
            })

    results.sort(key=lambda x: x["composite_score"], reverse=True)
    return results


def save_improvement_results(db: Session, results: list[dict]) -> int:
    """탐지된 개량 특허 결과를 DB에 저장한다."""
    count = 0
    for r in results:
        existing = (
            db.query(ImprovementPatent)
            .filter(
                ImprovementPatent.base_patent_id == r["base_patent_id"],
                ImprovementPatent.improvement_patent_id == r["improvement_patent_id"],
            )
            .first()
        )
        if existing:
            existing.composite_score = r["composite_score"]
            existing.citation_score = r["citation_score"]
            existing.cpc_score = r["cpc_score"]
            existing.nlp_score = r["nlp_score"]
        else:
            record = ImprovementPatent(
                base_patent_id=r["base_patent_id"],
                improvement_patent_id=r["improvement_patent_id"],
                citation_score=r["citation_score"],
                cpc_score=r["cpc_score"],
                nlp_score=r["nlp_score"],
                composite_score=r["composite_score"],
                assignee_country=r.get("assignee_country", ""),
            )
            db.add(record)
        count += 1

    db.commit()
    return count


def find_korean_improvement_candidates(db: Session, top_n: int = 100) -> list[dict]:
    """국내(KR) 출원인의 개량 특허 후보를 우선순위 순으로 반환한다."""
    sql = text("""
        SELECT
            ip.base_patent_id,
            ip.improvement_patent_id,
            ip.composite_score,
            p.assignee,
            p.country,
            p.ipc_codes,
            p.cpc_codes,
            d.therapeutic_area,
            cs.cliff_score
        FROM improvement_patents ip
        JOIN patents p ON p.patent_id = ip.improvement_patent_id
        LEFT JOIN patents bp ON bp.patent_id = ip.base_patent_id
        LEFT JOIN drugs d ON d.drug_id = bp.drug_id
        LEFT JOIN patent_cliff_scores cs ON cs.therapeutic_area = d.therapeutic_area
            AND cs.year = EXTRACT(YEAR FROM bp.expiry_date_effective)
        WHERE p.country = 'KR'
        ORDER BY (ip.composite_score * COALESCE(cs.cliff_score, 1)) DESC
        LIMIT :n
    """)
    rows = db.execute(sql, {"n": top_n}).fetchall()
    return [dict(zip(row._mapping.keys(), row)) for row in rows]
