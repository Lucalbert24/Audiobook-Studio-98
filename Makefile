# Audiobook Studio 98 — Standard project commands
# Keep memory/parallelism bounded on 16 GB Apple Silicon Macs.

PYTHON := .venv/bin/python
PYTHON_BOOTSTRAP ?= python3.12
DEV_PORT ?= 18765
DEV_DATA ?= /tmp/studio98-dev-data
NATIVE_BIN := $(HOME)/Library/Application Support/Studio98 Public/runtime/native/bin

.PHONY: setup dev test test-postbuild lint release

setup:
	uv venv --python $(PYTHON_BOOTSTRAP) .venv
	uv pip install --python $(PYTHON) numpy soundfile rapidfuzz pillow ruff

dev:
	mkdir -p $(DEV_DATA)
	STUDIO98_HOME=$(DEV_DATA) PYTHONPATH=scripts $(PYTHON) -B -m studio98.cli serve --port $(DEV_PORT) --state $(DEV_DATA)/jobs

test:
	PATH="$(NATIVE_BIN):$$PATH" PYTHONPATH=scripts $(PYTHON) -B -m unittest discover -s tests -p "test_*.py"
	NODE_OPTIONS="--max-old-space-size=1024" node --test ui/tests/*.test.mjs

test-postbuild:
	NODE_OPTIONS="--max-old-space-size=1024" node --test ui/tests/postbuild/*.test.mjs

lint:
	$(PYTHON) -m ruff check --select E9,F63,F7 scripts tests installer
	@for f in ui/src/*.js ui/src/*/*.js ui/tests/*.mjs ui/tests/postbuild/*.mjs; do \
		[ -f "$$f" ] || continue; \
		NODE_OPTIONS="--max-old-space-size=1024" node --check "$$f" || exit 1; \
	done
	@for f in macos/scripts/*.sh installer/studio installer/setup installer/remote-deploy installer/*.command; do \
		[ -f "$$f" ] || continue; \
		bash -n "$$f" || exit 1; \
	done

release:
	bash macos/scripts/build-app.sh
	bash macos/scripts/package-release.sh --dmg
