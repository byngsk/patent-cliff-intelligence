"""Licensing Opportunity Finder — CLI 실행 스크립트.

Stage 1 ~ Stage 5 전체 파이프라인을 단일 명령으로 실행한다.

사용 예:
    # 기본 실행 (Top-5, 모든 유형)
    python scripts/find_opportunities.py --cliff-patent-id US6090382

    # Top-10, lifecycle_ext 유형만, 수동 CSV 보강 포함
    python scripts/find_opportunities.py \\
        --cliff-patent-id US6090382 \\
        --top-n 10 \\
        --type lifecycle_ext \\
        --enrichment-csv data/enrichment_US6090382.csv

    # CSV 템플릿 생성만 (Stage 3 까지 실행 후 종료)
    python scripts/find_opportunities.py \\
        --cliff-patent-id US6090382 \\
        --generate-csv-only \\
        --csv-output data/enrichment_US6090382.csv

    # 결과를 DB 에 저장
    python scripts/find_opportunities.py \\
        --cliff-patent-id US6090382 \\
        --save-to-db

파이프라인:
    Stage 1:  Universe Building (Filter A IPC + Filter D Lifecycle)
    Stage 2:  Technical Relevance Score + 필터 (≥45점)
    Stage 3:  Commercial Score + 필터 (≥50점)
    [Human-in-the-Loop] 재무 데이터 보강 (yfinance / manual CSV / proxy)
    Stage 4:  Strategic Score (필터 없음)
    Stage 5:  Final Score → Top-N Ranking (optional DB persist)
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
from sqlalchemy.orm import Session

from src.db.connection import SessionLocal, init_db
from src.db.models import Patent
from src.analysis.technical_scorer import run_stage1, run_stage2
from src.analysis.commercial_scorer import stage3_filter
from src.analysis.strategic_scorer import stage4_score_all
from src.analysis.valuation_enricher import (
    build_enrichment_map,
    generate_enrichment_csv,
    get_unresolved_companies,
    load_manual_csv,
)
from src.analysis.opportunity_ranker import (
    OPPORTUNITY_TYPE_LIFECYCLE_EXT,
    OPPORTUNITY_TYPE_SUBSTITUTE,
    RankedOpportunity,
    persist_opportunities,
    rank_opportunities,
)


# ─── 출력 형식 상수 ────────────────────────────────────────────────────────────

_COL_W = {
    "rank":        4,
    "patent_id":  16,
    "assignee":   28,
    "type":       14,
    "tech":        6,
    "cml":         6,
    "strat":       6,
    "final":       7,
    "deal":        14,
    "value":       10,
}

_SEPARATOR = "─" * (sum(_COL_W.values()) + len(_COL_W) * 3 + 1)


# ─── 헬퍼 함수 ────────────────────────────────────────────────────────────────

def _get_cliff_patent(patent_id: str, db: Session) -> Patent:
    """cliff_patent_id 로 Patent ORM 조회. 없으면 SystemExit."""
    patent = db.query(Patent).filter(Patent.patent_id == patent_id).first()
    if patent is None:
        logger.error("cliff patent 미발견: {}", patent_id)
        print(f"\n❌  특허 '{patent_id}' 를 DB 에서 찾을 수 없습니다.", file=sys.stderr)
        print("    --cliff-patent-id 를 확인하거나 run_pipeline.py 를 먼저 실행하세요.",
              file=sys.stderr)
        sys.exit(1)
    return patent


def _stage2_to_tuples(
    stage2_results: list[dict],
) -> list[tuple[Patent, float]]:
    """stage2_filter 반환 dict 리스트 → (Patent, tech_score) 튜플 리스트."""
    return [(d["candidate"], d["total"]) for d in stage2_results]


def _build_opportunity_type_map(stage2_results: list[dict]) -> dict[str, str]:
    """stage2_filter 결과에서 {patent_id: opportunity_type} 맵 생성."""
    return {d["patent_id"]: d.get("opportunity_type", OPPORTUNITY_TYPE_SUBSTITUTE)
            for d in stage2_results}


def _filter_by_type(
    ranked: list[RankedOpportunity],
    opp_type: str,
) -> list[RankedOpportunity]:
    """opportunity_type 으로 랭킹 결과 필터링."""
    if opp_type == "all":
        return ranked
    return [r for r in ranked if r.opportunity_type == opp_type]


def _print_header(cliff_patent: Patent, args: argparse.Namespace) -> None:
    """분석 정보 헤더 출력."""
    print()
    print("═" * 80)
    print("  🔍  Licensing Opportunity Finder")
    print("═" * 80)
    print(f"  Cliff Patent : {cliff_patent.patent_id}")
    print(f"  Assignee     : {cliff_patent.assignee or '미상'}")
    expiry = (cliff_patent.expiry_date_effective.strftime("%Y-%m-%d")
              if cliff_patent.expiry_date_effective else "미상")
    print(f"  Expiry       : {expiry}")
    print(f"  Top-N        : {args.top_n}")
    print(f"  Filter Type  : {args.type}")
    print("─" * 80)


def _print_stage_banner(stage: str, count: int | None = None) -> None:
    """각 Stage 진행 배너 출력."""
    suffix = f" ({count}건)" if count is not None else ""
    print(f"\n▶ {stage}{suffix}")


def _print_results_table(ranked: list[RankedOpportunity]) -> None:
    """랭킹 결과 테이블 출력."""
    if not ranked:
        print("\n  ℹ️  결과 없음: 조건을 만족하는 후보 특허가 없습니다.")
        return

    w = _COL_W
    header = (
        f"{'#':>{w['rank']}} │ "
        f"{'Patent ID':<{w['patent_id']}} │ "
        f"{'Assignee':<{w['assignee']}} │ "
        f"{'Type':<{w['type']}} │ "
        f"{'Tech':>{w['tech']}} │ "
        f"{'Cml':>{w['cml']}} │ "
        f"{'Str':>{w['strat']}} │ "
        f"{'Final':>{w['final']}} │ "
        f"{'Deal':<{w['deal']}} │ "
        f"{'Value(M)':>{w['value']}}"
    )

    print()
    print(_SEPARATOR)
    print(header)
    print(_SEPARATOR)

    for r in ranked:
        assignee_short = (r.candidate_patent.assignee or "미상")[:w["assignee"]]
        type_short = r.opportunity_type[:w["type"]]
        row = (
            f"{r.rank:>{w['rank']}} │ "
            f"{r.candidate_patent_id:<{w['patent_id']}} │ "
            f"{assignee_short:<{w['assignee']}} │ "
            f"{type_short:<{w['type']}} │ "
            f"{r.technical_score:>{w['tech']}.1f} │ "
            f"{r.commercial_score:>{w['cml']}.1f} │ "
            f"{r.strategic_score:>{w['strat']}.1f} │ "
            f"{r.final_score:>{w['final']}.1f} │ "
            f"{r.deal_type:<{w['deal']}} │ "
            f"{r.estimated_value_usd_m:>{w['value']}.0f}"
        )
        print(row)

    print(_SEPARATOR)
    print(f"\n  총 {len(ranked)}건 | "
          "Tech=기술점수, Cml=상업성, Str=전략성, Final=최종, Value=예상딜규모(USD M)")


def _print_recommendations(ranked: list[RankedOpportunity], top: int = 3) -> None:
    """상위 N건 추천 텍스트 출력."""
    if not ranked:
        return
    print("\n┌─ 상위 추천 ──────────────────────────────────────────────────────────────┐")
    for r in ranked[:top]:
        for line in r.recommendation.split("\n"):
            print(f"│  {textwrap.shorten(line, width=74, placeholder='...')}")
        if r != ranked[min(top - 1, len(ranked) - 1)]:
            print("│")
    print("└──────────────────────────────────────────────────────────────────────────┘")


# ─── 메인 파이프라인 ──────────────────────────────────────────────────────────

def run_pipeline(args: argparse.Namespace) -> list[RankedOpportunity]:
    """Stage 1~5 전체 파이프라인 실행.

    Returns:
        최종 랭킹 결과 (필터 적용 후)
    """
    init_db()
    db: Session = SessionLocal()

    try:
        # ── Cliff Patent 조회 ────────────────────────────────────────────────
        cliff_patent = _get_cliff_patent(args.cliff_patent_id, db)
        _print_header(cliff_patent, args)

        # ── Stage 1: Universe Building ────────────────────────────────────────
        _print_stage_banner("Stage 1: Universe Building (IPC + Lifecycle)")
        substitute_candidates, lifecycle_ext_candidates = run_stage1(
            cliff_patent, db,
            include_filter_d=(args.type in ("lifecycle_ext", "all")),
        )
        total_stage1 = len(substitute_candidates) + len(lifecycle_ext_candidates)
        print(f"  → substitute={len(substitute_candidates)}건, "
              f"lifecycle_ext={len(lifecycle_ext_candidates)}건 (합계 {total_stage1}건)")

        if total_stage1 == 0:
            print("\n  ℹ️  Stage 1: 후보 없음. 분석 종료.")
            return []

        # ── Stage 2: Technical Relevance Score ────────────────────────────────
        _print_stage_banner("Stage 2: Technical Relevance Score (임계값 ≥45점)")
        stage2_results = run_stage2(
            cliff_patent,
            substitute_candidates,
            lifecycle_ext_candidates,
            db,
            client=None,     # OpenAI 환경변수 자동 사용
        )
        print(f"  → {len(stage2_results)}건 통과")

        if not stage2_results:
            print("\n  ℹ️  Stage 2: 통과 후보 없음. 분석 종료.")
            return []

        # dict → (Patent, tech_score) 변환 + opportunity_type 맵
        stage2_tuples    = _stage2_to_tuples(stage2_results)
        opp_type_map     = _build_opportunity_type_map(stage2_results)

        # ── Stage 3: Commercial Score ─────────────────────────────────────────
        _print_stage_banner("Stage 3: Commercial Score (임계값 ≥50점)")
        stage3_results = stage3_filter(
            stage2_tuples, cliff_patent, db,
        )
        print(f"  → {len(stage3_results)}건 통과")

        if not stage3_results:
            print("\n  ℹ️  Stage 3: 통과 후보 없음. 분석 종료.")
            return []

        # Stage 3 통과 특허 목록
        stage3_patents = [p for p, _, _ in stage3_results]

        # ── [CSV 생성 전용 모드] ──────────────────────────────────────────────
        if args.generate_csv_only:
            # 임시 enrichment_map 으로 미확보 기업 목록 추출
            enrichment_map = build_enrichment_map(stage3_patents, db)
            unresolved = get_unresolved_companies(enrichment_map)
            csv_content = generate_enrichment_csv(
                args.cliff_patent_id, unresolved
            )
            out_path = Path(args.csv_output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(csv_content, encoding="utf-8")
            print(f"\n  ✅  보강 CSV 템플릿 저장 완료: {out_path}")
            print(f"      (재무 데이터 없는 기업 {len(unresolved)}개)")
            print(f"\n  ℹ️  CSV 작성 후 --enrichment-csv 옵션으로 재실행하세요.")
            return []

        # ── Human-in-the-Loop: 재무 데이터 보강 ──────────────────────────────
        _print_stage_banner("[보강] 재무 데이터 (yfinance / manual CSV / proxy)")
        manual_csv: dict | None = None
        if args.enrichment_csv:
            csv_path = Path(args.enrichment_csv)
            if csv_path.exists():
                manual_csv = load_manual_csv(csv_path)
                print(f"  → 수동 CSV 로드: {len(manual_csv)}개 기업")
            else:
                logger.warning("enrichment CSV 파일 없음: {}", csv_path)
                print(f"  ⚠️  CSV 파일 미발견: {csv_path} → Proxy 모드로 진행")

        enrichment_map = build_enrichment_map(
            stage3_patents, db,
            manual_csv=manual_csv,
        )

        # 미확보 기업 안내
        unresolved = get_unresolved_companies(enrichment_map)
        yfinance_cnt = sum(
            1 for v in enrichment_map.values()
            if v["valuation_source"] == "yfinance"
        )
        manual_cnt = sum(
            1 for v in enrichment_map.values()
            if v["valuation_source"] == "manual_csv"
        )
        proxy_cnt = len(enrichment_map) - yfinance_cnt - manual_cnt

        print(f"  → yfinance={yfinance_cnt}건, manual_csv={manual_cnt}건, "
              f"proxy={proxy_cnt}건")

        if unresolved and not args.enrichment_csv:
            print(f"\n  ⚠️  재무 데이터 없는 기업 {len(unresolved)}개 (Proxy 모드):")
            for co in unresolved[:10]:
                print(f"      · {co.name}")
            if len(unresolved) > 10:
                print(f"      ... 외 {len(unresolved) - 10}개")
            print(f"\n  💡  TIP: --generate-csv-only 로 CSV 템플릿을 생성한 뒤")
            print(f"           PitchBook 데이터를 채워 --enrichment-csv 로 재실행하세요.")

        # ── Stage 4: Strategic Score ──────────────────────────────────────────
        _print_stage_banner("Stage 4: Strategic Score (전략 적합성)")
        stage4_results = stage4_score_all(
            stage3_results, cliff_patent, db,
            enrichment_map=enrichment_map,
        )
        print(f"  → {len(stage4_results)}건 점수 산출")

        # ── Stage 5: Final Ranking ────────────────────────────────────────────
        _print_stage_banner(f"Stage 5: Final Ranking → Top-{args.top_n}")
        ranked = rank_opportunities(
            stage4_results,
            cliff_patent,
            db,
            opportunity_type_map=opp_type_map,
            enrichment_map=enrichment_map,
            top_n=args.top_n,
        )

        # opportunity_type 필터 적용
        ranked_filtered = _filter_by_type(ranked, args.type)
        print(f"  → {len(ranked_filtered)}건 선정 (type={args.type})")

        # ── 결과 출력 ─────────────────────────────────────────────────────────
        _print_results_table(ranked_filtered)
        _print_recommendations(ranked_filtered, top=min(3, len(ranked_filtered)))

        # ── DB 저장 (선택) ────────────────────────────────────────────────────
        if args.save_to_db and ranked_filtered:
            _print_stage_banner("[저장] DB 저장")
            saved = persist_opportunities(ranked_filtered, db)
            db.commit()
            print(f"  → {saved}건 저장 완료 (licensing_opportunities 테이블)")

        return ranked_filtered

    except KeyboardInterrupt:
        print("\n\n  ⏹  사용자 중단.")
        return []
    except Exception:
        logger.exception("파이프라인 실행 중 오류")
        raise
    finally:
        db.close()


# ─── CLI 진입점 ───────────────────────────────────────────────────────────────

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="find_opportunities",
        description=(
            "Patent Cliff Licensing Opportunity Finder\n"
            "Stage 1~5 전체 파이프라인을 실행하여 Top-N 후보 특허를 랭킹합니다."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            예시:
              python scripts/find_opportunities.py --cliff-patent-id US6090382
              python scripts/find_opportunities.py --cliff-patent-id US6090382 --top-n 10 --save-to-db
              python scripts/find_opportunities.py --cliff-patent-id US6090382 --generate-csv-only
        """),
    )

    # 필수 인자
    parser.add_argument(
        "--cliff-patent-id",
        required=True,
        metavar="PATENT_ID",
        help="분석 대상 cliff patent ID (예: US6090382)",
    )

    # 선택 인자
    parser.add_argument(
        "--top-n",
        type=int,
        default=5,
        metavar="N",
        help="반환할 상위 후보 수 (기본값: 5, 범위: 1~50)",
    )
    parser.add_argument(
        "--type",
        choices=["lifecycle_ext", "substitute", "all"],
        default="all",
        metavar="TYPE",
        help="기회 유형 필터: lifecycle_ext / substitute / all (기본값: all)",
    )
    parser.add_argument(
        "--enrichment-csv",
        metavar="CSV_PATH",
        help="수동 재무 데이터 CSV 경로 (PitchBook 등에서 작성)",
    )
    parser.add_argument(
        "--generate-csv-only",
        action="store_true",
        help="Stage 3 까지 실행 후 보강 CSV 템플릿만 생성하고 종료",
    )
    parser.add_argument(
        "--csv-output",
        metavar="OUTPUT_PATH",
        default="data/enrichment_{cliff_patent_id}.csv",
        help="CSV 템플릿 저장 경로 (--generate-csv-only 와 함께 사용)",
    )
    parser.add_argument(
        "--save-to-db",
        action="store_true",
        help="최종 랭킹 결과를 DB 에 저장 (licensing_opportunities 테이블)",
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

    # 인자 유효성 검사
    if not (1 <= args.top_n <= 50):
        parser.error(f"--top-n 는 1~50 범위여야 합니다. (입력값: {args.top_n})")

    # csv_output 경로에 cliff_patent_id 치환
    args.csv_output = args.csv_output.replace(
        "{cliff_patent_id}", args.cliff_patent_id
    )

    # 로그 레벨 설정
    if not args.verbose:
        logger.remove()
        logger.add(sys.stderr, level="INFO",
                   format="<green>{time:HH:mm:ss}</green> | <level>{level:<7}</level> | {message}")

    run_pipeline(args)


if __name__ == "__main__":
    main()
