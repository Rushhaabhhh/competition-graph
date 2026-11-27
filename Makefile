.PHONY: setup models build directory web hiring coverage benchmark-semantic test

PYTHON := .venv/bin/python
MIN_COMPLETE ?= 0

setup: $(PYTHON)
	$(PYTHON) -m pip install -r requirements.txt
	$(PYTHON) -m src.ranking.semantic

$(PYTHON):
	@if command -v python3.12 >/dev/null 2>&1; then \
		python3.12 -m venv .venv; \
	else \
		uv venv --python 3.12 --seed .venv; \
	fi

models:
	$(PYTHON) -m src.ranking.semantic

build:
	$(PYTHON) -m src.storage.build

directory:
	$(PYTHON) -m src.profiling.directory

web:
	$(PYTHON) -m src.app.server

hiring:
	$(PYTHON) -m src.hiring.careers

coverage: build
	$(PYTHON) -m src.ranking.coverage --output data/reports/coverage.json --minimum-complete $(MIN_COMPLETE)

benchmark-semantic: build
	$(PYTHON) -m src.ranking.benchmark --output data/reports/semantic_benchmark.json

test:
	$(PYTHON) -m unittest discover -s tests
	$(PYTHON) -m tests.test_app
