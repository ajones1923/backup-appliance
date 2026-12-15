.PHONY: help install uninstall dev test lint check drill
help:      ## Show this help
	@grep -E '^[a-z]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/'
install:   ## Guided install: config.json + portal service (docs/installation.md)
	./install.sh
dev:       ## Create venv/ with test and lint tools
	python3 -m venv venv && venv/bin/pip install -q -r requirements-dev.txt
test:      ## Run the test suite (temp folders only; never touches real drives)
	venv/bin/python -m pytest
lint:      ## ruff + shellcheck
	venv/bin/python -m ruff check .
	shellcheck -S warning backup.sh copper.sh recover.sh dr-drill.sh install.sh uninstall.sh contrib/*.sh
check:     ## What would tonight's backup do? (copies nothing)
	./backup.sh --check
drill:     ## Restore test against the newest snapshot (non-destructive)
	./dr-drill.sh
uninstall: ## Remove the service and cron lines (backups are kept)
	./uninstall.sh
