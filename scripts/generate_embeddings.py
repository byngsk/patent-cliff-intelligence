"""특허 임베딩 배치 생성 CLI.

patents 테이블의 abstract + claims_text 를 OpenAI text-embedding-3-small 로
벡터화하여 patents.embedding 컬럼에 저장한다.
처리 완료 후 pgvector IVFFlat 코사인 인덱스를 생성한다.

사용 예:
    # 임베딩 없는 특허 전체 처리 (기본)
    python scripts/generate_embeddings.py

    # 특정 patent_id 목록만 처리
    python scripts/generate_embeddings.py --patent-ids US6090382 US9999999

    # 특정 patent_id 목록을 파일에서 읽어 처리
    python scripts/generate_embeddings.py --patent-ids-file data/ids.txt

    # 기존 임베딩도 강제 재생성
    python scripts/generate_embeddings.py --force

    # 배치 크기 지정 + 인덱스 생성 건너뜀
    python scripts/generate_embeddings.py --batch-size 50 --no-index

비용 추산 (text-embedding-3-small):
    $0.02 / 1M tokens × 평균 300 tokens/건 × 10,000건 ≈ $0.06
"""

from __future__ import annotations

import argparse
import sys
import textwrap
from pathlib import Path

# ── 프로젝트 루트를 sys.path 에 추가 ──────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / "config" / ".env")

from loguru import logger

from src.db.connection import SessionLocal, init_db
from src.analysis.patent_embedder import (
    DEFAULT_BATCH_SIZE,
    EMBED_MODEL,
    run as embed_run,
)


# ─── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _load_ids_from_file(path: str) -> list[str]:
    """텍스트 파일에서 patent_id 목록을 로드.

    - 빈 줄 / # 주석 줄 무시
    - 공백 트리밍
    """
    p = Path(path)
    if not p.exists():
        logger.error("patent_ids 파일 없음: {}", path)
        sys.exit(1)
    ids: list[str] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            ids.append(line)
    return ids


def _print_stats(stats: dict[str, int]) -> None:
    """임베딩 통계 출력."""
    print()
    print("─" * 50)
    print(f"  처리 완료 : {stats['processed']:>6}건")
    print(f"  스킵      : {stats['skipped']:>6}건  (텍스트 없음)")
    print(f"  실패      : {stats['failed']:>6}건")
    total = stats["processed"] + stats["skipped"] + stats["failed"]
    print(f"  합계      : {total:>6}건")
    print("─" * 50)

    if stats["failed"] > 0:
        print(f"\n  ⚠️  {stats['failed']}건 실패. 로그를 확인하고 --force 옵션으로 재시도하세요.")
    else:
        print("\n  ✅  임베딩 생성 완료.")


# ─── 메인 실행 ────────────────────────────────────────────────────────────────

def run_generate(args: argparse.Namespace) -> dict[str, int]:
    """임베딩 생성 파이프라인 실행."""

    # patent_ids 수집
    patent_ids: list[str] | None = None
    if args.patent_ids:
        patent_ids = args.patent_ids
    elif args.patent_ids_file:
        patent_ids = _load_ids_from_file(args.patent_ids_file)
        logger.info("파일에서 {}개 patent_id 로드: {}", len(patent_ids), args.patent_ids_file)

    # 실행 요약 출력
    print()
    print("═" * 60)
    print("  🧬  Patent Embedding Generator")
    print("═" * 60)
    print(f"  모델       : {EMBED_MODEL}")
    print(f"  배치 크기  : {args.batch_size}")
    print(f"  강제 재생성: {'예' if args.force else '아니오'}")
    print(f"  인덱스 생성: {'아니오' if args.no_index else '예'}")
    if patent_ids:
        print(f"  대상 특허  : {len(patent_ids)}건 (지정)")
    else:
        print("  대상 특허  : 임베딩 없는 전체"
              if not args.force else "  대상 특허  : 전체 (강제 재생성)")
    print("─" * 60)

    init_db()
    db = SessionLocal()

    try:
        stats = embed_run(
            db,
            patent_ids=patent_ids,
            force=args.force,
            batch_size=args.batch_size,
            build_index=not args.no_index,
        )
    finally:
        db.close()

    _print_stats(stats)
    return stats


# ─── CLI 진입점 ───────────────────────────────────────────────────────────────

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="generate_embeddings",
        description=(
            "Patent Embedding Generator\n"
            f"OpenAI {EMBED_MODEL} 를 사용하여 특허 임베딩을 생성합니다."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            예시:
              python scripts/generate_embeddings.py
              python scripts/generate_embeddings.py --force
              python scripts/generate_embeddings.py --patent-ids US6090382 US9999999
              python scripts/generate_embeddings.py --patent-ids-file data/ids.txt
        """),
    )

    # 대상 지정
    target_group = parser.add_mutually_exclusive_group()
    target_group.add_argument(
        "--patent-ids",
        nargs="+",
        metavar="PATENT_ID",
        help="처리할 patent_id 목록 (공백 구분, 미지정 시 전체)",
    )
    target_group.add_argument(
        "--patent-ids-file",
        metavar="FILE_PATH",
        help="patent_id 목록 파일 경로 (한 줄에 하나씩, # 주석 허용)",
    )

    # 옵션
    parser.add_argument(
        "--force",
        action="store_true",
        help="기존 임베딩도 강제 재생성 (기본: 임베딩 없는 것만)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        metavar="N",
        help=f"배치 크기 (기본값: {DEFAULT_BATCH_SIZE})",
    )
    parser.add_argument(
        "--no-index",
        action="store_true",
        help="임베딩 완료 후 IVFFlat 인덱스 생성 건너뜀",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="상세 로그 출력 (loguru DEBUG 레벨)",
    )

    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    # 배치 크기 유효성 검사
    if args.batch_size < 1 or args.batch_size > 2048:
        parser.error(f"--batch-size 는 1~2048 범위여야 합니다. (입력: {args.batch_size})")

    # 로그 레벨
    if not args.verbose:
        logger.remove()
        logger.add(
            sys.stderr,
            level="INFO",
            format="<green>{time:HH:mm:ss}</green> | <level>{level:<7}</level> | {message}",
        )

    run_generate(args)


if __name__ == "__main__":
    main()
