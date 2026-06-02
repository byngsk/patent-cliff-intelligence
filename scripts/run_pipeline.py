"""전체 데이터 수집 파이프라인 실행 스크립트."""
import sys
import argparse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / "config" / ".env")

from loguru import logger
import os
from src.db.connection import SessionLocal, init_db
from src.ingestion import fda_orange_book
from src.ingestion.espacenet import EspacenetClient, enrich_patents_from_epo
from src.ingestion.kipris import KiprisClient, collect_patents_for_kr_companies
from src.analysis import patent_expiry, cliff_scorer


def main(args):
    logger.info("=== Patent Cliff Intelligence Pipeline ===")
    init_db()
    db = SessionLocal()
    data_dir = Path("./data")
    data_dir.mkdir(exist_ok=True)

    try:
        if args.step in ("all", "fda"):
            logger.info("Step 1: FDA Orange Book 수집")
            stats = fda_orange_book.run(db, data_dir, force_download=args.force)
            logger.info(f"FDA 결과: {stats}")

        if args.step in ("all", "expiry"):
            logger.info("Step 2: 특허 만료일 계산")
            updated = patent_expiry.update_expiry_dates(db)
            logger.info(f"만료일 업데이트: {updated}건")

        if args.step in ("all", "epo"):
            epo_key = os.getenv("EPO_CLIENT_ID")
            epo_secret = os.getenv("EPO_CLIENT_SECRET")
            if not epo_key or epo_key == "your_epo_client_id":
                logger.warning("EPO_CLIENT_ID가 설정되지 않았습니다. config/.env 파일을 확인하세요.")
            else:
                logger.info("Step EPO: Espacenet 특허 메타데이터 수집")
                client = EspacenetClient(epo_key, epo_secret)
                enriched = enrich_patents_from_epo(db, client)
                logger.info(f"EPO 수집 완료: {enriched}건 업데이트")

        if args.step in ("all", "kipris"):
            kipris_key = os.getenv("KIPRIS_API_KEY")
            if not kipris_key or kipris_key == "your_kipris_api_key":
                logger.warning("KIPRIS_API_KEY가 설정되지 않았습니다. config/.env 파일을 확인하세요.")
            else:
                logger.info("Step KIPRIS: 국내 기업(companies 테이블) 대상 한국 특허 수집")
                client = KiprisClient(kipris_key)
                collected = collect_patents_for_kr_companies(db, client)
                logger.info(f"KIPRIS 수집 완료: {collected}건 저장")

        if args.step in ("all", "cliff"):
            logger.info("Step 3: Patent Cliff Score 산출")
            result_df = cliff_scorer.compute_cliff_scores(db)
            if not result_df.empty:
                logger.info(f"Cliff Score 산출 완료: {len(result_df)}건")
                top5 = result_df.nlargest(5, "cliff_score")[["therapeutic_area", "year", "cliff_score", "priority"]]
                logger.info(f"\n{top5.to_string(index=False)}")

        if args.step in ("all", "ctgov_kr"):
            logger.info("Step CTGOV_KR: CT.gov × Cliff Matcher — 국내 투자 후보 기업 발굴")
            from src.ingestion.ctgov_cliff_matcher import run as ctgov_run
            kipris_key = os.getenv("KIPRIS_API_KEY")
            kipris_client = None
            if kipris_key and kipris_key != "your_kipris_api_key":
                kipris_client = KiprisClient(kipris_key)

            stats = ctgov_run(
                db,
                min_cliff_score=args.min_cliff_score,
                top_n_drugs=args.top_n_drugs,
                min_phase_order=args.min_phase_order,
                kipris_client=kipris_client,
            )
            logger.info(
                f"CT.gov KR 결과: "
                f"발굴={stats.get('discovered', 0)}개 기업, "
                f"신규={stats.get('inserted', 0)}개, "
                f"업데이트={stats.get('updated', 0)}개"
            )

        if args.step in ("link_patents",):
            logger.info("Step LINK_PATENTS: BB 약품 실제 US 특허번호 연결")
            from scripts.link_bb_to_real_patents import run as link_run
            stats = link_run(db, force=args.force)
            logger.info(
                f"특허 연결 결과: "
                f"소분자매칭={stats.get('drugs_matched', 0)}개, "
                f"특허연결={stats.get('patents_linked', 0)}개, "
                f"BBPAT삭제={stats.get('bbpat_deleted', 0)}개, "
                f"바이오로직발굴={stats.get('patents_found', 0)}개, "
                f"IPC규칙={stats.get('bbpat_fallback_ipc', 0)}개"
            )

        if args.step in ("kr_match",):
            logger.info("Step KR_MATCH: KR 특허 수집 + 기술 점수 산출")
            from scripts.find_kr_opportunities import run as kr_run
            kipris_key = os.getenv("KIPRIS_API_KEY")
            if not kipris_key or kipris_key == "your_kipris_api_key":
                logger.warning("KIPRIS_API_KEY 없음. config/.env 파일을 확인하세요.")
                kipris_client = None
            else:
                kipris_client = KiprisClient(kipris_key)

            stats = kr_run(
                db,
                kipris_client,
                top_n=args.top_n_per_patent,
                min_score=args.min_cliff_score,
            )
            logger.info(
                f"KR 매칭 결과: "
                f"IPC검색={stats.get('ipc_codes_searched', 0)}개, "
                f"KR특허={stats.get('kr_patents_found', 0)}개, "
                f"기회저장={stats.get('opportunities_saved', 0)}건"
            )

        logger.info("=== 파이프라인 완료 ===")

    except Exception as e:
        logger.error(f"Pipeline error: {e}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Patent Cliff 데이터 파이프라인")
    parser.add_argument(
        "--step",
        choices=["all", "fda", "expiry", "cliff", "epo", "kipris", "ctgov_kr",
                 "link_patents", "kr_match"],
        default="all",
        help="실행할 단계 (기본값: all)",
    )
    parser.add_argument("--force", action="store_true", help="기존 캐시 무시하고 재다운로드")
    parser.add_argument(
        "--min-cliff-score", type=float, default=50.0,
        help="CT.gov 검색 최소 cliff score (기본값: 50)",
    )
    parser.add_argument(
        "--top-n-drugs", type=int, default=100,
        help="CT.gov에서 검색할 상위 약물 수 (기본값: 100)",
    )
    parser.add_argument(
        "--min-phase-order", type=int, default=0,
        help="CT.gov 최소 임상 단계 (0=전체, 3=Phase1+, 4=Phase2+, 5=Phase3+, 기본값: 0)",
    )
    parser.add_argument(
        "--top-n-per-patent", type=int, default=10,
        help="cliff 특허당 저장할 최대 KR 기회 수 (kr_match 스텝, 기본값: 10)",
    )
    args = parser.parse_args()
    main(args)
