"""상장 여부 검증 스크립트.

DB의 companies 테이블에 대해:
1. 상장사 (stock_code 있음) → yfinance로 시총 조회 가능 여부 확인
2. 비상장 → 동일 종목코드가 없지만 실제 상장된 기업이 있을 수 있음을 경고

Usage:
    python scripts/verify_listing.py           # 전체 검증 (읽기 전용)
    python scripts/verify_listing.py --fix     # 검증 후 DB 자동 수정 (stock_code 불일치만)

종료 코드:
    0 = 이상 없음
    1 = 불일치 발견 (--fix 없이 실행 시)
"""
import os
import sys
import time
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg2://byngsk@localhost/patent_cliff")

from dotenv import load_dotenv
load_dotenv(ROOT / "config" / ".env")
load_dotenv(ROOT / ".env")

import yfinance as yf
from sqlalchemy import text
from src.db.connection import SessionLocal

# KRX 거래소 suffix 목록 (순서대로 시도)
_KR_SUFFIXES = [".KS", ".KQ"]

# KONEX 상장 종목 화이트리스트 (yfinance 미지원 → 이슈로 보고하지 않음)
# KONEX는 중소기업 전용 장외에 가까운 시장으로, yfinance에 데이터가 없음
_KNOWN_KONEX_CODES: set[str] = {"283100"}  # 노보믹스


def _yfinance_market_cap(ticker: str) -> float | None:
    """yfinance로 시총 조회. 실패 시 None 반환."""
    try:
        info = yf.Ticker(ticker).fast_info
        mc = getattr(info, "market_cap", None)
        return float(mc) if mc and mc > 0 else None
    except Exception:
        return None


def _check_stock_code(code: str) -> tuple[bool, str | None]:
    """종목코드로 yfinance 조회. (조회성공여부, 사용된티커)"""
    # suffix 중복 방지
    base = code
    for s in _KR_SUFFIXES:
        if base.upper().endswith(s):
            base = base[: -len(s)]
            break

    for suffix in _KR_SUFFIXES:
        ticker = f"{base}{suffix}"
        cap = _yfinance_market_cap(ticker)
        if cap is not None:
            return True, ticker

    # fallback: 원본 코드 그대로
    cap = _yfinance_market_cap(base)
    if cap is not None:
        return True, base

    return False, None


def run_verify(fix: bool = False) -> int:
    db = SessionLocal()
    issues: list[dict] = []

    try:
        rows = db.execute(text("""
            SELECT company_id, name, company_type, is_listed, stock_code
            FROM companies
            WHERE country = 'KR'
            ORDER BY company_type, name
        """)).fetchall()

        print(f"\n{'='*60}")
        print(f"  상장 여부 검증  (총 {len(rows)}개 기업)")
        print(f"{'='*60}")

        listed_ok = 0
        listed_fail = 0
        unlisted_no_code = 0

        for company_id, name, company_type, is_listed, stock_code in rows:
            # ── 상장사 검증 ────────────────────────────────────────────
            if company_type == "상장사":
                if not stock_code:
                    issues.append({
                        "company_id": company_id,
                        "name": name,
                        "issue": "상장사이지만 stock_code 없음",
                        "fix": None,
                    })
                    print(f"  ⚠️  {name} ({company_id}): 상장사이지만 stock_code 없음")
                    listed_fail += 1
                    continue

                ok, ticker = _check_stock_code(stock_code)
                time.sleep(0.2)  # rate limit 방지

                if ok:
                    print(f"  ✅ {name} [{stock_code}] → {ticker}")
                    listed_ok += 1
                elif stock_code in _KNOWN_KONEX_CODES:
                    print(f"  ℹ️  {name} [{stock_code}]: KONEX 상장 (yfinance 미지원, 정상)")
                    listed_ok += 1
                else:
                    issues.append({
                        "company_id": company_id,
                        "name": name,
                        "issue": f"stock_code={stock_code} yfinance 조회 실패 (상장 폐지? 코드 오류?)",
                        "fix": None,
                    })
                    print(f"  ❌ {name} [{stock_code}]: yfinance 조회 실패")
                    listed_fail += 1

            # ── 비상장 / 외국계 / 대학기관 ─────────────────────────────
            elif company_type in ("비상장", "외국계", "대학기관"):
                if stock_code:
                    # stock_code가 있는데 비상장? 확인 필요
                    ok, ticker = _check_stock_code(stock_code)
                    time.sleep(0.2)
                    if ok:
                        issues.append({
                            "company_id": company_id,
                            "name": name,
                            "issue": f"{company_type}이지만 stock_code={stock_code} 조회 성공 → 상장사로 변경 필요",
                            "fix": ("UPDATE", company_id, "상장사", True, stock_code),
                        })
                        print(f"  ⚠️  {name} [{stock_code}]: {company_type}이지만 yfinance 조회 성공 → 상장사 가능성")
                    else:
                        unlisted_no_code += 1
                else:
                    unlisted_no_code += 1

        print(f"\n{'─'*60}")
        print(f"  상장사 검증: {listed_ok}개 OK / {listed_fail}개 실패")
        print(f"  비상장·외국계·대학기관: {unlisted_no_code}개 (stock_code 없음 — 수동 확인 필요)")
        print(f"  발견된 이슈: {len(issues)}개")

        if issues:
            print(f"\n{'─'*60}")
            print("  이슈 목록:")
            for i, iss in enumerate(issues, 1):
                print(f"  {i}. [{iss['company_id']}] {iss['name']}: {iss['issue']}")

            if fix:
                print(f"\n  --fix 모드: 자동 수정 적용 중...")
                fixed = 0
                for iss in issues:
                    if iss["fix"] and iss["fix"][0] == "UPDATE":
                        _, cid, new_type, new_listed, new_code = iss["fix"]
                        db.execute(text("""
                            UPDATE companies
                            SET company_type=:ct, is_listed=:il, updated_at=NOW()
                            WHERE company_id=:cid
                        """), {"ct": new_type, "il": new_listed, "cid": cid})
                        print(f"    수정: {cid} → {new_type}")
                        fixed += 1
                db.commit()
                print(f"  {fixed}개 자동 수정 완료.")
            else:
                print("\n  --fix 플래그로 재실행하면 자동 수정 가능한 항목을 처리합니다.")

        print(f"{'='*60}\n")
        return 1 if (issues and not fix) else 0

    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="KR 기업 상장 여부 검증")
    parser.add_argument("--fix", action="store_true", help="자동 수정 가능한 이슈를 DB에 반영")
    args = parser.parse_args()
    sys.exit(run_verify(fix=args.fix))
