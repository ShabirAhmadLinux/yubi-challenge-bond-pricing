IMAGE := yubi-bond-engine
PYTHON ?= python3

.PHONY: run local test bench clean

## One command: build the pinned image and run everything end to end.
run:
	docker build -t $(IMAGE) .
	docker run --rm $(IMAGE)

## Same pipeline without Docker (needs Python 3.13).
local:
	$(PYTHON) -m venv .venv
	.venv/bin/pip install -q -r requirements-dev.lock
	PYTHON=.venv/bin/python PYTHONPATH=src PYTHONHASHSEED=0 sh scripts/run_all.sh

test:
	PYTHONPATH=src $(PYTHON) -m pytest

clean:
	rm -rf out data/sample .pytest_cache .hypothesis
