"""Patent 임베딩 생성 모듈.

OpenAI text-embedding-3-small (1536차원)을 사용하여
patents 테이블의 abstract / claims_text 를 벡터화하고
patents.embedding 컬럼에 저장한다.

비용 추산
----------
  $0.02 / 1M tokens  ×  평균 300 tokens/건  ×  10,000건  ≈  $0.06

주요 함수
---------
  embed_texts(texts, client)          단순 API 래퍼 (배치)
  embed_patents(db, ...)              DB 전체 임베딩 파이프라인
  ensure_vector_index(db)             pgvector IVFFlat 인덱스 생성
  find_similar_patents(db, patent_id) 코사인 ANN 검색
  semantic_similarity_score(...)      Stage-2 NLP 점수 계산
  cosine_similarity(vec_a, vec_b)     순수 numpy 계산
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

# config/.env (실제 키) → 루트 .env (템플릿 fallback)
_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(_ROOT / "config" / ".env")
load_dotenv(_ROOT / ".env")

import numpy as np
from loguru import logger
from openai import OpenAI, RateLimitError, APITimeoutError, APIConnectionError
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)
from sqlalchemy.orm import Session
from sqlalchemy import text

from ..db.models import Patent

# ─── 설정 ─────────────────────────────────────────────────────────────────────
EMBED_MODEL         = "text-embedding-3-small"  # 1536차원, $0.02/1M tokens
EMBED_DIMS          = 1536
DEFAULT_BATCH_SIZE  = 100   # OpenAI 최대 2048; 100이면 안전
RATE_LIMIT_DELAY    = 0.5   # 배치 간 대기 (초)
MAX_CHARS_PER_TEXT  = 30_000  # ≈ 7,500 tokens — text-embedding-3-small 상한 이하


# ─── OpenAI 클라이언트 ────────────────────────────────────────────────────────
def _get_client() -> OpenAI:
    """환경 변수 OPENAI_API_KEY 로 OpenAI 클라이언트 생성."""
    api_key = os.getenv("OPENAI_API_KEY", "")
    if not api_key or api_key.startswith("your_"):
        raise RuntimeError(
            "OPENAI_API_KEY 미설정. config/.env 를 확인하세요."
        )
    return OpenAI(api_key=api_key)


# ─── 텍스트 구성 ──────────────────────────────────────────────────────────────
def build_embed_text(patent: Patent) -> Optional[str]:
    """특허 임베딩용 텍스트를 생성한다.

    우선순위:  abstract (있으면 prefix 로) + claims_text  →  abstract 단독  →  None

    - claims_text 가 없으면 abstract 만 사용.
    - abstract·claims_text 가 모두 없으면 None 반환 (임베딩 스킵).
    - 최대 MAX_CHARS_PER_TEXT 문자로 트런케이션 (토큰 초과 방지).
    """
    parts: list[str] = []

    abstract = (patent.abstract or "").strip()
    claims   = (patent.claims_text or "").strip()

    if abstract:
        parts.append(abstract)
    if claims:
        parts.append(claims)

    if not parts:
        return None

    combined = "\n\n".join(parts)
    return combined[:MAX_CHARS_PER_TEXT]


# ─── API 호출 (재시도 포함) ───────────────────────────────────────────────────
_RETRY_EXCEPTIONS = (RateLimitError, APITimeoutError, APIConnectionError)


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=30),
    retry=retry_if_exception_type(_RETRY_EXCEPTIONS),
    reraise=True,
)
def _call_api(client: OpenAI, texts: list[str]) -> list[list[float]]:
    """OpenAI embeddings.create (재시도 포함)."""
    response = client.embeddings.create(
        model=EMBED_MODEL,
        input=texts,
    )
    # response.data 항목은 인덱스 순서가 보장되지 않을 수 있으므로 정렬
    sorted_data = sorted(response.data, key=lambda d: d.index)
    return [item.embedding for item in sorted_data]


# ─── 공개 API: 단순 임베딩 ───────────────────────────────────────────────────
def embed_texts(
    texts: list[str],
    *,
    client: Optional[OpenAI] = None,
) -> list[list[float]]:
    """텍스트 리스트를 임베딩 벡터 리스트로 변환한다.

    Args:
        texts:  임베딩할 텍스트 목록 (비어 있으면 빈 리스트 반환)
        client: OpenAI 클라이언트 (None 이면 자동 생성)

    Returns:
        EMBED_DIMS(1536)차원 float 리스트의 리스트
    """
    if not texts:
        return []
    if client is None:
        client = _get_client()
    return _call_api(client, texts)


# ─── 공개 API: 특허 일괄 임베딩 ──────────────────────────────────────────────
def embed_patents(
    db: Session,
    *,
    patent_ids: Optional[list[str]] = None,
    force: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    client: Optional[OpenAI] = None,
) -> dict[str, int]:
    """patents 테이블의 임베딩을 생성 / 갱신하고 DB에 저장한다.

    Args:
        db:          SQLAlchemy 세션
        patent_ids:  처리할 patent_id 목록 (None = 전체)
        force:       True 이면 기존 임베딩도 재생성
        batch_size:  한 번에 처리할 특허 수
        client:      OpenAI 클라이언트 (None 이면 자동 생성)

    Returns:
        {"processed": N, "skipped": M, "failed": K}
    """
    if client is None:
        client = _get_client()

    # 처리 대상 쿼리 구성
    q = db.query(Patent)
    if patent_ids:
        q = q.filter(Patent.patent_id.in_(patent_ids))
    if not force:
        q = q.filter(Patent.embedding.is_(None))  # type: ignore[attr-defined]

    patents = q.all()
    total = len(patents)
    logger.info(f"임베딩 대상: {total}건 (force={force})")

    stats = {"processed": 0, "skipped": 0, "failed": 0}

    for batch_start in range(0, total, batch_size):
        batch = patents[batch_start : batch_start + batch_size]
        batch_num = batch_start // batch_size + 1

        # 각 특허의 임베딩용 텍스트 추출
        texts: list[str] = []
        valid: list[Patent] = []
        for p in batch:
            t = build_embed_text(p)
            if t:
                texts.append(t)
                valid.append(p)
            else:
                logger.debug(f"스킵 (텍스트 없음): {p.patent_id}")
                stats["skipped"] += 1

        if not texts:
            continue

        # API 호출
        try:
            embeddings = _call_api(client, texts)
        except Exception as exc:
            logger.error(f"배치 {batch_num} 임베딩 실패: {exc}")
            stats["failed"] += len(texts)
            continue

        # DB 저장
        for patent, emb in zip(valid, embeddings):
            patent.embedding = emb
        db.commit()

        stats["processed"] += len(valid)
        logger.info(
            f"배치 {batch_num} 완료 — "
            f"누적 {stats['processed']}/{total}건 저장"
        )

        # 다음 배치가 있으면 rate limit 방지 대기
        if batch_start + batch_size < total:
            time.sleep(RATE_LIMIT_DELAY)

    logger.info(
        f"임베딩 파이프라인 완료 — "
        f"처리: {stats['processed']}, 스킵: {stats['skipped']}, 실패: {stats['failed']}"
    )
    return stats


# ─── pgvector 인덱스 ──────────────────────────────────────────────────────────
def ensure_vector_index(db: Session, *, lists: Optional[int] = None) -> None:
    """pgvector IVFFlat 코사인 인덱스를 생성한다 (없으면).

    - IVFFlat 은 대용량(1,000건+)에서 ANN 검색 속도를 비약적으로 향상.
    - lists 기본값: sqrt(임베딩 보유 건수), 최소 10, 최대 1000.
    - 임베딩이 1건도 없으면 스킵 (IVFFlat 은 데이터 필요).
    """
    INDEX_NAME = "patents_embedding_cosine_idx"

    # 인덱스 존재 여부 확인
    exists = db.execute(text(
        "SELECT 1 FROM pg_indexes "
        "WHERE tablename='patents' AND indexname=:idx"
    ), {"idx": INDEX_NAME}).fetchone()

    if exists:
        logger.info(f"인덱스 이미 존재: {INDEX_NAME}")
        return

    # 임베딩 보유 건수 확인
    count: int = db.execute(text(
        "SELECT COUNT(*) FROM patents WHERE embedding IS NOT NULL"
    )).scalar() or 0

    if count == 0:
        logger.warning(
            "임베딩 데이터 없음 — 인덱스 생성 스킵 "
            "(embed_patents() 실행 후 재시도)"
        )
        return

    # lists 자동 결정
    if lists is None:
        lists = max(10, min(int(count ** 0.5), 1000))

    logger.info(
        f"pgvector IVFFlat 인덱스 생성 중 "
        f"(embedding 보유: {count}건, lists={lists}) ..."
    )
    db.execute(text(
        f"CREATE INDEX {INDEX_NAME} "
        f"ON patents "
        f"USING ivfflat (embedding vector_cosine_ops) "
        f"WITH (lists = {lists})"
    ))
    db.commit()
    logger.info(f"인덱스 생성 완료: {INDEX_NAME}")


# ─── 유사 특허 검색 ───────────────────────────────────────────────────────────
def find_similar_patents(
    db: Session,
    patent_id: str,
    *,
    top_k: int = 20,
    min_similarity: float = 0.5,
    exclude_same_drug: bool = False,
    min_expiry_after_cliff: bool = False,
) -> list[dict]:
    """pgvector 코사인 거리로 유사 특허를 검색한다.

    Args:
        db:                      SQLAlchemy 세션
        patent_id:               기준 특허 ID (cliff 특허)
        top_k:                   반환할 최대 결과 수
        min_similarity:          최소 코사인 유사도 (0~1)
        exclude_same_drug:       동일 drug_id 특허 제외
        min_expiry_after_cliff:  cliff 특허보다 늦게 만료하는 것만 반환

    Returns:
        [
          {
            "patent_id":    str,
            "drug_id":      str | None,
            "assignee":     str | None,
            "expiry_date":  date | None,
            "ipc_codes":    list[str] | None,
            "similarity":   float,   # 0~1
          },
          ...
        ]

    Raises:
        ValueError: patent_id 없음 또는 임베딩 없음
    """
    # 기준 특허 조회
    ref = db.query(Patent).filter(Patent.patent_id == patent_id).first()
    if ref is None:
        raise ValueError(f"특허 없음: {patent_id}")
    if ref.embedding is None:
        raise ValueError(
            f"임베딩 없음: {patent_id} — embed_patents() 실행 필요"
        )

    max_dist = 1.0 - min_similarity  # cosine distance = 1 − similarity

    extra_where = []
    params: dict = {
        "pid": patent_id,
        "max_dist": max_dist,
        "top_k": top_k,
    }

    if exclude_same_drug and ref.drug_id:
        extra_where.append("(p.drug_id != :drug_id OR p.drug_id IS NULL)")
        params["drug_id"] = ref.drug_id

    if min_expiry_after_cliff and ref.expiry_date_effective:
        extra_where.append("p.expiry_date_effective > :cliff_expiry")
        params["cliff_expiry"] = ref.expiry_date_effective

    where_clause = ""
    if extra_where:
        where_clause = "AND " + " AND ".join(extra_where)

    sql = text(f"""
        SELECT
            p.patent_id,
            p.drug_id,
            p.assignee,
            p.expiry_date_effective,
            p.ipc_codes,
            1 - (p.embedding <=> ref.embedding) AS similarity
        FROM
            patents p,
            (SELECT embedding FROM patents WHERE patent_id = :pid) ref
        WHERE
            p.patent_id != :pid
            AND p.embedding IS NOT NULL
            AND p.embedding <=> ref.embedding <= :max_dist
            {where_clause}
        ORDER BY p.embedding <=> ref.embedding
        LIMIT :top_k
    """)

    rows = db.execute(sql, params).fetchall()
    return [
        {
            "patent_id":   r.patent_id,
            "drug_id":     r.drug_id,
            "assignee":    r.assignee,
            "expiry_date": r.expiry_date_effective,
            "ipc_codes":   r.ipc_codes,
            "similarity":  round(float(r.similarity), 4),
        }
        for r in rows
    ]


# ─── 단일 임베딩 조회 ─────────────────────────────────────────────────────────
def get_embedding(db: Session, patent_id: str) -> Optional[list[float]]:
    """patents 테이블에서 특허 임베딩을 반환한다."""
    patent = db.query(Patent).filter(Patent.patent_id == patent_id).first()
    if patent is None or patent.embedding is None:
        return None
    return list(patent.embedding)


# ─── 유사도 계산 (순수 Python/numpy) ─────────────────────────────────────────
def cosine_similarity(
    vec_a: list[float],
    vec_b: list[float],
) -> float:
    """두 벡터 간 코사인 유사도를 반환한다 (0.0 ~ 1.0).

    두 벡터 중 하나가 영벡터이면 0.0 반환.
    """
    a = np.array(vec_a, dtype=np.float32)
    b = np.array(vec_b, dtype=np.float32)
    norm_a, norm_b = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return float(np.dot(a, b) / (norm_a * norm_b))


# ─── Stage-2 NLP 점수 계산 ────────────────────────────────────────────────────
def semantic_similarity_score(
    patent_a: Patent,
    patent_b: Patent,
    *,
    client: Optional[OpenAI] = None,
    db: Optional[Session] = None,
) -> float:
    """두 특허 간 의미론적 유사도를 0~30점으로 반환한다.

    DB에 임베딩이 이미 저장된 경우 재사용 (API 비용 절감).
    저장된 임베딩이 없으면 실시간 API 호출.

    반환값: cosine_similarity × 30  (Stage-2 NLP 점수)
    """
    def _get_vec(patent: Patent) -> list[float]:
        # 1) DB 캐시 우선
        if patent.embedding is not None:
            return list(patent.embedding)
        # 2) 실시간 임베딩
        text_ = build_embed_text(patent)
        if not text_:
            return []
        return embed_texts([text_], client=client)[0]

    vec_a = _get_vec(patent_a)
    vec_b = _get_vec(patent_b)

    if not vec_a or not vec_b:
        return 0.0

    sim = cosine_similarity(vec_a, vec_b)
    return round(sim * 30.0, 4)


# ─── 파이프라인 진입점 ────────────────────────────────────────────────────────
def run(
    db: Session,
    *,
    patent_ids: Optional[list[str]] = None,
    force: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    build_index: bool = True,
) -> dict[str, int]:
    """특허 임베딩 생성 파이프라인 실행.

    1. embed_patents() — 임베딩 없는 특허 일괄 처리
    2. ensure_vector_index() — IVFFlat 인덱스 생성 (build_index=True)

    Args:
        db:          SQLAlchemy 세션
        patent_ids:  처리 대상 ID 목록 (None = 전체)
        force:       기존 임베딩 재생성 여부
        batch_size:  배치 크기
        build_index: 임베딩 완료 후 IVFFlat 인덱스 생성 여부

    Returns:
        {"processed": N, "skipped": M, "failed": K}
    """
    client = _get_client()

    stats = embed_patents(
        db,
        patent_ids=patent_ids,
        force=force,
        batch_size=batch_size,
        client=client,
    )

    if build_index and stats["processed"] > 0:
        ensure_vector_index(db)

    return stats
