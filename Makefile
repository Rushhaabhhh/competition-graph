SPINE ?= ../../Data-Spine
PYTHON ?= $(SPINE)/.venv/bin/python
RUFF ?= ruff
NODE ?= node
export PYTHONPATH := $(abspath $(SPINE))
export SPINE_HOME := $(abspath $(SPINE))
PORT ?= 8000
MODE ?=
CLI = $(PYTHON) -m direct_search

.PHONY: build web test check eval coverage benchmark precompute review-pool review-benchmark
build:
	$(CLI) build
web: build
	$(CLI) serve --port $(PORT) $(MODE)
test:
	$(PYTHON) -m unittest discover -s tests -v
check: test
	$(RUFF) check app direct_search tests
	$(RUFF) format --check app direct_search tests
	$(NODE) --check web/app.js
eval: build
	$(CLI) evaluate

coverage: build
	$(CLI) coverage

benchmark: build
	$(CLI) benchmark --output data/dataset/evaluation.json $(MODE)

precompute: build
	$(CLI) precompute $(MODE)

review-pool:
	$(CLI) review-pool $(MODE)

review-benchmark:
	$(CLI) review-benchmark $(MODE)
