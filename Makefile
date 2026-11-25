.PHONY: setup web test

PYTHON := .venv/bin/python

setup:
	python3 -m venv .venv
	$(PYTHON) -m pip install -r requirements.txt

web:
	$(PYTHON) -m src.app.server

test:
	$(PYTHON) -m unittest discover -s tests
	$(PYTHON) -m tests.test_app
