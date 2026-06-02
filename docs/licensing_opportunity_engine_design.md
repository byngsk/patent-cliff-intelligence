# 개량특허 기회 탐지 시스템 설계
## Patent Lifecycle Extension & Licensing Target Identification Engine

**프로젝트**: Patent Cliff Intelligence System
**작성**: Laplace Partners Inc.
**작성일**: 2026-03-12
**버전**: v1.0

---

## 목차

1. [문제 정의 및 비즈니스 목표](#1-문제-정의-및-비즈니스-목표)
2. [전체 시스템 아키텍처](#2-전체-시스템-아키텍처)
3. [4단계 필터링 알고리즘](#3-4단계-필터링-알고리즘)
4. [스코어링 모델 상세](#4-스코어링-모델-상세)
5. [데이터베이스 스키마 확장](#5-데이터베이스-스키마-확장)
6. [추가 데이터 소스](#6-추가-데이터-소스)
7. [신규 모듈 구조](#7-신규-모듈-구조)
8. [API 엔드포인트 설계](#8-api-엔드포인트-설계)
9. [대시보드 화면 설계](#9-대시보드-화면-설계)
10. [구현 로드맵](#10-구현-로드맵)
11. [기술 스택 및 의존성](#11-기술-스택-및-의존성)

---

## 1. 문제 정의 및 비즈니스 목표

### 1.1 핵심 질문

> *"대형 제약사의 주요 의약품 특허가 만료될 때,*
> *해당 대형사가 관심을 가질 만한 개량신약 또는 대체 약품 특허를 보유한*
> *스타트업 / 중소 제약사를 N개로 압축하여 제시하라. (기본값: 5, 설정 가능)"*

### 1.2 분석 흐름

```
ORIGINATOR DRUG (오리지널 약품)
        │
        │  특허 만료 예정 (cliff 탐지)
        ▼
대형 제약사의 매출 보호 수단 탐색
        │
        ├─ ① Lifecycle Extension (개량신약)  ◀━━ [탐지 대상 A]
        │    새 제형 / 새 투여경로 / 복합제 / 새 적응증
        │    ↳ 동일 활성성분 기반 개량형 특허 보유 기업 탐지
        │    ↳ 필터 기준: 제형(A61K 9/) · 투여기기(A61M) · 적응증(A61P) IPC
        │
        ├─ ② Follow-on 물질 특허
        │    구조 유사체 / 대사체 / 염 형태 / 바이오시밀러+
        │    (참고 정보로 수집, 별도 심층 평가는 Phase 2 이후)
        │
        └─ ③ 경쟁 대체 약품 인수 또는 라이센싱  ◀━━ [탐지 대상 B]
             ↳ 동일 MOA / 치료영역의 대체 약품 특허 보유 기업 탐지
             ↳ 필터 기준: IPC 오버랩 · 의미론적 유사도 · 인용 네트워크
```

> **본 시스템의 탐지 대상: ①과 ③을 모두 커버한다.**
> - **탐지 대상 A (Lifecycle Extension)**: 오리지널 약품의 수명 연장을 가능케 할 개량형 특허 보유 기업 → 大형사 입장에서 기존 브랜드 방어 수단 확보
> - **탐지 대상 B (Substitute Licensing)**: 만료 후 매출 공백을 대체할 신규 약품 후보 보유 기업 → 파이프라인 빠른 확충

### 1.3 최종 산출물

- 특허 만료 임박 약품별 **인수/라이센싱 후보 기업 Top N** (기본값: 5, 최대: 50)
- 각 기업에 대한 기술 유사도 · 상업성 · 전략 적합성 **복합 점수**
- **기회 유형 분류**:
  - `lifecycle_ext` — Lifecycle Extension (① 새 제형 · 새 투여경로 · 복합제 · 새 적응증)
  - `substitute`    — Substitute Licensing (③ 동일 MOA/치료영역 대체 약품)
- 딜 유형 추천 (M&A / Licensing-in / Co-development)
- 예상 거래 규모 및 접근 전략 메모

---

## 2. 전체 시스템 아키텍처

```
┌──────────────────────────────────────────────────────────────────┐
│                        INPUT LAYER                               │
│                                                                  │
│  ┌─────────────┐  ┌─────────────┐  ┌────────────────────────┐   │
│  │ FDA Orange  │  │  EPO / USPTO│  │  ClinicalTrials.gov    │   │
│  │ Book (✅)   │  │  Espacenet  │  │  (신규)                │   │
│  └─────────────┘  │  (✅)       │  └────────────────────────┘   │
│                   └─────────────┘                                │
│  ┌─────────────┐  ┌─────────────┐  ┌────────────────────────┐   │
│  │  KIPRIS     │  │  ChEMBL API │  │  OpenAlex API          │   │
│  │  (진행중)   │  │  (신규)     │  │  (논문 인용, 신규)     │   │
│  └─────────────┘  └─────────────┘  └────────────────────────┘   │
└──────────────────────────────┬───────────────────────────────────┘
                               │
┌──────────────────────────────▼───────────────────────────────────┐
│                    ANALYSIS ENGINE                                │
│                                                                  │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────┐    │
│  │ Stage 1  │  │ Stage 2  │  │ Stage 3  │  │   Stage 4    │    │
│  │ 후보군   │→ │ 기술     │→ │ 상업성   │→ │ 전략 적합성  │    │
│  │ 확장     │  │ 유사도   │  │ 평가     │  │ 평가         │    │
│  │          │  │          │  │          │  │              │    │
│  │~2,000건  │  │ ~200건   │  │  ~30건   │  │  Top N(기본5) │    │
│  └──────────┘  └──────────┘  └──────────┘  └──────────────┘    │
└──────────────────────────────┬───────────────────────────────────┘
                               │
┌──────────────────────────────▼───────────────────────────────────┐
│                       OUTPUT LAYER                               │
│                                                                  │
│   FastAPI REST Endpoints  │  Streamlit Dashboard  │  PDF Report  │
└──────────────────────────────────────────────────────────────────┘
```

---

## 3. 4단계 필터링 알고리즘

### Stage 1: 후보 특허 우주 확장 (Universe Building)

만료 임박 특허(cliff patent)를 기준으로 기술적으로 관련 있는 후보 특허 풀을 구성한다.

#### 필터 A: IPC 코드 기반 확장

```python
def expand_by_ipc(cliff_patent: Patent, db: Session) -> list[Patent]:
    """
    IPC 매칭 수준:
      Level 1 (Section/Class, 예: A61K)      → 매우 광범위, 가중치 낮음
      Level 2 (Subclass, 예: A61K 31/)       → 중간
      Level 3 (Group, 예: A61K 31/655)       → 좁음, 가중치 높음

    조건: 후보 특허 만료일 > cliff 만료일 + 3년
    """
    candidates = []
    for ipc in cliff_patent.ipc_codes:
        prefix_4 = ipc[:4]   # 예: A61K
        prefix_8 = ipc[:8]   # 예: A61K 31/

        # 4단계 매칭 (광범위)
        candidates += db.query(Patent).filter(
            Patent.ipc_codes.overlap([prefix_4 + "%"]),
            Patent.expiry_date_effective > cliff_patent.expiry_date_effective + timedelta(days=365*3),
            Patent.patent_id != cliff_patent.patent_id
        ).all()

    return deduplicate(candidates)
```

#### 필터 B: 작용기전(MOA) 기반 확장

```python
def expand_by_moa(cliff_patent: Patent, chembl_client: ChEMBLClient) -> list[str]:
    """
    ChEMBL에서 타겟 약품의 MOA를 조회한 뒤,
    같은 MOA 계열의 다른 약품 특허를 수집한다.

    예: adalimumab (Humira) → MOA: TNF-α inhibitor
        → 같은 MOA의 다른 특허: etanercept, certolizumab 등의
          개량형/바이오베터 특허
    """
    drug_info = chembl_client.get_drug_by_name(cliff_patent.drug_name)
    moa = drug_info.get("mechanism_of_action")      # 예: "TNF-alpha inhibitor"
    target_protein = drug_info.get("target_chembl_id")  # 예: CHEMBL1201572

    related_drugs = chembl_client.search_by_target(target_protein)
    return [d["patent_id"] for d in related_drugs]
```

#### 필터 C: 인용 네트워크 분석

```python
def expand_by_citation_network(cliff_patent: Patent, epo_client: EspacenetClient) -> list[str]:
    """
    1. cliff_patent를 직접 인용한 특허 (forward citations)
       → 기술적으로 이 특허에 기반한 개량 특허일 가능성 높음

    2. cliff_patent와 동일한 선행특허를 3개 이상 공유하는 특허
       (backward citation overlap)
       → 같은 기술 계보에서 출발한 병렬 개발
    """
    forward_cites = epo_client.get_citing_patents(cliff_patent.patent_id)
    common_prior_art = epo_client.get_common_prior_art_patents(
        cliff_patent.patent_id, min_overlap=3
    )
    return forward_cites + common_prior_art
```

#### 필터 D: 활성성분 기반 개량형 탐지 (탐지 대상 A 전용)

```python
LCE_IPC_PREFIXES = [
    "A61K 9/",   # 제형 (서방형, 나노, 리포솜, 패치 등)
    "A61M",      # 투여 기기 (흡입기, 자동주사기, 패치 등)
    "A61P",      # 치료 적응증 (새 적응증 확대)
]

LCE_KEYWORDS = [
    # 새 제형
    "sustained release", "extended release", "nanoparticle",
    "liposome", "microsphere", "film", "patch", "gel",
    # 새 투여경로
    "inhalation", "transdermal", "subcutaneous", "sublingual",
    "intranasal", "ophthalmic", "intravitreal",
    # 복합제
    "combination", "co-administration", "fixed-dose", "co-formulation",
    # 새 적응증
    "new indication", "use in treatment", "method of treating",
    "pediatric", "geriatric",
]

def expand_by_lifecycle_extension(
    cliff_patent: Patent, db: Session
) -> list[Patent]:
    """
    동일 활성성분명(drug_name)을 포함하면서
    제형·투여경로·복합제·적응증 관련 IPC 코드 또는 키워드를 가진
    개량형 특허를 탐지한다. (탐지 대상 A: ① Lifecycle Extension)

    조건:
      1. cliff_patent.drug_name 이 후보 특허 title/abstract 에 포함
      2. LCE IPC 접두사 중 하나 이상 포함  OR  LCE 키워드 2개 이상 포함
      3. 후보 특허 만료일 > cliff 만료일  (개량 효과가 남아있어야 함)

    예시:
      adalimumab (Humira) 만료 →
        "adalimumab" + A61K 9/ (나노제형) → 피하주사 주 1회 개량형 탐지
      metformin 만료 →
        "metformin" + "extended release" + "combination" → 복합 서방형 탐지
    """
    if not cliff_patent.drug_name:
        return []

    drug_name = cliff_patent.drug_name.lower()

    # Step 1: 활성성분명 포함 후보
    name_matches = db.query(Patent).filter(
        or_(
            func.lower(Patent.abstract).contains(drug_name),
            func.lower(Patent.title).contains(drug_name),
        ),
        Patent.expiry_date_effective > cliff_patent.expiry_date_effective,
        Patent.patent_id != cliff_patent.patent_id,
    ).all()

    # Step 2: LCE 신호 필터 (IPC 또는 키워드)
    results = []
    for pat in name_matches:
        text = f"{pat.title or ''} {pat.abstract or ''}".lower()
        ipc_hit = any(
            any(ipc.startswith(prefix) for ipc in (pat.ipc_codes or []))
            for prefix in LCE_IPC_PREFIXES
        )
        kw_hits = sum(1 for kw in LCE_KEYWORDS if kw in text)
        if ipc_hit or kw_hits >= 2:
            results.append(pat)

    return results
```

필터 D는 **탐지 대상 A** 전용으로, 결과 특허에는 `opportunity_type = "lifecycle_ext"` 태그가 부여된다. 필터 A~C 결과는 `opportunity_type = "substitute"` 로 분류된다.

Stage 1 결과: **500~2,000건** 후보 특허 풀 (탐지 대상 A + B 합산)

---

### Stage 2: 기술 유사도 스코어링 (Technical Relevance Score, 최대 100점)

#### 2-1. IPC 오버랩 점수 (0~30점)

| IPC 매칭 수준 | 점수 |
|---|---|
| 7~8자리 완전 일치 (예: A61K 31/655) | 30점 |
| 5~6자리 일치 (예: A61K 31/) | 20점 |
| 3~4자리 일치 (예: A61K) | 10점 |
| Section만 일치 (예: A) | 3점 |

#### 2-2. 어브스트랙트 의미론적 유사도 (0~30점)

```python
def semantic_similarity_score(patent_a: Patent, patent_b: Patent,
                               embed_fn: Callable) -> float:
    """
    OpenAI text-embedding-3-small 사용 (비용 최소화)
    pgvector의 <=> (cosine distance) 연산자로 DB 내 계산

    cosine_similarity 범위: 0.0 ~ 1.0
    점수 = cosine_similarity * 30
    """
    vec_a = embed_fn(patent_a.abstract or patent_a.title)
    vec_b = embed_fn(patent_b.abstract or patent_b.title)
    sim = cosine_similarity(vec_a, vec_b)
    return sim * 30
```

임베딩 모델 선택 근거:
- `text-embedding-3-small`: $0.02/1M tokens, 6,712건 × 평균 300 tokens ≈ $0.04
- 1536차원 벡터, pgvector IVFFlat 인덱스로 빠른 ANN 검색 가능

#### 2-3. Evergreening 패턴 매칭 (0~25점)

개량신약의 전형적인 특허 전략 패턴을 자동 탐지한다.

```python
EVERGREENING_PATTERNS = [
    # (패턴명, IPC_힌트, 키워드, 점수)
    ("새 제형 (서방형/나노/리포솜)",
     ["A61K 9/"],
     ["sustained release", "nanoparticle", "liposome", "patch", "film"],
     25),

    ("새 투여 경로 (경구→흡입, 주사→경피)",
     ["A61K 9/", "A61M"],
     ["inhalation", "transdermal", "subcutaneous", "sublingual"],
     20),

    ("복합제 (combination therapy)",
     [],
     ["combination", "co-administration", "fixed-dose", "synergistic"],
     18),

    ("새 적응증 (적응증 확대)",
     ["A61P"],
     ["treatment of", "use in", "method of treating", "new indication"],
     15),

    ("새 염/다형체 (salt/polymorph)",
     [],
     ["salt", "polymorph", "crystalline form", "hydrate", "solvate"],
     12),

    ("소아/노인 제형",
     [],
     ["pediatric", "geriatric", "juvenile", "elderly", "age-appropriate"],
     10),

    ("바이오베터 (biobetter)",
     ["C07K", "C12N"],
     ["improved half-life", "PEGylation", "glycoengineering", "biobetter"],
     22),
]

def evergreening_score(cliff_patent: Patent, candidate_patent: Patent) -> float:
    text = f"{candidate_patent.title or ''} {candidate_patent.abstract or ''}".lower()
    max_score = 0.0
    matched_patterns = []

    for name, ipc_hints, keywords, score in EVERGREENING_PATTERNS:
        ipc_match = any(
            any(c_ipc.startswith(hint) for c_ipc in (candidate_patent.ipc_codes or []))
            for hint in ipc_hints
        ) if ipc_hints else False

        kw_match = sum(1 for kw in keywords if kw.lower() in text)

        if ipc_match or kw_match >= 2:
            matched_patterns.append((name, score))
            max_score = max(max_score, score)

    return min(max_score, 25.0), matched_patterns
```

#### 2-4. 인용 관계 보너스 (0~15점)

| 인용 관계 | 점수 |
|---|---|
| candidate → cliff 직접 인용 | +15점 |
| 공통 선행특허 5개 이상 공유 | +12점 |
| 공통 선행특허 3~4개 공유 | +8점 |
| cliff 보유사가 candidate 인용 | +10점 (관심 신호) |

**Stage 2 후 필터 기준**: `technical_score >= 45점` → 약 200건으로 압축

---

### Stage 3: 상업성 평가 (Commercial Viability Score, 최대 100점)

#### 3-1. 임상 단계 점수 (0~40점)

```python
CLINICAL_STAGE_SCORES = {
    "approved":      40,
    "phase_3_done":  38,
    "phase_3":       32,
    "phase_2_done":  25,
    "phase_2":       18,
    "phase_1":       10,
    "preclinical":    4,
    "unknown":        2,
}

def get_clinical_stage(company_id: str, ipc_codes: list, db: Session) -> str:
    """
    ClinicalTrials.gov에서 해당 기업의 관련 임상 파이프라인 조회
    IPC 코드 기반으로 관련 임상시험 매칭
    """
    trials = db.query(ClinicalTrial).filter(
        ClinicalTrial.company_id == company_id,
        ClinicalTrial.status.in_(["Recruiting", "Active", "Completed"])
    ).order_by(ClinicalTrial.phase.desc()).first()

    if not trials:
        return "unknown"
    return trials.phase
```

#### 3-2. 시장 규모 점수 (0~25점)

```python
# therapeutic area별 글로벌 시장 규모 (USD Bn, 2025 기준)
MARKET_SIZE_USD_BN = {
    "oncology":          180,
    "immunology":        130,
    "cardiovascular":     95,
    "neurology":          85,
    "endocrinology":      75,
    "infectious_disease": 60,
    "psychiatry":         55,
    "hematology":         45,
    "gastroenterology":   30,
    "pulmonology":        25,
    "ophthalmology":      20,
}

def market_size_score(therapeutic_area: str) -> float:
    size = MARKET_SIZE_USD_BN.get(therapeutic_area, 10)
    if size >= 100:   return 25
    if size >= 50:    return 20
    if size >= 20:    return 14
    if size >= 5:     return 8
    return 4
```

#### 3-3. 특허 포트폴리오 두께 (0~20점)

| 관련 특허 수 (같은 MOA/IPC) | 점수 |
|---|---|
| 15건 이상 | 20점 |
| 10~14건 | 16점 |
| 5~9건 | 11점 |
| 2~4건 | 6점 |
| 1건 | 2점 |

#### 3-4. 특허 잔존 기간 점수 (0~15점)

```python
def remaining_life_score(candidate_patent: Patent, cliff_patent: Patent) -> float:
    """
    cliff 만료 이후 candidate 특허가 얼마나 더 살아있는지
    대형사 입장에서 '살 이유'가 되는 기간
    """
    delta_years = (
        candidate_patent.expiry_date_effective - cliff_patent.expiry_date_effective
    ).days / 365

    if delta_years >= 12:  return 15
    if delta_years >= 8:   return 12
    if delta_years >= 5:   return 8
    if delta_years >= 3:   return 4
    return 1
```

**Stage 3 후 필터 기준**: `commercial_score >= 50점` → 약 30건으로 압축

---

### ★ 재무 데이터 보강 단계 (Human-in-the-Loop)

Stage 3 완료 후, Stage 4의 **인수/라이센싱 용이성 점수** 계산에 앞서
후보 기업의 재무·밸류에이션 데이터를 보강한다.

#### 보강 흐름

```
Stage 3 결과 (~30건 후보 기업)
        │
        ▼
① yfinance 자동 조회 (상장사)
        │
        ├─ 조회 성공 → valuation_source = "yfinance"
        └─ 조회 실패 (비상장) → 미보강 목록 누적
        │
        ▼
② 사용자에게 확인 요청
   ┌─────────────────────────────────────────────────────────────┐
   │  다음 기업의 재무 데이터가 없습니다 (3개):                  │
   │    - Hanmi Pharmaceutical (비상장)                          │
   │    - Alvotech (비상장)                                      │
   │    - NovaBay Pharmaceuticals (비상장)                       │
   │                                                             │
   │  재무 데이터 보강을 진행하시겠습니까? (y/n): _             │
   └─────────────────────────────────────────────────────────────┘
        │
        ├─ [Y] → CSV 파일 생성 및 경로 안내
        │         enrichment_request_{patent_id}_{date}.csv
        │         → 사용자가 PitchBook 등에서 조회 후 CSV 작성
        │         → CSV 로드 → valuation_source = "manual_csv"
        │
        └─ [N] → 특허 포트폴리오 규모로 Proxy 점수 계산
                  → valuation_source = "proxy"
        │
        ▼
Stage 4 실행
```

#### 보강 요청 CSV 포맷

시스템이 자동 생성하는 CSV. 사용자는 빈 칸만 채우면 된다.

```csv
# 분석 대상: {cliff_patent_id} ({drug_name}) | 생성: {date}
# PitchBook 등에서 조회 후 빈 칸을 채워주세요 (모르면 비워도 됩니다)
company_name,market_cap_usd_m,total_funding_usd_m,last_round_type,last_round_year,employees
"Hanmi Pharmaceutical",,,,,,
"Alvotech",,,,,,
"NovaBay Pharmaceuticals",,,,,,
```

#### 3-Tier Valuation 로직

```python
VALUATION_SOURCE_YFINANCE   = "yfinance"
VALUATION_SOURCE_MANUAL_CSV = "manual_csv"
VALUATION_SOURCE_PROXY      = "proxy"

def resolve_valuation(company: Company, manual_csv: dict | None) -> tuple[float | None, str]:
    """
    Returns: (market_cap_usd_m, valuation_source)
    """
    # Tier 1: yfinance (상장사 자동 조회)
    if company.ticker:
        cap = fetch_yfinance_market_cap(company.ticker)
        if cap:
            return cap, VALUATION_SOURCE_YFINANCE

    # Tier 2: 수동 CSV (사용자가 PitchBook 등에서 조회하여 입력)
    if manual_csv and company.name in manual_csv:
        row = manual_csv[company.name]
        if row.get("market_cap_usd_m"):
            return float(row["market_cap_usd_m"]), VALUATION_SOURCE_MANUAL_CSV
        # 총 펀딩으로 대체 추정 (일반적으로 밸류에이션 ≈ 총 펀딩 × 2~3)
        if row.get("total_funding_usd_m"):
            return float(row["total_funding_usd_m"]) * 2.5, VALUATION_SOURCE_MANUAL_CSV

    # Tier 3: Proxy (특허 수 기반 간접 추정)
    return None, VALUATION_SOURCE_PROXY
```

---

### Stage 4: 전략적 적합성 평가 (Strategic Fit Score, 최대 100점)

#### 4-1. 인수/라이센싱 용이성 (0~35점)

```python
def deal_feasibility_score(company: Company, valuation_source: str) -> float:
    """
    valuation_source 에 따라 점수 신뢰도가 달라짐:
      - "yfinance"   : 실시간 시총, 가장 정확
      - "manual_csv" : PitchBook 등 조회값, 신뢰 가능
      - "proxy"      : 데이터 없음, 특허 수 기반 간접 추정 → 최대 20점 cap
    """
    score = 0.0

    # Proxy 모드: 데이터 없으면 특허 수로 간접 추정 (최대 20점)
    if valuation_source == VALUATION_SOURCE_PROXY or company.market_cap_usd_m is None:
        patent_count = company.patent_count or 0
        proxy = min(patent_count * 2, 20)  # 특허 10건 = 20점 상한
        # VC/PE 지원 보너스는 유지
        if company.is_vc_backed:
            proxy = min(proxy + 5, 20)
        return proxy

    # Tier 1 / Tier 2: 실제 시총 데이터 있음
    cap = company.market_cap_usd_m
    if cap < 200:    score += 35
    elif cap < 500:  score += 25
    elif cap < 2000: score += 15
    else:            score += 5

    # 과거 라이센싱 딜 이력
    if company.has_licensing_history:
        score = min(score + 15, 35)

    # VC/PE 지원 기업 (exit 니즈 있음)
    if company.is_vc_backed:
        score = min(score + 10, 35)

    return score
```

#### 4-2. 기술 보완성 (0~30점)

대형 제약사 기존 포트폴리오의 **공백**을 채우는 정도를 평가한다.

```python
def portfolio_complementarity(originator: Company, candidate_patent: Patent) -> float:
    """
    originator의 보유 특허 IPC vs candidate의 IPC 비교
    - 완전 중복: 0점 (이미 가지고 있음)
    - 부분 보완: 15점 (같은 therapeutic area, 다른 mechanism)
    - 신규 진입: 30점 (새 MOA, 새 타겟 단백질)
    """
    originator_ipcs = set(get_all_ipc_codes(originator))
    candidate_ipcs  = set(candidate_patent.ipc_codes or [])

    overlap = len(originator_ipcs & candidate_ipcs) / max(len(candidate_ipcs), 1)

    if overlap > 0.8:   return 0    # 중복
    if overlap > 0.4:   return 15   # 부분 보완
    return 30                       # 신규 공백 채움
```

#### 4-3. 특허 방어성 (0~20점)

| 항목 | 조건 | 점수 |
|---|---|---|
| IPR(무효심판) 이력 없음 | USPTO PTAB 조회 | +10점 |
| 특허 패밀리 지리적 커버리지 | US + EU + JP 모두 | +10점 |
| US + EU만 | +6점 | |
| US만 | +3점 | |

#### 4-4. 경쟁 구도 (0~15점)

| 상황 | 점수 |
|---|---|
| 독점 협상 가능 (다른 잠재 인수자 없음) | 15점 |
| 경쟁 입찰자 1~2사 예상 | 8점 |
| 경매/공개 프로세스 진행 중 | 2점 |

---

## 4. 스코어링 모델 상세

### 최종 점수 계산

```python
WEIGHTS = {
    "technical":   0.40,  # 기술 연관성이 가장 중요
    "commercial":  0.35,  # 상업화 가능성
    "strategic":   0.25,  # 딜 실행 가능성
}

# 기회 유형 상수
OPPORTUNITY_TYPE_LIFECYCLE_EXT = "lifecycle_ext"  # ① 새 제형/투여경로/복합제/적응증
OPPORTUNITY_TYPE_SUBSTITUTE    = "substitute"      # ③ 동일 MOA/치료영역 대체 약품

@dataclass
class LicensingOpportunity:
    cliff_patent_id:      str
    candidate_patent_id:  str
    candidate_company:    Company

    # ─── 기회 유형 ────────────────────────────────────────────────────
    opportunity_type:     str
    # "lifecycle_ext" : ① Lifecycle Extension
    #                     (새 제형·새 투여경로·복합제·새 적응증)
    #                     → 탐지 경로: Filter D (활성성분 기반)
    # "substitute"    : ③ Substitute Licensing
    #                     (동일 MOA/치료영역의 대체 약품)
    #                     → 탐지 경로: Filter A·B·C (IPC/MOA/인용 기반)
    # ──────────────────────────────────────────────────────────────────

    technical_score:      float   # 0~100
    commercial_score:     float   # 0~100
    strategic_score:      float   # 0~100

    final_score:          float   # 0~100 (가중 평균)

    # ─── 재무 데이터 보강 결과 ────────────────────────────────────────
    market_cap_usd_m:     float | None   # None = 데이터 미확보
    valuation_source:     str
    # "yfinance"   : 상장사 자동 조회
    # "manual_csv" : 사용자가 PitchBook 등에서 조회 후 CSV 입력
    # "proxy"      : 데이터 없음 → 특허 수 기반 간접 추정 (점수 cap 적용)
    # ──────────────────────────────────────────────────────────────────

    evergreen_patterns:   list[str]   # 탐지된 패턴명
    deal_type:            str         # "MA" / "licensing" / "co-development"
    estimated_value_usd_m: float      # 예상 딜 사이즈
    recommendation:       str         # 자연어 요약

    def compute_final(self):
        self.final_score = (
            self.technical_score  * WEIGHTS["technical"]  +
            self.commercial_score * WEIGHTS["commercial"] +
            self.strategic_score  * WEIGHTS["strategic"]
        )
        self.deal_type = self._infer_deal_type()
        self.estimated_value_usd_m = self._estimate_deal_value()

    def _infer_deal_type(self) -> str:
        # Lifecycle Extension (①): 제형/기술 플랫폼 라이센싱이 기본
        if self.opportunity_type == OPPORTUNITY_TYPE_LIFECYCLE_EXT:
            if self.strategic_score >= 75 and self.commercial_score >= 75:
                return "MA"               # 플랫폼 기술 통째로 인수
            if self.technical_score >= 60:
                return "licensing"        # 제형/기술 라이센싱
            return "co-development"       # 공동 임상개발 (적응증 확대 등)

        # Substitute Licensing (③): 기존 로직 유지
        if self.strategic_score >= 70 and self.commercial_score >= 70:
            return "MA"               # M&A 추천
        if self.technical_score >= 70:
            return "licensing"        # 라이센싱 추천
        return "co-development"       # 공동개발 추천

    def _estimate_deal_value(self) -> float:
        """
        간이 추정: 시장 규모 × 점수 비율 × 업계 평균 배수
        실제 딜에서는 DCF 모델 사용 필요
        """
        base = MARKET_SIZE_USD_BN.get(self.cliff_patent.therapeutic_area, 10) * 1000  # $M
        return base * (self.final_score / 100) * 0.05  # 시장의 5% 프리미엄
```

### 최종 출력 예시

```
══════════════════════════════════════════════════════════════
TARGET DRUG: HUMIRA (adalimumab)
보유사: AbbVie │ 적응증: Rheumatoid Arthritis / Psoriasis
특허 만료: US2023 / EU2024 / JP2025
Therapeutic Area: Immunology │ 시장 규모: $130B
══════════════════════════════════════════════════════════════

🥇 #1 RECOMMENDATION ─────────────────────────────────────────
기업명:   [Company A] (미국, 나스닥 상장, 시가총액 $420M)
후보특허: US10,XXX,XXX / "PEGylated anti-TNF-α antibody fragment"
만료일:   2035년 (Humira 대비 +12년)
임상:     Phase 2 완료 (류마티스 관절염)

기술점수: 87점  ████████████████████░░░░
상업점수: 91점  ██████████████████████░░
전략점수: 78점  ███████████████████░░░░░
최종점수: 86점  █████████████████████░░░

탐지 패턴: 바이오베터 (+22pt), 새 제형 PEGylation (+15pt)
딜 유형:   M&A 추천
예상 규모: ~$650M

추천 이유:
  AbbVie의 Humira 특허 만료 후 TNF-α 억제제 공백을 직접 채울 수 있는
  차세대 바이오베터. PEGylation을 통한 반감기 3배 연장으로 주 1회 투여
  가능 → 환자 편의성 차별화. Phase 2 데이터 긍정적, AbbVie 외 Pfizer도
  관심 보일 가능성 있어 선제적 접근 필요.
──────────────────────────────────────────────────────────────
```

---

## 5. 데이터베이스 스키마 확장

기존 테이블 (`patents`, `companies`, `patent_cliff_scores`) 유지, 4개 테이블 추가.

```sql
-- ① 특허 임베딩 벡터 (pgvector)
CREATE TABLE patent_embeddings (
    patent_id        VARCHAR(50) PRIMARY KEY
                     REFERENCES patents(patent_id) ON DELETE CASCADE,
    abstract_vector  vector(1536),    -- OpenAI text-embedding-3-small
    title_vector     vector(1536),
    model_version    VARCHAR(50)  DEFAULT 'text-embedding-3-small',
    updated_at       TIMESTAMP    DEFAULT NOW()
);
CREATE INDEX idx_patent_embed_abstract
    ON patent_embeddings
    USING ivfflat (abstract_vector vector_cosine_ops)
    WITH (lists = 100);

-- ② 임상시험 파이프라인 (ClinicalTrials.gov)
CREATE TABLE clinical_trials (
    nct_id           VARCHAR(20) PRIMARY KEY,
    company_id       VARCHAR(50) REFERENCES companies(company_id),
    drug_name        VARCHAR(255),
    phase            VARCHAR(20),      -- Phase 1 / 2 / 3 / N/A
    status           VARCHAR(50),      -- Recruiting / Completed / Terminated
    conditions       TEXT[],           -- 적응증 목록
    interventions    TEXT[],           -- 약물 목록
    ipc_related      VARCHAR(20)[],    -- 매핑된 IPC 코드
    start_date       DATE,
    completion_date  DATE,
    last_updated     TIMESTAMP         DEFAULT NOW()
);
CREATE INDEX idx_ct_company ON clinical_trials(company_id);
CREATE INDEX idx_ct_phase   ON clinical_trials(phase);

-- ③ 라이센싱 기회 최종 평가
CREATE TABLE licensing_opportunities (
    opp_id                VARCHAR(50)  PRIMARY KEY,
    cliff_patent_id       VARCHAR(50)  REFERENCES patents(patent_id),
    candidate_patent_id   VARCHAR(50)  REFERENCES patents(patent_id),
    candidate_company_id  VARCHAR(50)  REFERENCES companies(company_id),

    -- 스코어링
    technical_score       FLOAT,
    commercial_score      FLOAT,
    strategic_score       FLOAT,
    final_score           FLOAT,

    -- 세부 근거
    ipc_score             FLOAT,
    semantic_score        FLOAT,
    evergreen_score       FLOAT,
    citation_score        FLOAT,
    evergreen_patterns    TEXT[],       -- 탐지된 패턴 목록

    -- 기회 유형
    opportunity_type      VARCHAR(30)  NOT NULL DEFAULT 'substitute',
    -- 'lifecycle_ext' : ① 새 제형·투여경로·복합제·새 적응증 (Filter D)
    -- 'substitute'    : ③ 동일 MOA/치료영역 대체 약품  (Filter A·B·C)

    -- 딜 정보
    deal_type             VARCHAR(30),  -- MA / licensing / co-development
    estimated_value_usd_m FLOAT,
    recommendation        TEXT,

    -- 메타
    rank                  INTEGER,      -- cliff patent 기준 순위
    created_at            TIMESTAMP     DEFAULT NOW(),

    UNIQUE(cliff_patent_id, candidate_patent_id)
);
CREATE INDEX idx_lo_cliff   ON licensing_opportunities(cliff_patent_id);
CREATE INDEX idx_lo_score   ON licensing_opportunities(final_score DESC);
CREATE INDEX idx_lo_type    ON licensing_opportunities(opportunity_type);
-- 대시보드에서 유형별 Top N 조회 시 사용 (LIMIT $top_n)
-- 예: WHERE cliff_patent_id = $1 AND opportunity_type = 'lifecycle_ext' ORDER BY final_score DESC LIMIT $2

-- ④ ChEMBL 약물 정보 캐시
CREATE TABLE drug_targets (
    drug_name           VARCHAR(255) PRIMARY KEY,
    chembl_id           VARCHAR(20),
    mechanism_of_action TEXT,
    target_chembl_id    VARCHAR(20),   -- 타겟 단백질 ChEMBL ID
    target_name         TEXT,          -- 예: "Tumor necrosis factor"
    drug_type           VARCHAR(50),   -- Small molecule / Biologic
    max_phase           INTEGER,
    atc_code            VARCHAR(10),
    updated_at          TIMESTAMP      DEFAULT NOW()
);
```

---

## 6. 추가 데이터 소스

### 6.1 데이터 소스 현황

| 소스 | 용도 | 비용 | 상태 |
|---|---|---|---|
| FDA Orange Book | 의약품-특허 매핑 | 무료 | ✅ 완료 |
| EPO Espacenet OPS | 특허 메타데이터 | 무료 | ✅ 완료 |
| KIPRIS | 한국 특허 | 무료 | ⏳ 승인 대기 |
| **ClinicalTrials.gov** | 임상 파이프라인 | **무료** | 🔜 다음 |
| **ChEMBL API** | 약물 MOA/타겟 | **무료** | 🔜 다음 |
| **OpenAI Embedding** | 의미론적 유사도 | ~$0.05 (1회) | 🔜 다음 |
| OpenAlex API | 논문 인용 네트워크 | 무료 | 선택 사항 |
| PubChem API | 화학구조 유사도 | 무료 | 선택 사항 |

### 6.2 ClinicalTrials.gov API 연동 계획

```
엔드포인트: https://clinicaltrials.gov/api/v2/studies
파라미터:
  - query.intr: 약물명 (예: "adalimumab biosimilar")
  - filter.overallStatus: RECRUITING,ACTIVE_NOT_RECRUITING,COMPLETED
  - fields: nctId,briefTitle,phase,conditions,interventions,overallStatus

수집 전략:
  1. DB의 unique assignee로 기업명 검색
  2. 해당 기업의 Phase 2+ 파이프라인 수집
  3. clinical_trials 테이블 저장
```

### 6.3 ChEMBL API 연동 계획

```
엔드포인트: https://www.ebi.ac.uk/chembl/api/data/
활용:
  - /molecule?molecule_synonyms__synonym={drug_name}
    → ChEMBL ID, 최대 임상 단계, ATC 코드 조회
  - /mechanism?molecule_chembl_id={chembl_id}
    → MOA (mechanism_of_action), 타겟 단백질 조회
  - /activity?target_chembl_id={target_id}
    → 같은 타겟 대상 다른 화합물 조회 (경쟁/개량 후보 탐지)
```

---

## 7. 신규 모듈 구조

```
patent-cliff-intelligence/
├── src/
│   ├── ingestion/
│   │   ├── fda_orange_book.py     (✅ 기존)
│   │   ├── espacenet.py           (✅ 기존)
│   │   ├── kipris.py              (✅ 기존)
│   │   ├── clinical_trials.py     (🔜 신규) ← ClinicalTrials.gov
│   │   └── chembl.py              (🔜 신규) ← ChEMBL MOA/타겟
│   │
│   ├── analysis/
│   │   ├── patent_expiry.py       (✅ 기존)
│   │   ├── cliff_scorer.py        (✅ 기존)
│   │   ├── patent_embedder.py     (🔜 신규) ← OpenAI 임베딩 생성
│   │   ├── technical_scorer.py    (🔜 신규) ← Stage 2 기술 유사도
│   │   ├── commercial_scorer.py   (🔜 신규) ← Stage 3 상업성
│   │   ├── valuation_enricher.py  (🔜 신규) ← ★ 재무 데이터 보강 (Stage 3→4 사이)
│   │   │      · yfinance 상장사 자동 조회 (Tier 1)
│   │   │      · 수동 CSV 로드/검증 (Tier 2)
│   │   │      · Proxy 점수 산출 (Tier 3)
│   │   │      · 보강 요청 CSV 자동 생성
│   │   ├── strategic_scorer.py    (🔜 신규) ← Stage 4 전략 적합성
│   │   └── opportunity_ranker.py  (🔜 신규) ← 최종 Top N 선정 (기본값: 5)
│   │
│   ├── db/
│   │   ├── models.py              (✅ 기존 + 4개 테이블 추가)
│   │   └── connection.py          (✅ 기존)
│   │
│   └── api/
│       ├── main.py                (✅ 기존)
│       └── routes/
│           ├── cliff.py           (✅ 기존)
│           └── opportunities.py   (🔜 신규) ← 기회 분석 API
│
├── scripts/
│   ├── run_pipeline.py            (✅ 기존)
│   ├── enrich_therapeutic_areas.py (✅ 기존)
│   ├── generate_embeddings.py     (🔜 신규) ← 임베딩 배치 생성
│   └── find_opportunities.py      (🔜 신규) ← 기회 탐지 실행
│          --cliff-patent-id  : 분석 대상 cliff patent ID
│          --top-n            : 반환할 후보 기업 수 (기본값: 5, 범위: 1~50)
│          --type             : 기회 유형 필터 (lifecycle_ext | substitute | all)
│
└── docs/
    └── licensing_opportunity_engine_design.md  (이 문서)
```

---

## 8. API 엔드포인트 설계

```
# ── 조회 ─────────────────────────────────────────────────────────
GET  /api/v1/opportunities
     ?cliff_patent_id=US6090382   (required)
     &top_n=5                     (optional, default: 5, range: 1~50)
     &opportunity_type=           (optional, "lifecycle_ext" | "substitute" | 미지정 시 전체)
     → 저장된 분석 결과에서 Top N 반환

GET  /api/v1/opportunities/drug/{drug_name}
     ?originator=abbvie
     &top_n=10                    (optional, default: 5)
     → 약품명으로 기회 탐색 (예: /opportunities/drug/adalimumab)

GET  /api/v1/opportunities/{opp_id}
     → 특정 기회의 상세 스코어 및 근거 반환

# ── 2-Phase 분석 (재무 데이터 보강 포함) ────────────────────────
POST /api/v1/opportunities/analyze/prepare
     body: {
       cliff_patent_id:    str,       (required)
       originator_company: str,       (required)
       top_n:              int = 5,   (optional, default: 5, range: 1~50)
     }
     → Stage 1~3 실행 후 중단
     ← response: {
         session_id: str,             ← finalize 시 사용
         stage3_companies: [...],     ← 재무 데이터 필요한 비상장사 목록
         enrichment_csv_template: str ← base64 인코딩된 CSV 템플릿
       }

POST /api/v1/opportunities/analyze/finalize
     body: {
       session_id:      str,          (required)
       enrichment_csv:  str | null,   ← base64 CSV (null이면 Proxy 모드)
     }
     → Stage 4 실행 → Top N 결과 반환

# ── 리포트 ───────────────────────────────────────────────────────
GET  /api/v1/opportunities/report/{cliff_patent_id}
     ?top_n=5                     (optional, default: 5)
     → PDF 리포트 다운로드
```

---

## 9. 대시보드 화면 설계

### 화면 1: 기회 탐색 메인

```
┌─────────────────────────────────────────────────────────┐
│  🔍  Licensing Opportunity Finder                       │
├─────────────────────────────────────────────────────────┤
│                                                         │
│  타겟 약품 선택: [adalimumab (Humira)        ▼]         │
│  대형사:        [AbbVie                      ▼]         │
│  Therapeutic:  [Immunology                  ▼]         │
│  결과 수 (N):  [  5  ▲▼]  (1~50, 기본값 5)             │
│  기회 유형:    [전체 ▼]   (전체 / Lifecycle / Subst.)  │
│                              [ 분석 실행 ▶ ]           │
│                                                         │
└─────────────────────────────────────────────────────────┘
```

### 화면 1.5: 재무 데이터 보강 확인 (Stage 3 완료 후 자동 표시)

```
┌─────────────────────────────────────────────────────────┐
│  ⚠️  재무 데이터 보강                                    │
├─────────────────────────────────────────────────────────┤
│                                                         │
│  Stage 3 완료: 후보 28개 기업 발견                      │
│                                                         │
│  아래 기업은 상장 정보가 없어 재무 데이터가 없습니다:   │
│                                                         │
│    · Hanmi Pharmaceutical     (비상장)                  │
│    · Alvotech                 (비상장)                  │
│    · NovaBay Pharmaceuticals  (비상장)                  │
│                                                         │
│  ─────────────────────────────────────────────────────  │
│  재무 데이터를 보강하시겠습니까?                        │
│                                                         │
│  [✅ 예, CSV 다운로드]   [⏭ 아니오, 건너뜀]            │
│                                                         │
│  ※ '예' 선택 시: CSV 작성(PitchBook 등) 후 업로드      │
│  ※ '아니오' 선택 시: 특허 수 기반 간접 추정으로 진행   │
└─────────────────────────────────────────────────────────┘
```

> **[✅ 예] 선택 시 추가 화면**
>
> ```
> ┌─────────────────────────────────────────────────────────┐
> │  📥  CSV 파일을 작성 후 업로드하세요                    │
> ├─────────────────────────────────────────────────────────┤
> │                                                         │
> │  [ 📄 enrichment_request_US6090382_20260312.csv         │
> │        다운로드 ]                                       │
> │                                                         │
> │  작성 완료 후:  [ 파일 선택... ]  [ 📤 업로드 & 분석 ] │
> │                                                         │
> │  ※ 모르는 항목은 비워도 됩니다                         │
> └─────────────────────────────────────────────────────────┘
> ```

---

### 화면 2: 분석 결과 (Top N)

```
┌─────────────────────────────────────────────────────────────────┐
│  HUMIRA 특허 만료 대응 기회 분석 결과  (Top N = 5)              │
│  특허 만료: 2027-06-30 (D-XXX일)                                │
├──────┬────────────────────┬───────┬───────┬──────────┬──────────┤
│  순위 │  기업명            │기술점  │종합점 │  딜 유형 │ 재무출처 │
├──────┼────────────────────┼───────┼───────┼──────────┼──────────┤
│  🥇1 │ Company A          │  87   │  86   │ M&A      │ yfinance │
│  🥈2 │ Company B (KR)     │  79   │  74   │ Licensing│ CSV입력  │
│  🥉3 │ Company C          │  74   │  71   │ Co-dev   │ CSV입력  │
│   4  │ Company D          │  68   │  66   │ Licensing│ yfinance │
│   5  │ Company E ⚠️       │  65   │  62   │ Licensing│ 간접추정 │
├──────┴────────────────────┴───────┴───────┴──────────┴──────────┤
│  ⚠️ = 재무 데이터 미확보, 간접 추정 적용 (점수 신뢰도 낮음)     │
│  결과 수(N): [5 ▲▼]   [ 상세 보기 ]  [ PDF 리포트 ]            │
│  [ Excel 내보내기 ]   [ N 변경 즉시 재정렬 ]                    │
└─────────────────────────────────────────────────────────────────┘
```

### 화면 3: 기업 상세 (Company A 클릭 시)

```
┌─────────────────────────────────────────────────────────┐
│  Company A — 상세 분석                                  │
├──────────────────┬──────────────────────────────────────┤
│  기술 유사도     │  ████████████░░  87/100             │
│  IPC 오버랩     │  ████████████░░  30/30  (A61K 완전)  │
│  의미론적 유사  │  ██████████░░░░  26/30               │
│  Evergreening   │  ██████████████  22/25  (바이오베터) │
│  인용 관계      │  ████████████░░   9/15               │
├──────────────────┼──────────────────────────────────────┤
│  상업성          │  ██████████████  91/100             │
│  임상 단계      │  Phase 2 완료     25/40              │
│  시장 규모      │  Immunology $130B 25/25              │
│  특허 포트폴리오 │  관련 특허 8건    16/20              │
│  잔존 기간      │  +12년            15/15              │
├──────────────────┼──────────────────────────────────────┤
│  전략 적합성    │  ████████████░░  78/100             │
│  딜 용이성      │  시총 $420M       25/35              │
│  보완성         │  신규 공백 채움   30/30              │
│  특허 방어성    │  US+EU+JP         20/20              │
│  경쟁 구도      │  경쟁사 1곳       3/15               │
└──────────────────┴──────────────────────────────────────┘
```

---

## 10. 구현 로드맵

### Phase 1: 데이터 기반 확장 (1~2주)

- [ ] `src/ingestion/chembl.py` — ChEMBL API 연동, MOA/타겟 수집
- [ ] `src/ingestion/clinical_trials.py` — ClinicalTrials.gov API 연동
- [ ] `scripts/generate_embeddings.py` — 특허 임베딩 배치 생성
- [ ] DB 마이그레이션 — 4개 신규 테이블 추가

### Phase 2: 스코어링 엔진 (2~3주)

- [ ] `src/analysis/technical_scorer.py` — IPC + 임베딩 + Evergreening
- [ ] `src/analysis/commercial_scorer.py` — 임상 단계 + 시장 규모
- [ ] `src/analysis/strategic_scorer.py` — 딜 용이성 + 보완성
- [ ] `src/analysis/opportunity_ranker.py` — 최종 Top N 선정

### Phase 3: API & 대시보드 (1~2주)

- [ ] `src/api/routes/opportunities.py` — 기회 분석 API 엔드포인트
- [ ] `src/dashboard/` — Opportunity Finder 화면 추가
- [ ] `scripts/find_opportunities.py` — CLI 실행 스크립트
- [ ] PDF 리포트 생성 기능

### Phase 4: 고도화 (선택)

- [ ] OpenAlex 논문 인용 네트워크 연동
- [ ] PubChem SMILES 구조 유사도 계산
- [ ] 경쟁사 동향 자동 모니터링 (신규 특허 출원 알림)

---

## 11. 기술 스택 및 의존성

### 신규 패키지

```
# requirements.txt에 추가
openai>=1.30          # 임베딩 생성
pgvector>=0.3         # PostgreSQL 벡터 연산 Python 클라이언트
numpy>=1.26           # 코사인 유사도 계산
scikit-learn>=1.4     # 보조 ML 유틸
reportlab>=4.0        # PDF 리포트 생성 (또는 weasyprint)
```

### 환경 변수 (config/.env 추가)

```
# OpenAI (임베딩용, 저비용)
OPENAI_API_KEY=sk-...

# ChEMBL, ClinicalTrials.gov는 키 불필요 (오픈 API)
```

### 예상 운영 비용

| 항목 | 비용 | 비고 |
|---|---|---|
| OpenAI Embedding | ~$0.05 (최초 1회) | 6,712건 × 300 tokens |
| EPO OPS API | 무료 | 6,000 req/hr |
| ChEMBL API | 무료 | rate limit 없음 |
| ClinicalTrials.gov | 무료 | rate limit 없음 |
| PostgreSQL 벡터 저장 | 무료 (기존 DB) | 추가 디스크 ~50MB |

---

*이 문서는 구현 시작 전 설계 검토용입니다. 구현 과정에서 API 응답 구조 등에 따라 세부 내용이 변경될 수 있습니다.*
