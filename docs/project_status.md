# Patent Cliff Intelligence — 프로젝트 현황 정리

> 마지막 업데이트: 2026-03-15
> 담당: Laplace Partners Inc.

---

## 1. 프로젝트 개요

**목적:** 글로벌 Big Pharma의 블록버스터 의약품 특허 만료(Patent Cliff)를 분석하여, 해당 약물을 대체·개량할 수 있는 **국내 바이오·제약 투자 후보 기업을 발굴**하는 인텔리전스 시스템

**기술 스택:**
- Backend: Python 3.12, SQLAlchemy, PostgreSQL 15
- Dashboard: Streamlit
- External APIs: FDA Orange Book, KIPRIS, ClinicalTrials.gov, EPO Espacenet

---

## 2. 시스템 아키텍처

```
[Data Ingestion Layer]
  FDA Orange Book      →  drugs / patents 테이블
  EPO Espacenet        →  patents 메타데이터 보강
  KIPRIS               →  companies.patent_count 업데이트 (국내 출원 수)
  ClinicalTrials.gov   →  clinical_trials 테이블 (모듈 완성, 미실행)
  CT.gov × Cliff Matcher → companies 테이블 자동 발굴 + investment_score 업데이트

[Analysis Layer]
  patent_expiry.py   → 특허 만료일 계산
  cliff_scorer.py    → Patent Cliff Score 산출 (log-정규화)
  company_matcher.py → 기업 매칭 + investment_score (CT.gov 기반 수식)

[Dashboard Layer]
  app.py (Streamlit) → 5개 뷰 대시보드
```

---

## 3. DB 현황 (2026-03-15 기준)

| 테이블 | 행 수 | 비고 |
|---|---|---|
| `drugs` | 47,780 | FDA Orange Book 전체 |
| `patents` | 6,791 | US 6,712 + KR 79 (KIPRIS 일부 수집) |
| `patent_cliff_scores` | 164 | 15개 TA × 연도별 |
| `companies` | 82 | 시드 78개 + CT.gov 신규 발굴 4개 |
| `clinical_trials` | 1,559 | 수집 완료 (기업 매핑 미완) |

### Patent Cliff Score 분포
| Priority | 건수 |
|---|---|
| High (≥66) | 117 |
| Medium (33~65) | 44 |
| Low (<33) | 3 |

### Top Cliff Score (2026~2033)
| 치료 영역 | 연도 | Score |
|---|---|---|
| oncology | 2031 | 100.0 |
| oncology | 2029 | 98.9 |
| oncology | 2033 | 98.4 |
| psychiatry | 2032 | 95.3 |
| neurology | 2033 | 93.2 |

---

## 4. 완료된 작업

### 4-1. `_reclassify_ta` 커버리지 개선 (app.py)

**문제:** FDA Orange Book의 `therapeutic_area` 필드 중 `"other"`로 분류된 약물이 전체의 약 69%에 달함

**해결:**
- `_TA_KEYWORDS`: 14개 TA별 약물 API명 키워드 대폭 확장 (총 300+ 키워드)
- `_BRAND_TO_TA`: 브랜드명 → TA 직접 매핑 300+ 건 추가

**결과:** 31% → **86% 재분류 성공** (4,381건 중 3,758건)

---

### 4-2. Cliff Scorer 수식 개선 (cliff_scorer.py)

**문제:** 구 수식으로 96%가 만점(100)으로 포화

**신규 수식 (log-정규화):**
```python
raw = patent_count × total_revenue_usd_bn
cliff_score = log1p(raw) / log1p(max_raw) × 100
```

**변경 사항:**
| 항목 | 변경 전 | 변경 후 |
|---|---|---|
| 수식 | 선형 + cap | log-정규화 |
| score_id | UUID (랜덤) | `f"{area[:30]}_{year}"` (결정론적) |
| DEFAULT_REVENUE | 1.0 십억$ | 0.5 십억$ |
| Priority 기준 | High≥80, Medium≥50 | High≥66, Medium≥33 |

---

### 4-3. Companies 시드 데이터 (seed_companies.py)

국내 바이오·제약 대표 기업 78개를 `companies` 테이블에 INSERT

| 분류 | 수 |
|---|---|
| Large (대형) | 21 |
| SME (중소) | 22 |
| Startup (스타트업) | 31 |
| University (대학) | 4 |

> ⚠️ `investment_score`, `patent_count`, `clinical_pipeline`, `therapeutic_areas` 모두 수동 입력값

---

### 4-4. KIPRIS API 수정 (kipris.py)

| 항목 | 구버전 | 신버전 |
|---|---|---|
| Base URL | `kipo-api/kipi/` | `openapi/rest/` |
| 출원인 파라미터 | `applicantName` | `applicant` |
| 성공 여부 체크 | `successYN == "Y"` | `resultCode` 비어있으면 성공 |
| 전체 건수 필드 | `body.totalCount` | `body.items.TotalSearchCount` |
| XML 필드명 | camelCase | PascalCase |
| 302 리다이렉트 | raise_for_status 오류 | 결과 없음으로 처리 (`follow_redirects=False`) |

**KIPRIS 특허 수 업데이트:** 78개 기업 중 27개 실제 데이터로 업데이트 (나머지 51개는 rate limit으로 수동 값 유지)

---

### 4-5. ClinicalTrials.gov × Cliff Matcher 파이프라인 구축

**배경:** 기존 IPC 코드 기반 매칭은 6자리 subclass(A61K31) 수준이라 "제약 기업 전체"에 해당해 의미 없음. CT.gov에서 **만료 약물명을 intervention으로 직접 검색 → 한국 기업 필터**하는 방식으로 전환.

**신규 파일:** `src/ingestion/ctgov_cliff_matcher.py`

**로직:**
```
상위 Cliff 약물 추출 (cliff_score ≥ 50, top 100)
  → 각 약물명으로 CT.gov intervention 검색
    → 바이오로직스(-mab, -cept 등)는 "[약물] biosimilar" 추가 검색
      → 스폰서에서 한국 기업 필터링
        → companies 테이블 upsert (기존 기업 업데이트 / 신규 기업 INSERT)
```

**한국 기업 판별 기준 (`_is_korean_sponsor`):**
1. 한글 문자 포함 여부
2. DB의 known KR 기업 영문명과 부분 매칭
3. `KR_PHARMA_KEYWORDS` 40+ 키워드 (단어 경계 매칭으로 오매칭 방지)

**investment_score 수식 (`compute_cliff_investment_score`):**
```
임상단계 × Cliff Score: max(phase_weight × cliff_score/100 × 45)  # 45pts
파이프라인 넓이: min(pipeline_breadth × 5, 20)                      # 20pts
특허역량: min(log1p(patent_count)/log1p(1000) × 20, 20)             # 20pts
기업성숙도: is_listed(8) + min(age×0.5, 7)                           # 15pts
```

**`run_pipeline.py` 업데이트:**
- `--step ctgov_kr` 스텝 추가
- `--min-cliff-score` (기본 50), `--top-n-drugs` (기본 100), `--min-phase-order` (기본 0) 파라미터 추가

```bash
.venv/bin/python scripts/run_pipeline.py --step ctgov_kr --top-n-drugs 100
```

**실행 결과 (100개 약물 검색):**
| 항목 | 결과 |
|---|---|
| 검색 약물 수 | 100개 |
| 발굴 기업 수 | 20개 |
| 매핑 약물 수 | 41개 |
| 기존 기업 업데이트 | 20개 (investment_score, clinical_pipeline, therapeutic_areas) |
| 신규 기업 삽입 | 4개 (한림제약, 동아대학교, InventisBio, 코리아유나이티드팜) |

**CT.gov 기반 상위 투자 후보 (investment_score 순):**
| 기업 | Score | 주요 영역 |
|---|---|---|
| 삼성바이오에피스 | 79.4 | immunology, oncology, hematology |
| 레고켐바이오 | 77.8 | oncology |
| SK바이오사이언스 | 74.6 | infectious_disease |
| 휴젤 | 73.8 | dermatology, neurology |
| 보로노이 | 73.2 | oncology |

**오매칭 수정:**
- NHLBI(미국 정부기관)가 `hlb` 키워드로 오매칭 → DB에서 삭제
- 3자 이하 키워드는 단어 경계(`\b`) 매칭으로 수정 (`re.search(r'\b{kw}\b', name_lower)`)

---

### 4-6. 특허 만료일 계산 방식 확인

**US 특허:** FDA Orange Book `patent_expire_date_text` 를 그대로 사용 (PTE+PTA 이미 반영된 최종 만료일)

**현재 문제:**
- `expiry_date_nominal = expiry_date_effective` (동일 저장 → PTE/PTA 분리 불가)
- `pte_days = 0`, `pta_days = 0` 모두 하드코딩

**실제 연장 현황 (역산):**
- 21년 이상 연장 특허 248건
- 최대 연장 사례: US7776838 (VISTOGARD) → 출원 1995년, 만료 2027년 = 32.2년 (PTA 대규모)

---

### 4-7. FDA Exclusivity 분석

**PTE/PTA vs FDA Exclusivity 차이:**

| 구분 | 관할 | 기준일 | 특징 |
|---|---|---|---|
| PTE | USPTO | 출원일 + 20년 기준 보정 | 최대 5년 |
| PTA | USPTO | 출원일 + 20년 기준 보정 | 상한 없음 |
| NCE Exclusivity | FDA | 승인일 + 5년 | 제네릭 ANDA 신청 차단 |
| Orphan Drug Exclusivity | FDA | 승인일 + 7년 | 동일 적응증 경쟁 차단 |
| Biologic Exclusivity | FDA/BPCIA | 승인일 + 12년 | 바이오시밀러 진입 차단 |

특허와 Exclusivity는 **병렬** 작동 → `실제 보호 기간 = max(특허만료, exclusivity만료)`

**분석 결과:**
- 2025년 이후 만료 약품 중 특허+exclusivity 겹치는 것: 455개
- **Exclusivity가 특허보다 6개월 이상 늦게 만료: 20개** (현재 cliff 날짜 오류 발생 중)
- 최대 오차: 2,132일(5.8년) — 현재 cliff 분석이 실제보다 일찍 만료되는 것으로 표시

> Biologic 12년 exclusivity는 Orange Book이 아닌 **Purple Book**에서 관리. 현재 미연동.

---

## 5. 대시보드 현황 (5개 뷰)

| 뷰 | 상태 | 주요 내용 |
|---|---|---|
| 📅 Patent Cliff Timeline | ✅ 정상 | 약물별 만료 타임라인, 치료영역 파이차트 |
| 🗺️ Therapeutic Area Heatmap | ✅ 정상 | log-정규화 score, 15개 TA × 연도 히트맵 |
| 🏢 Company Scouting | ✅ 정상 | 82개 기업 투자점수 순 목록 (필터/정렬) |
| 🎯 Opportunity Matrix | ✅ 정상 | 기업 역량 × 기술 수요 scatter plot |
| 🔍 Licensing Opportunity Finder | ✅ UI 정상 | `improvement_patents` 테이블 비어있어 분석 불가 |

---

## 6. 실제 데이터 vs 데모/하드코딩 현황

### ✅ 실제 데이터
| 항목 | 출처 | 상태 |
|---|---|---|
| 특허 목록 6,712건 | FDA Orange Book | ✅ 실제 |
| 특허 만료일 | FDA Orange Book | ✅ 실제 (PTE 포함) |
| 약물명/성분명 47,780건 | FDA Orange Book | ✅ 실제 |
| therapeutic_area (drugs) | FDA OB + 키워드 분류 | ✅ 실제 + 분류 로직 |
| cliff_score 계산 수식 | log-정규화 | ✅ 실제 로직 |
| KR 특허 79건 | KIPRIS (일부) | ✅ 실제 (부분) |
| companies 20개 | CT.gov 기반 자동 발굴 | ✅ 실제 |
| investment_score (20개) | CT.gov × Cliff 수식 | ✅ 실제 로직 |
| clinical_pipeline (20개) | CT.gov 확인 | ✅ 실제 |

### ❌ 데모/하드코딩
| 항목 | 문제 | 심각도 |
|---|---|---|
| `revenue_usd_bn` (약물 매출) | **47,780건 전부 NULL** → cliff_score가 patent_count만으로 결정 | 🔴 Critical |
| 78개 기업 목록 | 수동 리스트업 | 🟡 |
| `investment_score` (62개) | 수동 부여 (50~88.5) — CT.gov 연동된 20개만 실제 수식 적용 | 🟡 |
| `patent_count` (기업별) | 27개 KIPRIS 업데이트, 55개 수동 추정치 | 🟡 |
| `clinical_pipeline` (일부) | 62개는 수동 입력 | 🟡 |

---

## 7. 할 일 목록 (Todo)

### 🔴 Critical
- [ ] **`revenue_usd_bn` 데이터 확보**
  - DrugBank XML(유료), 수동 입력(Top 100), 또는 대안 소스 필요
  - cliff_score 실질 차별화의 핵심

### 🟡 High Priority
- [ ] **FDA Exclusivity 반영**
  - Orange Book `exclusivity.txt` 파싱 후 약품별 `max(특허만료, exclusivity만료)` 적용
  - 현재 20개 약품에서 cliff 날짜 오류 발생 중

- [ ] **비상장 유망 스타트업 발굴 알고리즘 구현 (Track B)**
  - WIPO PatentScope API: Cliff IPC와 동일한 8자리 CPC의 KR-PCT 출원 검색
  - CRIS(국내 임상등록): CT.gov에 없는 Phase 0~1 국내 임상 수집
  - DART OpenAPI: 비상장 바이오 기업 투자 유치 공시 수집
  - 현재 CT.gov는 Phase 1+ 기업만 포착 → 진짜 "숨은 보석"은 전임상 단계

### 🟢 실행 준비 완료
- [ ] **FDA Purple Book 연동**
  - Biologic(mAb 등) 12년 exclusivity 데이터
  - Orange Book에는 없고 Purple Book 별도 관리

- [ ] **78개 기업 investment_score 실제 수식으로 재계산**
  - CT.gov 스폰서 검색으로 clinical 데이터 확보 후 `compute_cliff_investment_score()` 적용

---

## 8. 파일 구조

```
patent-cliff-intelligence/
├── src/
│   ├── dashboard/
│   │   └── app.py                  # Streamlit 대시보드 (5개 뷰)
│   ├── analysis/
│   │   ├── cliff_scorer.py         # Cliff Score 계산 (log-정규화)
│   │   ├── patent_expiry.py        # 특허 만료일 계산
│   │   └── commercial_scorer.py    # 상업성 평가 (미실행)
│   ├── ingestion/
│   │   ├── fda_orange_book.py      # FDA OB 수집 ✅
│   │   ├── kipris.py               # KIPRIS API ✅ (수정 완료)
│   │   ├── espacenet.py            # EPO API (키 필요)
│   │   ├── clinical_trials.py      # ClinicalTrials.gov ✅ (미실행)
│   │   └── ctgov_cliff_matcher.py  # CT.gov × Cliff 매칭 ✅ (실행 완료)
│   └── db/
│       ├── models.py               # SQLAlchemy 모델
│       └── connection.py           # PostgreSQL 연결
├── scripts/
│   ├── run_pipeline.py             # 전체 파이프라인 (ctgov_kr 스텝 포함)
│   └── seed_companies.py           # 기업 시드 데이터
├── config/
│   └── .env                        # API 키 (EPO, KIPRIS, OpenAI, Anthropic)
└── docs/
    └── project_status.md           # 이 문서
```

---

## 9. 실행 명령어

```bash
# 대시보드 시작 (백그라운드)
nohup .venv/bin/streamlit run src/dashboard/app.py \
  --server.port 8501 --server.headless true \
  > /tmp/streamlit.log 2>&1 &

# 파이프라인 스텝별 실행
DATABASE_URL=postgresql+psycopg2://byngsk@localhost/patent_cliff \
.venv/bin/python scripts/run_pipeline.py --step fda        # FDA 수집
.venv/bin/python scripts/run_pipeline.py --step kipris     # KIPRIS 수집
.venv/bin/python scripts/run_pipeline.py --step cliff      # Cliff Score 재계산
.venv/bin/python scripts/run_pipeline.py --step ctgov_kr   # CT.gov KR 기업 발굴
.venv/bin/python scripts/run_pipeline.py --step all        # 전체

# ctgov_kr 파라미터 예시
.venv/bin/python scripts/run_pipeline.py --step ctgov_kr \
  --top-n-drugs 200 --min-cliff-score 60 --min-phase-order 4  # Phase 2+만

# DB 접속
/opt/homebrew/Cellar/postgresql@15/15.17/bin/psql -U byngsk -d patent_cliff
```

---

## 10. 알려진 이슈

| 이슈 | 영향 | 해결 방안 |
|---|---|---|
| `revenue_usd_bn` 전부 NULL | cliff_score가 patent_count만 반영 | Top 100 블록버스터 수동 입력 또는 DrugBank |
| KIPRIS rate limit | 78개 전체 한 번에 조회 불가 | 하루 10~20개씩 나눠서 실행 |
| `improvement_patents` 테이블 비어있음 | View 5 Licensing Finder 분석 불가 | improvement_detector.py 파이프라인 실행 필요 |
| FDA Exclusivity 미반영 | 20개 약품 cliff 날짜 오류 | exclusivity.txt 파싱 로직 추가 필요 |
| CT.gov Phase 1+ 편향 | 비상장 전임상 기업 미포착 | WIPO PCT + CRIS + DART 파이프라인 필요 |
| Biologic exclusivity 미반영 | 바이오의약품 cliff 날짜 부정확 | FDA Purple Book 연동 필요 |
| `use_container_width` deprecation | Streamlit 콘솔 경고 (비기능) | Streamlit 버전 업그레이드 후 수정 |
