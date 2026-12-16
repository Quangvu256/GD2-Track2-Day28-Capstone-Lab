SHELL := /usr/bin/env bash
.DEFAULT_GOAL := status

PYTHON ?= python3
COMPOSE := docker compose -f compose.yml

.PHONY: init-env models up up-core up-data up-agents up-obs test verify stop status

init-env:
	@if [ ! -f .env ]; then bash scripts/init-env.sh; fi
	@if [ ! -f .llm.env ]; then \
		echo "ERROR: Missing .llm.env (put LLM_API_KEY and LLM_MODEL there, chmod 600)." >&2; \
		exit 1; \
	fi

models:
	$(PYTHON) scripts/download-models.py

up-core: init-env
	$(COMPOSE) --profile core up -d --build
	$(PYTHON) scripts/wait-healthy.py --profile core

up-data: init-env
	$(COMPOSE) --profile core --profile data up -d --build
	$(PYTHON) scripts/wait-healthy.py --profile core --profile data

up-agents: init-env
	$(COMPOSE) --profile core --profile agents up -d --build
	$(PYTHON) scripts/wait-healthy.py --profile core --profile agents

up-obs: init-env
	$(COMPOSE) --profile core --profile observability up -d --build
	$(PYTHON) scripts/wait-healthy.py --profile core --profile observability

up: init-env
	@if [ ! -d models/paraphrase-multilingual-MiniLM-L12-v2 ]; then \
		echo "Embedding model missing in ./models; downloading..."; \
		$(PYTHON) scripts/download-models.py; \
	fi
	$(COMPOSE) --profile core up -d --build
	$(PYTHON) scripts/wait-healthy.py --profile core
	$(COMPOSE) --profile core --profile data up -d --build
	$(PYTHON) scripts/wait-healthy.py --profile core --profile data
	$(COMPOSE) --profile core --profile data --profile agents up -d --build
	$(PYTHON) scripts/wait-healthy.py --profile core --profile data --profile agents
	$(COMPOSE) --profile core --profile data --profile agents --profile observability up -d --build
	$(PYTHON) scripts/wait-healthy.py --profile all
	$(PYTHON) scripts/bootstrap-data.py

test:
	$(PYTHON) tests/acceptance.py

verify:
	$(PYTHON) scripts/verify.py --all

stop:
	$(COMPOSE) --profile core --profile data --profile agents --profile observability stop

status:
	$(COMPOSE) --profile core --profile data --profile agents --profile observability ps
