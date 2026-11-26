.PHONY: setup benchmark-semantic web test hiring coverage

PYTHON := .venv/bin/python
MIN_COMPLETE ?= 300

setup: $(PYTHON)
	$(PYTHON) -m pip install -r requirements.txt
	$(PYTHON) -m src.ranking.semantic

$(PYTHON):
	@if command -v python3.12 >/dev/null 2>&1; then \
		python3.12 -m venv .venv; \
	else \
		uv venv --python 3.12 --seed .venv; \
	fi

benchmark-semantic:
	$(PYTHON) -m src.ranking.benchmark

web:
	$(PYTHON) -m src.app.server

hiring:
	$(PYTHON) -m src.hiring.careers

coverage:
	$(PYTHON) -m src.ranking.coverage --output data/coverage.json --minimum-complete $(MIN_COMPLETE)

test:
	$(PYTHON) -m unittest discover -s tests
	$(PYTHON) -m tests.test_app
