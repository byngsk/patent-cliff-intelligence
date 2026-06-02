"""Espacenet OPS API 연동 모듈.

EPO Open Patent Services API를 통해 특허 메타데이터, IPC/CPC 분류,
인용 관계를 수집한다.
- OAuth 2.0 인증: https://ops.epo.org/
- 무료 할당량: 6,000 req/hr
- API 문서: https://www.epo.org/en/searching-for-patents/data/web-services/ops
"""
import time
from datetime import datetime, date
from typing import Optional
import httpx
from loguru import logger
from tenacity import retry, stop_after_attempt, wait_exponential, RetryError

OPS_TOKEN_URL = "https://ops.epo.org/3.2/auth/accesstoken"
OPS_BASE_URL = "https://ops.epo.org/3.2/rest-services"
RATE_LIMIT_DELAY = 0.6  # 6000 req/hr = 100 req/min = ~0.6s per request


class EspacenetClient:
    """Espacenet OPS API 클라이언트."""

    def __init__(self, client_id: str, client_secret: str):
        self.client_id = client_id
        self.client_secret = client_secret
        self._token: Optional[str] = None
        self._token_expires_at: float = 0

    def _get_token(self) -> str:
        """OAuth 2.0 토큰을 획득하거나 갱신한다."""
        if self._token and time.time() < self._token_expires_at - 60:
            return self._token

        resp = httpx.post(
            OPS_TOKEN_URL,
            data={"grant_type": "client_credentials"},
            auth=(self.client_id, self.client_secret),
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        self._token = data["access_token"]
        self._token_expires_at = time.time() + int(data.get("expires_in", 1200))
        logger.debug("EPO token refreshed")
        return self._token

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self._get_token()}",
            "Accept": "application/json",
        }

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=30))
    def get_patent_detail(self, patent_number: str) -> Optional[dict]:
        """특허 번호로 상세 정보를 조회한다.
        patent_number: US7234567B2 형태
        """
        time.sleep(RATE_LIMIT_DELAY)
        # Normalize: US7234567B2 → epodoc format
        epodoc = patent_number.replace("US", "US.")

        url = f"{OPS_BASE_URL}/published-data/publication/epodoc/{epodoc}/biblio"
        try:
            resp = httpx.get(url, headers=self._headers(), timeout=30)
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 403:
                logger.warning("Rate limit hit, sleeping 60s")
                time.sleep(60)
                raise
            raise

    def parse_patent_detail(self, data: dict) -> dict:
        """API 응답에서 필요한 필드를 추출한다."""
        result = {
            "ipc_codes": [],
            "cpc_codes": [],
            "assignee": None,
            "filing_date": None,
            "abstract": None,
        }

        try:
            doc = (
                data.get("ops:world-patent-data", {})
                .get("exchange-documents", {})
                .get("exchange-document", {})
            )
            if isinstance(doc, list):
                doc = doc[0]

            bib_data = doc.get("bibliographic-data", {})

            # IPC 분류 — text는 {"$": "A61K  31/655 ..."} 구조
            ipc_section = bib_data.get("classifications-ipcr", {}).get("classification-ipcr", [])
            if isinstance(ipc_section, dict):
                ipc_section = [ipc_section]
            result["ipc_codes"] = [
                c["text"]["$"].split()[0]  # 예: "A61K"
                for c in ipc_section
                if isinstance(c.get("text"), dict) and c["text"].get("$")
            ]

            # 출원인 — epodoc 포맷 우선 사용
            applicants = bib_data.get("parties", {}).get("applicants", {}).get("applicant", [])
            if isinstance(applicants, dict):
                applicants = [applicants]
            for ap in applicants:
                if ap.get("@data-format") == "epodoc":
                    name = ap.get("applicant-name", {}).get("name", {}).get("$", "")
                    # "[US]" 같은 국가 코드 제거
                    result["assignee"] = name.split("\u2002")[0].strip()
                    break
            # epodoc 없으면 original 사용
            if not result["assignee"] and applicants:
                result["assignee"] = (
                    applicants[0].get("applicant-name", {}).get("name", {}).get("$", "")
                )

            # 출원일 — epodoc document-id에서 date 추출
            doc_ids = bib_data.get("application-reference", {}).get("document-id", [])
            if isinstance(doc_ids, dict):
                doc_ids = [doc_ids]
            for did in doc_ids:
                if did.get("@document-id-type") == "epodoc":
                    result["filing_date"] = did.get("date", {}).get("$")
                    break

        except Exception as e:
            logger.debug(f"Parse error: {e}")

        return result

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=30))
    def get_forward_citations(self, patent_number: str, limit: int = 50) -> list[str]:
        """해당 특허를 인용하는 최근 특허 목록을 반환한다."""
        time.sleep(RATE_LIMIT_DELAY)
        epodoc = patent_number.replace("US", "US.")
        url = f"{OPS_BASE_URL}/published-data/publication/epodoc/{epodoc}/citations"
        try:
            resp = httpx.get(url, headers=self._headers(), timeout=30, params={"q": ""})
            if resp.status_code == 404:
                return []
            resp.raise_for_status()
            data = resp.json()

            citations = []
            cite_section = (
                data.get("ops:world-patent-data", {})
                .get("ops:citation-response", {})
                .get("ops:search-result", {})
                .get("ops:publication-reference", [])
            )
            if isinstance(cite_section, dict):
                cite_section = [cite_section]

            for ref in cite_section[:limit]:
                doc_ids = ref.get("document-id", [])
                if isinstance(doc_ids, dict):
                    doc_ids = [doc_ids]
                for did in doc_ids:
                    if did.get("@document-id-type") == "epodoc":
                        pn = did.get("doc-number", {}).get("$", "")
                        if pn:
                            citations.append(pn)
                            break
            return citations

        except httpx.HTTPStatusError as e:
            if e.response.status_code == 403:
                time.sleep(60)
                raise
            return []

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=30))
    def search_by_cpc(self, cpc_code: str, years_back: int = 5, limit: int = 100) -> list[str]:
        """특정 CPC 분류의 최근 특허를 검색한다."""
        time.sleep(RATE_LIMIT_DELAY)
        from_year = datetime.now().year - years_back
        query = f"cpc={cpc_code} AND filing-date>={from_year}0101"
        url = f"{OPS_BASE_URL}/published-data/search"
        try:
            resp = httpx.get(
                url,
                headers=self._headers(),
                params={"q": query, "Range": f"1-{min(limit, 100)}"},
                timeout=30,
            )
            if resp.status_code == 404:
                return []
            resp.raise_for_status()
            data = resp.json()

            results = (
                data.get("ops:world-patent-data", {})
                .get("ops:biblio-search", {})
                .get("ops:search-result", {})
                .get("ops:publication-reference", [])
            )
            if isinstance(results, dict):
                results = [results]

            patent_numbers = []
            for ref in results:
                doc_ids = ref.get("document-id", [])
                if isinstance(doc_ids, dict):
                    doc_ids = [doc_ids]
                for did in doc_ids:
                    if did.get("@document-id-type") == "epodoc":
                        pn = did.get("doc-number", {}).get("$", "")
                        if pn:
                            patent_numbers.append(pn)
                            break
            return patent_numbers

        except Exception as e:
            logger.debug(f"CPC search error: {e}")
            return []


def enrich_patents_from_epo(db, client: "EspacenetClient", batch_size: int = 500) -> int:
    """DB의 미국 특허에 EPO 메타데이터(출원인, IPC, 출원일)를 보강한다.

    assignee가 NULL인 특허를 대상으로 EPO OPS API를 호출해 메타데이터를 채운다.
    Returns: 업데이트된 특허 수
    """
    from sqlalchemy import text
    from ..db.models import Patent

    # assignee 없는 US 특허만 대상
    patents = (
        db.query(Patent)
        .filter(Patent.assignee.is_(None), Patent.country == "US")
        .limit(batch_size)
        .all()
    )

    if not patents:
        logger.info("EPO 보강 대상 특허 없음")
        return 0

    logger.info(f"EPO 메타데이터 보강 시작: {len(patents)}건")
    updated = 0

    for i, patent in enumerate(patents):
        try:
            raw = client.get_patent_detail(patent.patent_id)
            if not raw:
                continue
            parsed = client.parse_patent_detail(raw)

            if parsed.get("assignee"):
                patent.assignee = parsed["assignee"]
            if parsed.get("ipc_codes"):
                patent.ipc_codes = parsed["ipc_codes"]
            if parsed.get("filing_date"):
                try:
                    from datetime import datetime
                    patent.filing_date = datetime.strptime(parsed["filing_date"], "%Y%m%d").date()
                except Exception:
                    pass

            db.add(patent)
            updated += 1

            if (i + 1) % 50 == 0:
                db.commit()
                logger.info(f"  {i+1}/{len(patents)} 처리 완료 ({updated}건 업데이트)")

        except RetryError:
            logger.warning(f"재시도 초과: {patent.patent_id}")
        except Exception as e:
            logger.debug(f"EPO 조회 실패 {patent.patent_id}: {e}")

    db.commit()
    logger.info(f"EPO 보강 완료: {updated}/{len(patents)}건 업데이트")
    return updated
