"""KIPRIS API 연동 모듈.

한국 특허정보원(KIPRIS) API를 통해 한국 등록 특허 및
출원인(기업) 정보를 수집한다.
- API KEY 기반 인증 (한국특허정보원 무료 제공)
- API 문서: https://www.kipris.or.kr/khome/openApiService/main.do
- 응답 형식: XML (xmltodict로 파싱)
"""
import time
import hashlib
from datetime import date
from typing import Optional
import httpx
import xmltodict
from loguru import logger
from tenacity import retry, stop_after_attempt, wait_exponential, RetryError
from sqlalchemy.orm import Session
from ..db.models import Patent, Company

KIPRIS_BASE_URL = "http://plus.kipris.or.kr/openapi/rest"
RATE_LIMIT_DELAY = 0.3  # 초당 ~3건


class KiprisClient:
    """KIPRIS REST API 클라이언트 (XML 응답 파싱)."""

    def __init__(self, api_key: str):
        self.api_key = api_key

    def _params(self, **kwargs) -> dict:
        return {"accessKey": self.api_key, **kwargs}

    def _get_xml(self, url: str, params: dict) -> dict:
        """HTTP GET 후 XML → dict 변환. 오류 응답이면 빈 dict 반환."""
        time.sleep(RATE_LIMIT_DELAY)
        resp = httpx.get(url, params=params, timeout=30, follow_redirects=False)
        # 302 리다이렉트(code400.jsp 등)는 결과 없음으로 처리
        if resp.is_redirect or resp.status_code in (301, 302, 303, 307, 308):
            logger.debug(f"KIPRIS 리다이렉트 → 결과 없음: {resp.headers.get('location', '')}")
            return {}
        resp.raise_for_status()
        data = xmltodict.parse(resp.text)
        # 신규 API: resultCode가 비어있으면 성공, 값이 있으면 에러
        result_code = (
            data.get("response", {})
            .get("header", {})
            .get("resultCode", "")
        ) or ""
        if result_code.strip():
            result_msg = (
                data.get("response", {})
                .get("header", {})
                .get("resultMsg", "")
            )
            logger.debug(f"KIPRIS 오류 응답 [{result_code}]: {result_msg}")
            return {}
        return data

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    def search_patents_by_assignee(self, assignee_name: str, page: int = 1) -> dict:
        """출원인명으로 한국 특허를 검색한다."""
        url = f"{KIPRIS_BASE_URL}/patUtiModInfoSearchSevice/applicantNameSearchInfo"
        return self._get_xml(url, self._params(
            applicant=assignee_name,
            pageNo=page,
            numOfRows=30,
        ))

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    def get_patent_detail(self, application_number: str) -> dict:
        """출원번호로 특허 상세 정보를 조회한다."""
        url = f"{KIPRIS_BASE_URL}/patUtiModInfoSearchSevice/applicationNumberSearchInfo"
        return self._get_xml(url, self._params(
            applicationNumber=application_number,
            pageNo=1,
            numOfRows=1,
        ))

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    def search_by_ipc(self, ipc_code: str, page: int = 1) -> dict:
        """IPC 분류로 한국 특허를 검색한다."""
        url = f"{KIPRIS_BASE_URL}/patUtiModInfoSearchSevice/ipcSearchInfo"
        return self._get_xml(url, self._params(
            ipcNumber=ipc_code,
            pageNo=page,
            numOfRows=30,
        ))

    def parse_search_results(self, data: dict) -> list[dict]:
        """xmltodict 변환 결과에서 특허 목록을 추출한다."""
        if not data:
            return []
        try:
            items_block = (
                data.get("response", {})
                .get("body", {})
                .get("items", {})
            )
            if not items_block:
                return []
            items = items_block.get("PatentUtilityInfo", [])
            if items is None:
                return []
            if isinstance(items, dict):
                items = [items]
            return items
        except Exception as e:
            logger.debug(f"parse_search_results 오류: {e}")
            return []

    def get_total_count(self, data: dict) -> int:
        """전체 결과 수를 반환한다."""
        if not data:
            return 0
        try:
            return int(
                data.get("response", {})
                .get("body", {})
                .get("items", {})
                .get("TotalSearchCount", 0) or 0
            )
        except Exception:
            return 0

    def upsert_korean_patents(self, db: Session, patents_data: list[dict]) -> int:
        """파싱된 한국 특허 데이터를 DB에 저장한다."""
        count = 0
        for item in patents_data:
            # 신규 API: PascalCase 필드명
            appl_no = str(item.get("ApplicationNumber", "") or "").strip()
            if not appl_no:
                continue

            patent_id = f"KR{appl_no}"
            existing = db.get(Patent, patent_id)
            patent = existing or Patent(patent_id=patent_id)

            patent.assignee = str(item.get("Applicant", "") or "").strip()
            patent.country = "KR"

            # IPC 분류
            ipc_str = str(item.get("InternationalpatentclassificationNumber", "") or "").strip()
            if ipc_str:
                patent.ipc_codes = [c.strip() for c in ipc_str.split("|") if c.strip()]

            # 등록일 기준 만료일 계산 (등록일 + 20년)
            reg_date = str(item.get("RegistrationDate", "") or "").strip()
            if reg_date and len(reg_date) == 8:
                try:
                    patent.expiry_date_nominal = date(
                        int(reg_date[:4]) + 20,
                        int(reg_date[4:6]),
                        int(reg_date[6:8]),
                    )
                    patent.expiry_date_effective = patent.expiry_date_nominal
                except ValueError:
                    pass

            # 발명 명칭
            title = str(item.get("InventionName", "") or "").strip()
            if title and hasattr(patent, "title"):
                patent.title = title

            if not existing:
                db.add(patent)
            count += 1

        db.commit()
        return count

    def upsert_company_from_patent(self, db: Session, item: dict) -> Optional[Company]:
        """특허 출원인 정보에서 기업 정보를 생성한다."""
        assignee = str(item.get("Applicant", "") or "").strip()
        if not assignee:
            return None

        company_id = f"KR-{hashlib.md5(assignee.encode()).hexdigest()[:12]}"
        existing = db.get(Company, company_id)
        if existing:
            return existing

        company = Company(
            company_id=company_id,
            name=assignee,
            country="KR",
            company_type="unknown",
        )
        db.add(company)
        db.commit()
        return company


def collect_korean_patents(db: Session, client: KiprisClient) -> int:
    """EPO로 수집된 assignee 목록 기반으로 한국 특허를 수집한다. (레거시)

    전략:
    1. DB에서 assignee가 있는 US 특허의 unique assignee 목록을 추출한다.
    2. 각 assignee 이름으로 KIPRIS를 검색해 한국 특허를 수집한다.
    3. 페이지당 30건, 최대 3페이지(90건)까지 수집한다.
    """
    from ..db.models import Patent as PatentModel

    rows = (
        db.query(PatentModel.assignee)
        .filter(
            PatentModel.assignee.isnot(None),
            PatentModel.country == "US",
        )
        .distinct()
        .all()
    )
    assignees = [r[0].strip() for r in rows if r[0] and r[0].strip()]
    logger.info(f"KIPRIS 검색 대상 assignee: {len(assignees)}개")

    total_saved = 0
    for idx, assignee in enumerate(assignees):
        try:
            raw = client.search_patents_by_assignee(assignee, page=1)
            if not raw:
                continue

            items = client.parse_search_results(raw)
            if not items:
                continue

            saved = client.upsert_korean_patents(db, items)
            total_saved += saved

            # 추가 페이지 수집 (최대 3페이지)
            total_count = client.get_total_count(raw)
            if total_count > 30:
                for page in range(2, min(4, (total_count // 30) + 2)):
                    raw2 = client.search_patents_by_assignee(assignee, page=page)
                    items2 = client.parse_search_results(raw2)
                    if not items2:
                        break
                    total_saved += client.upsert_korean_patents(db, items2)

            if (idx + 1) % 20 == 0:
                logger.info(f"  {idx + 1}/{len(assignees)} assignee 처리 ({total_saved}건 저장)")

        except RetryError:
            logger.warning(f"재시도 초과: {assignee}")
        except Exception as e:
            logger.debug(f"KIPRIS 검색 실패 [{assignee}]: {e}")
            continue

    logger.info(f"KIPRIS 수집 완료: 총 {total_saved}건 저장")
    return total_saved


def collect_patents_for_kr_companies(db: Session, client: KiprisClient) -> int:
    """companies 테이블의 국내 기업을 대상으로 KIPRIS 특허를 수집한다.

    기존 collect_korean_patents()가 US Big Pharma assignee 이름으로 검색하던 문제를
    해결한 버전. companies 테이블의 KR 기업명으로 직접 검색하여,
    Licensing Opportunity Finder의 후보 풀(KR 특허)을 채운다.

    전략:
    1. companies 테이블에서 country='KR' 기업 목록 조회
    2. 각 기업명(한글/영문)으로 KIPRIS 검색
    3. 페이지당 30건, 최대 5페이지(150건)까지 수집
    4. 기존 KR 특허와 중복 시 upsert(assignee 갱신)
    """
    from ..db.models import Company

    kr_companies = (
        db.query(Company)
        .filter(Company.country == "KR")
        .all()
    )
    logger.info(f"KIPRIS 검색 대상 국내 기업: {len(kr_companies)}개")

    total_saved = 0
    for idx, company in enumerate(kr_companies):
        try:
            # 1차: 한글명(또는 등록명)으로 검색
            search_name = company.name
            raw = client.search_patents_by_assignee(search_name, page=1)
            items = client.parse_search_results(raw) if raw else []

            # 2차: 결과 없고 영문명이 다를 경우 name_en으로 재시도
            if not items and company.name_en and company.name_en != company.name:
                search_name = company.name_en
                logger.debug(f"  [{company.name}] 한글명 결과 없음 → 영문명 재시도: {search_name}")
                raw = client.search_patents_by_assignee(search_name, page=1)
                items = client.parse_search_results(raw) if raw else []

            if not items:
                logger.debug(f"  [{company.name}] 특허 없음 (한글+영문 모두 결과 없음)")
                continue

            saved = client.upsert_korean_patents(db, items)
            total_saved += saved

            # 추가 페이지 수집 (최대 5페이지)
            total_count = client.get_total_count(raw)
            if total_count > 30:
                for page in range(2, min(6, (total_count // 30) + 2)):
                    raw2 = client.search_patents_by_assignee(search_name, page=page)
                    items2 = client.parse_search_results(raw2)
                    if not items2:
                        break
                    total_saved += client.upsert_korean_patents(db, items2)

            logger.info(
                f"  [{idx + 1}/{len(kr_companies)}] {company.name}"
                f"{f' ({search_name})' if search_name != company.name else ''}: "
                f"총 {total_count}건 중 수집 완료"
            )

        except RetryError:
            logger.warning(f"재시도 초과: {company.name}")
        except Exception as e:
            logger.debug(f"KIPRIS 검색 실패 [{company.name}]: {e}")
            continue

    logger.info(f"KIPRIS KR 기업 수집 완료: 총 {total_saved}건 저장")
    return total_saved
