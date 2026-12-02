SPINE ?= ../../Data-Spine
PYTHON ?= $(SPINE)/.venv/bin/python
export PYTHONPATH := $(abspath $(SPINE))
export SPINE_HOME := $(abspath $(SPINE))
PORT ?= 8000
MODE ?=

.PHONY: build web test eval coverage benchmark precompute review-pool review-benchmark
build:
	$(PYTHON) -m app.main build
web: build
	$(PYTHON) -m app.main serve --port $(PORT) $(MODE)
test:
	$(PYTHON) -m unittest discover -s tests -v
eval: build
	$(PYTHON) -m app.main evaluate

coverage: build
	$(PYTHON) -m app.main coverage

benchmark: build
	$(PYTHON) -m app.main benchmark --output data/dataset/evaluation.json $(MODE)

precompute: build
	$(PYTHON) -m app.main precompute $(MODE)

review-pool:
	$(PYTHON) -m app.main review-pool $(MODE)

review-benchmark:
	$(PYTHON) -m app.main review-benchmark $(MODE)
