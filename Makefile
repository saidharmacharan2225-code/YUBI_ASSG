# All targets run from the repository root.
# `make install` creates .venv with the exact, hash-verified dependency set.
# Override the interpreter with e.g. `make test PY=python3` (the Docker image does this).
BASE_PYTHON ?= python3
PY ?= .venv/bin/python
export PYTHONPATH := src
export PYTHONHASHSEED := 0

.PHONY: install run test benchmark docker-build docker-run clean

install:
	$(BASE_PYTHON) -m venv .venv
	.venv/bin/python -m pip install --no-deps --require-hashes -r requirements.lock

run:
	$(PY) -m bondengine demo

test:
	$(PY) -m pytest

benchmark:
	$(PY) benchmarks/run_benchmarks.py --out benchmarks/results.json

docker-build:
	docker build -t yubi-bondengine:1.0.0 .

docker-run: docker-build
	docker run --rm yubi-bondengine:1.0.0

clean:
	rm -rf .pytest_cache .hypothesis build *.egg-info src/*.egg-info
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
