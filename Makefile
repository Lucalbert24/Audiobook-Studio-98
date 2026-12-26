# Audiobook Studio 98 — Standard project commands
# Keep memory/parallelism bounded on 16 GB Apple Silicon Macs.

PYTHON := .venv/bin/python
PYTHON_BOOTSTRAP ?= python3.12
DEV_PORT ?= 18765
DEV_DATA ?= /tmp/studio98-dev-data
NATIVE_BIN := $(HOME)/Library/Application Support/Studio98 Public/runtime/native/bin

.PHONY: setup dev test lint release

setup:
	uv venv --python $(PYTHON_BOOTSTRAP) .venv
	uv pip install --python $(PYTHON) numpy soundfile rapidfuzz pillow ruff

dev:
	mkdir -p $(DEV_DATA)
	STUDIO98_HOME=$(DEV_DATA) PYTHONPATH=scripts $(PYTHON) -B -m studio98.cli serve --port $(DEV_PORT) --state $(DEV_DATA)/jobs

test:
	PATH="$(NATIVE_BIN):$$PATH" PYTHONPATH=scripts $(PYTHON) -m unittest discover -s tests -p "test_*.py"
	NODE_OPTIONS="--max-old-space-size=1024" node --test ui/tests/*.test.mjs

lint:
	$(PYTHON) -m ruff check --select E9,F63,F7 scripts tests installer
	NODE_OPTIONS="--max-old-space-size=1024" node --check ui/src/main.js ui/src/api/backendAdapter.js ui/src/i18n/locales.js ui/src/i18n/index.js

release:
	bash macos/scripts/build-app.sh
	bash macos/scripts/package-release.sh --dmg
