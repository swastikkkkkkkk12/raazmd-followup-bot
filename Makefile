PY := $(shell [ -x .venv/bin/python ] && echo .venv/bin/python || echo python3)

.PHONY: install run seed test

install:
	python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

run:
	$(PY) -m uvicorn app.main:app --reload --port 8000

seed:
	$(PY) -m app.seed

test:
	$(PY) -m pytest -q
