PYTHON ?= $(shell test -x .venv/bin/python && echo .venv/bin/python || echo python3)
PORT ?= 8000
CLI = $(PYTHON) -m compete

.PHONY: setup build serve serve-offline search precompute evaluate test doctor stats clean-runtime

setup:            ## create .venv with the optional semantic layer and download the models
	python3 -m venv .venv
	.venv/bin/python -m pip install -q -r requirements-optional.txt
	.venv/bin/python -m compete models

build:            ## ingest reference data + data/raw, enrich, index, embed
	$(CLI) build

serve:            ## web app with instant answers + online refinement (needs .env keys)
	$(CLI) serve --online --port $(PORT)

serve-offline:    ## web app using stored evidence only
	$(CLI) serve --port $(PORT)

search:           ## make search Q="Adobe" [MODE=--online]
	$(CLI) search "$(Q)" $(MODE)

precompute:       ## warm the result cache for the directory companies
	$(CLI) precompute $(MODE)

evaluate:         ## recall + stage-loss report -> data/reports/evaluation.json
	$(CLI) evaluate $(MODE)

test:
	$(PYTHON) -m unittest discover -s tests -t . -v

doctor:           ## check provider keys with one minimal live call each
	$(CLI) doctor

stats:
	$(CLI) stats

clean-runtime:    ## delete the SQLite store and caches (rebuild with `make build`)
	rm -f data/runtime/compete.sqlite data/runtime/compete.sqlite-wal data/runtime/compete.sqlite-shm
