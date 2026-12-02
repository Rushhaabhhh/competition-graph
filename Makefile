.PHONY: setup demo test report

PYTHON := .venv/bin/python
ROOT ?= ..
RAW := $(ROOT)/Demo-Standalone/data/companies_IN_sample_1000.jsonl
CATALOG := $(ROOT)/Comp-Finder/data
PAGES ?=
AS_OF ?=

setup:
	test -x $(PYTHON) || uv venv --python 3.12 .venv
	uv pip install --python $(PYTHON) -r requirements.txt

demo:
	$(PYTHON) -m spine build --raw "$(RAW)" --directory "$(CATALOG)/reference/companies.json" \
		--details "$(CATALOG)/local/company_details.json" --reviewed "$(CATALOG)/reference/verified_offerings.json" \
		--reviewed examples/first_party_offerings.json \
		$(if $(PAGES),--pages "$(PAGES)") $(if $(AS_OF),--as-of "$(AS_OF)")

report:
	$(PYTHON) -m spine report

test:
	$(PYTHON) -m unittest discover -s tests -v
