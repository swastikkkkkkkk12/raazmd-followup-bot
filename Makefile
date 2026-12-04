PY := $(shell [ -x .venv/bin/python ] && echo .venv/bin/python || echo python3)

.PHONY: install run seed test check eval

install:
	python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

run:
	$(PY) -m uvicorn app.main:app --reload --port 8000 $(if $(wildcard .env),--env-file .env)

seed:
	$(PY) -m app.seed

# Rules-only and rules+Ollama (real local Ollama if running) on eval/eval.csv -> eval/results.json
eval:
	@set -a; [ -f .env ] && . ./.env; set +a; $(PY) eval/run_eval.py

test:
	$(PY) -m pytest -q

# Full test run against a throwaway SQLite file (never touches raaz.db), then one PASS/FAIL line.
check:
	@tmp=$$(mktemp -d); \
	DATABASE_URL="sqlite:///$$tmp/check.db" LLM_PROVIDER=none $(PY) -m pytest -q -p no:cacheprovider > "$$tmp/out.txt" 2>&1; rc=$$?; \
	cat "$$tmp/out.txt"; summary=$$(tail -n 1 "$$tmp/out.txt" | tr -d '='); rm -rf "$$tmp"; \
	echo; if [ $$rc -eq 0 ]; then echo "make check: PASS ($$summary )"; else echo "make check: FAIL ($$summary )"; fi; \
	exit $$rc
