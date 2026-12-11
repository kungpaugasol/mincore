PYTHON ?= uv run python
RUFF ?= uv run ruff

.PHONY: check lint loc test bench-codecs bench-select

check: lint loc test

lint:
	$(RUFF) check .

loc:
	$(PYTHON) scripts/check_loc.py

test:
	$(PYTHON) -m pytest -q

bench-codecs:
	$(PYTHON) -m bench.compare_codecs

bench-select:
	$(PYTHON) -m bench.select_study
