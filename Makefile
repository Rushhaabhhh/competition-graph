.PHONY: setup web test hiring coverage

PYTHON := .venv/bin/python
MIN_COMPLETE ?= 300

setup:
	python3 -m venv .venv
	$(PYTHON) -m pip install -r requirements.txt

web:
	$(PYTHON) -m src.app.server

hiring:
	$(PYTHON) -m src.hiring.careers

coverage:
	$(PYTHON) -m src.ranking.coverage --output data/coverage.json --minimum-complete $(MIN_COMPLETE)

test:
	$(PYTHON) -m unittest discover -s tests
	$(PYTHON) -m tests.test_app
