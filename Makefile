PYTHON = .venv/bin/python
PIP    = .venv/bin/pip

.PHONY: help setup db pipeline enrich api dashboard all-services

help:
	@echo "Patent Cliff Intelligence System"
	@echo ""
	@echo "사용 가능한 명령어:"
	@echo "  make setup       — 가상환경 및 패키지 설치"
	@echo "  make db          — 데이터베이스 초기화"
	@echo "  make pipeline    — 데이터 수집 파이프라인 실행 (FDA + Cliff Score)"
	@echo "  make enrich      — 치료영역 자동 태깅 (FDA 파이프라인 후 실행)"
	@echo "  make api         — FastAPI 서버 시작 (http://localhost:8000)"
	@echo "  make dashboard   — Streamlit 대시보드 시작 (http://localhost:8501)"
	@echo "  make all-services — API + 대시보드 동시 시작"

setup:
	python3.12 -m venv .venv
	$(PIP) install -r requirements.txt

db:
	LC_ALL=en_US.UTF-8 $(PYTHON) scripts/init_db.py

pipeline:
	LC_ALL=en_US.UTF-8 $(PYTHON) scripts/run_pipeline.py --step all
	LC_ALL=en_US.UTF-8 $(PYTHON) scripts/enrich_therapeutic_areas.py

pipeline-fda:
	LC_ALL=en_US.UTF-8 $(PYTHON) scripts/run_pipeline.py --step fda

enrich:
	LC_ALL=en_US.UTF-8 $(PYTHON) scripts/enrich_therapeutic_areas.py

api:
	LC_ALL=en_US.UTF-8 .venv/bin/uvicorn src.api.main:app --reload --host 0.0.0.0 --port 8000

dashboard:
	LC_ALL=en_US.UTF-8 .venv/bin/streamlit run src/dashboard/app.py --server.port 8501

all-services:
	@echo "FastAPI (8000) + Streamlit (8501) 시작..."
	@LC_ALL=en_US.UTF-8 .venv/bin/uvicorn src.api.main:app --host 0.0.0.0 --port 8000 &
	@LC_ALL=en_US.UTF-8 .venv/bin/streamlit run src/dashboard/app.py --server.port 8501
