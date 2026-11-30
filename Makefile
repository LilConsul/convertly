# convertly: common development tasks. Run `make` (or `make help`) to list the targets.
#
# Windows: install make with `winget install ezwinports.make`. Recipes run in Git Bash, which is
# picked explicitly below (from PowerShell, `bash` on PATH is usually WSL, not Git Bash).
MAKEFLAGS += --no-print-directory

BACKEND  := src/backend
FRONTEND := src/frontend

UV_URL     := https://docs.astral.sh/uv/getting-started/installation/
BUN_URL    := https://bun.sh
DOCKER_URL := https://docs.docker.com/get-docker/

# $(call require,<command>,<install url>): stop with a readable message if <command> is missing.
define require
	@command -v $(1) >/dev/null 2>&1 || { \
		printf '\n  "%s" is not installed (or not on PATH).\n  Install it: %s\n\n' '$(1)' '$(2)' >&2; \
		exit 1; \
	}
endef

.PHONY: help
help: ## Show this help
	@printf 'Usage: make <target>\n\n'
	@awk 'BEGIN {FS = ":.*## "} \
		/^##@/ {printf "\n\033[1m%s\033[0m\n", substr($$0, 5)} \
		/^[a-zA-Z0-9_-]+:.*## / {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

##@ Setup

.PHONY: check-uv check-bun check-docker
check-uv:
	$(call require,uv,$(UV_URL))

check-bun:
	$(call require,bun,$(BUN_URL))

check-docker:
	$(call require,docker,$(DOCKER_URL))
	@docker info >/dev/null 2>&1 || { \
		printf '\n  Docker is installed but the daemon is not running.\n  Start Docker Desktop (or the docker service) and try again.\n  Help: %s\n\n' '$(DOCKER_URL)' >&2; \
		exit 1; \
	}

.PHONY: install-dev
install-dev: check-uv check-bun ## Install all dependencies, git hooks and the commit template
	cd $(BACKEND) && uv sync --all-extras
	cd $(FRONTEND) && bun install
	uv run --project $(BACKEND) pre-commit install
	@if [ -f .gitmessage ]; then \
		git config commit.template .gitmessage && echo "Commit template set to .gitmessage"; \
	else \
		echo "No .gitmessage yet; skipping commit template"; \
	fi
	@printf '\nDone. Run `make help` to see what else you can do.\n'

.PHONY: api-types
api-types: check-uv check-bun ## Regenerate docs/openapi.json and the frontend API types from it
	cd $(BACKEND) && uv run python -m convertly_api.export_openapi
	cd $(FRONTEND) && bun run api:types

.PHONY: install-cli
install-cli: check-uv ## Install the `convertly` CLI globally (uv tool)
	uv tool install --force --reinstall --with-editable ./$(BACKEND)/core --editable ./$(BACKEND)/cli
	@printf '\nInstalled. Try: convertly --help\n(If the command is not found, run `uv tool update-shell` and open a new terminal.)\n'

.PHONY: uninstall-cli
uninstall-cli: check-uv ## Remove the globally installed `convertly` CLI
	uv tool uninstall convertly-cli

##@ Docker

# Both compose files use the same project and service names, so `down` and `logs` work for either.
.PHONY: up up-prod down logs env-file
env-file:
	@[ -f .env ] || { cp .env.example .env && echo "Created .env from .env.example"; }

up: check-docker env-file ## Dev stack with hot reload on http://localhost/ (docker-compose.yml)
	@printf 'Starting the dev stack: app on http://localhost/, API on http://localhost/api/\n'
	docker compose up --build --watch

up-prod: check-docker env-file ## Production stack on http://localhost/ (docker-compose.prod.yml)
	@printf 'Starting the prod stack: app on http://localhost/, API on http://localhost/api/\n'
	docker compose -f docker-compose.prod.yml up --build

down: check-docker ## Stop all services (dev or prod)
	docker compose down

logs: check-docker ## Follow logs of all services (dev or prod)
	docker compose logs -f

##@ Quality

.PHONY: lint lint-be lint-fe format format-be format-fe typecheck typecheck-be typecheck-fe test test-be test-fe check
lint: lint-be lint-fe ## Lint backend and frontend

lint-be: check-uv ## Lint backend (ruff)
	cd $(BACKEND) && uv run ruff check . && uv run ruff format --check .

lint-fe: check-bun ## Lint frontend (biome)
	cd $(FRONTEND) && bun run lint

format: format-be format-fe ## Auto-fix lint issues and format all code

format-be: check-uv ## Format backend (ruff)
	cd $(BACKEND) && uv run ruff check --fix . && uv run ruff format .

format-fe: check-bun ## Format frontend (biome)
	cd $(FRONTEND) && bun run format

typecheck: typecheck-be typecheck-fe ## Type-check backend (ty) and frontend (tsc)

typecheck-be: check-uv ## Type-check backend (ty)
	cd $(BACKEND) && uv run ty check

typecheck-fe: check-bun ## Type-check frontend (tsc)
	cd $(FRONTEND) && bun run typecheck

test: test-be test-fe ## Run backend and frontend tests

test-be: check-uv ## Run backend tests (pytest)
	cd $(BACKEND) && uv run pytest

test-fe: check-bun ## Run frontend tests (vitest)
	cd $(FRONTEND) && bun run test

check: lint typecheck test ## Everything CI runs: lint, typecheck, test
