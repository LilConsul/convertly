# convertly: common development tasks. Run `make` (or `make help`) to list the targets.
#
# Windows: install make with `winget install ezwinports.make`. The recipes use no shell syntax
# (no pipes, redirects, `cd`, `if` or `&&`): each line is a single command, and any logic is a make
# function. So the same Makefile runs from PowerShell, cmd, Git Bash, Linux and macOS.
# Keep it that way: `echo` text must avoid quotes, backticks, parentheses and & | < > % !.
MAKEFLAGS += --no-print-directory

BACKEND  := src/backend
FRONTEND := src/frontend

UV_URL     := https://docs.astral.sh/uv/getting-started/installation/
BUN_URL    := https://bun.sh
DOCKER_URL := https://docs.docker.com/get-docker/

# --- Finding commands on PATH without a shell -------------------------------------------------
# Spaces in PATH entries (C:\Program Files\..., or /mnt/c/Program Files/... under WSL) are swapped
# for | so make can split the list into words, then escaped again for $(wildcard).
# Unix has no executable extensions, so its candidate is the bare name: an empty EXE_EXTS would make
# $(foreach) run zero times and find nothing.
empty :=
space := $(empty) $(empty)
ifeq ($(OS),Windows_NT)
PATH_DIRS := $(subst ;, ,$(subst $(space),|,$(subst \,/,$(PATH))))
exe_candidates = $(addprefix $(1),.exe .cmd .bat)
else
PATH_DIRS := $(subst :, ,$(subst $(space),|,$(PATH)))
exe_candidates = $(1)
endif

# $(call which,<command>): non-empty if <command> is on PATH.
which = $(strip $(foreach d,$(PATH_DIRS),$(foreach c,$(call exe_candidates,$(1)),$(wildcard $(subst |,\$(space),$(d))/$(c)))))

# $(call require,<command>,<install url>): stop with a readable message if <command> is missing.
require = $(if $(call which,$(1)),,$(error "$(1)" is not installed or not on PATH. Install it: $(2)))

# --- Help -------------------------------------------------------------------------------------
# Update this list when you add or rename a target.
define HELP_TEXT
Usage: make <target>

Setup
  install-dev    Install all dependencies, git hooks and the commit template
  api-types      Regenerate docs/openapi.json and the frontend API types from it
  formats-docs   Regenerate docs/formats.md and the formats table in the CLI README
  install-cli    Install the `convertly` CLI globally (uv tool)
  uninstall-cli  Remove the globally installed `convertly` CLI, its tab completion, right-click menu and downloaded tools
  bump           Set the CLI and core version, e.g. make bump VERSION=0.2.0
  release        Publish the version on master to PyPI and GitHub Releases, asks first

Docker
  up             Dev stack with hot reload on http://localhost/ (docker-compose.yml)
  up-prod        Production stack on https://localhost/ (docker-compose.prod.yml)
  down           Stop all services (dev or prod)
  logs           Follow logs of all services (dev or prod)
  sandbox-check  Build both prod workers and check their sandbox holds (user, read-only root, no egress, limits)

Quality
  check          Everything CI runs: lint, typecheck, test, docs-check
  lint           Lint backend and frontend (lint-be: ruff + Lua, lint-fe: biome)
  format         Auto-fix lint issues and format all code (format-be: ruff + StyLua, format-fe)
  typecheck      Type-check backend and frontend (typecheck-be: ty, typecheck-fe: tsc)
  test           Run backend and frontend tests (test-be: pytest, test-fe: vitest)
  docs-check     Check the header of every docs page and that the formats docs are up to date

endef

.PHONY: help
help:
	$(info $(HELP_TEXT))
	@exit 0

# --- Setup ------------------------------------------------------------------------------------

.PHONY: check-uv check-bun check-docker
check-uv:
	$(call require,uv,$(UV_URL))
	@exit 0

check-bun:
	$(call require,bun,$(BUN_URL))
	@exit 0

check-docker:
	$(call require,docker,$(DOCKER_URL))
	$(if $(shell docker info --format {{.ServerVersion}}),,$(error Docker is installed but the daemon is not running. Start Docker Desktop or the docker service and try again. Help: $(DOCKER_URL)))
	@exit 0

.PHONY: install-dev
install-dev: check-uv check-bun
	uv --directory $(BACKEND) sync --all-extras
	bun install --cwd $(FRONTEND)
	uv run --project $(BACKEND) pre-commit install
	$(if $(wildcard .gitmessage),git config commit.template .gitmessage,$(info No .gitmessage yet, skipping the commit template))
	@echo Done. Run make help to see what else you can do.

.PHONY: api-types
api-types: check-uv check-bun
	uv --directory $(BACKEND) run python -m convertly_api.export_openapi
	bun run --cwd $(FRONTEND) api:types

.PHONY: formats-docs
formats-docs: check-uv
	uv run --project $(BACKEND) --frozen python .github/scripts/formats_docs.py

.PHONY: bump
bump: check-uv check-bun
	$(if $(VERSION),,$(error Usage: make bump VERSION=X.Y.Z))
	uv run --project $(BACKEND) --frozen python .github/scripts/bump_version.py $(VERSION)
	uv --directory $(BACKEND) lock
	$(MAKE) api-types

.PHONY: release
release: check-uv
	uv run --project $(BACKEND) --frozen python .github/scripts/release.py

.PHONY: install-cli
install-cli: check-uv
	uv tool install --force --reinstall --with-editable ./$(BACKEND)/core --editable ./$(BACKEND)/cli
	@echo Installed. Try: convertly --help
	@echo If the command is not found, run uv tool update-shell and open a new terminal.

.PHONY: uninstall-cli
uninstall-cli: check-uv
ifeq ($(OS),Windows_NT)
	-convertly integrate uninstall
endif
	-convertly completion uninstall
	-convertly uninstall ffmpeg
	-convertly uninstall pandoc
	uv tool uninstall convertly-cli

# --- Docker -----------------------------------------------------------------------------------

# Both compose files use the same project and service names, so `down` and `logs` work for either.
.PHONY: up up-prod down logs env-file
# $(file) needs GNU Make 4.0+; on older make it silently writes nothing. macOS ships make 3.81 in
# /usr/bin, so there (and only there: every Windows make is 4.x) fall back to cp.
MAKE_HAS_FILE := $(filter-out 3.%,$(MAKE_VERSION))
env-file:
ifneq ($(MAKE_HAS_FILE),)
	$(if $(wildcard .env),,$(file >.env,$(file <.env.example))$(info Created .env from .env.example))
else
	$(if $(wildcard .env),,$(info Created .env from .env.example)cp .env.example .env)
endif
	@exit 0

up: check-docker env-file
	$(info Starting the dev stack: app on http://localhost/, API on http://localhost/api/)
	$(info Watching for changes. Ctrl+C stops hot reload only; the stack keeps running (make logs, make down).)
# Compose refuses --detach with --watch, so start detached first, then attach only the watcher.
# No --wait: the watcher attaches right away; make logs shows the start-up.
	docker compose up --detach --build --force-recreate
	docker compose watch --no-up

up-prod: check-docker env-file
	$(info Starting the prod stack (needs TLS_CERT_FILE and TLS_KEY_FILE, see docs/howto/deploy-tls.md): app on https://localhost/, API on https://localhost/api/)
	docker compose -f docker-compose.prod.yml up --build

down: check-docker
	docker compose down

logs: check-docker
	docker compose logs -f

# Runs src/backend/worker/sandbox_check.py in the prod worker container. The four variables only
# satisfy the compose file's required-variable checks: --no-deps means nginx and Redis never start.
# Target-specific exports, because the recipes avoid shell syntax such as VAR=value prefixes.
.PHONY: sandbox-check
sandbox-check: export TLS_CERT_FILE := /dev/null
sandbox-check: export TLS_KEY_FILE := /dev/null
sandbox-check: export SESSION_SECRET := sandbox-check-not-a-secret-000000000000
sandbox-check: export JOB_SECRET_KEY := sandbox-check-not-a-job-key-000000000000
sandbox-check: check-docker env-file
	docker compose -f docker-compose.prod.yml run --rm --no-deps --build worker python /app/worker/sandbox_check.py
	docker compose -f docker-compose.prod.yml run --rm --no-deps --build worker-slow python /app/worker/sandbox_check.py

# --- Quality ----------------------------------------------------------------------------------

.PHONY: lint lint-be lint-fe lint-lua format format-be format-fe format-lua typecheck typecheck-be typecheck-fe test test-be test-fe docs-check check
lint: lint-be lint-fe

lint-be: check-uv lint-lua
	uv --directory $(BACKEND) run ruff check .
	uv --directory $(BACKEND) run ruff format --check .

lint-lua: check-uv
	uv run --project $(BACKEND) stylua --check $(BACKEND)/core/convertly_core/infra/functions/lua
	uv run --project $(BACKEND) --frozen python .github/scripts/lint_lua.py

lint-fe: check-bun
	bun run --cwd $(FRONTEND) lint

format: format-be format-fe

format-be: check-uv format-lua
	uv --directory $(BACKEND) run ruff check --fix .
	uv --directory $(BACKEND) run ruff format .

format-lua: check-uv
	uv run --project $(BACKEND) stylua $(BACKEND)/core/convertly_core/infra/functions/lua

format-fe: check-bun
	bun run --cwd $(FRONTEND) format

typecheck: typecheck-be typecheck-fe

typecheck-be: check-uv
	uv --directory $(BACKEND) run ty check

typecheck-fe: check-bun
	bun run --cwd $(FRONTEND) typecheck

test: test-be test-fe

test-be: check-uv
	uv --directory $(BACKEND) run pytest

test-fe: check-bun
	bun run --cwd $(FRONTEND) test

docs-check: check-uv
	uv run --project $(BACKEND) --frozen pytest .github/scripts -q -p no:cacheprovider
	uv run --project $(BACKEND) --frozen python .github/scripts/docs_headers.py --check
	uv run --project $(BACKEND) --frozen python .github/scripts/formats_docs.py --check

check: lint typecheck test docs-check
