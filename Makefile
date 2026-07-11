.PHONY: install format format-check lint test build check

install:
	python3 -m pip install -e ".[dev]"

format:
	python3 -m ruff format src tests
	python3 -m ruff check --fix src tests

format-check:
	python3 -m ruff format --check src tests

lint:
	python3 -m ruff check src tests

test:
	python3 -m coverage run -m unittest discover -s tests -v
	python3 -m coverage report

build:
	python3 -m build
	python3 -m twine check dist/*

check: format-check lint test build
