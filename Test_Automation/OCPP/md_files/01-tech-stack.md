# Tech Stack

## Language & Runtime

| Item | Value |
|------|-------|
| Language | Python |
| Minimum Python version | 3.11 |
| Tested Python versions | 3.11, 3.12, 3.13, 3.14 |
| Async model | `asyncio` (built-in) |

## Build System

| Item | Value |
|------|-------|
| Build backend | `poetry-core` ≥ 2.0.0, < 3.0.0 |
| Dependency manager | [Poetry](https://python-poetry.org/) |
| Lock file | `poetry.lock` |
| `pyproject.toml` section | `[tool.poetry]` |

## Production Dependencies

| Package | Version constraint | Purpose |
|---------|--------------------|---------|
| `jsonschema` | `^4.23.0` | JSON Schema Draft-4 validation of OCPP message payloads |

The library intentionally does **not** depend on a WebSocket library. Users supply
any connection object that exposes `.send(msg)` and `.recv()` coroutines.
The bundled examples use [`websockets`](https://pypi.org/project/websockets/) but
that is **not** a declared dependency.

## Development Dependencies

| Package | Version constraint | Purpose |
|---------|--------------------|---------|
| `pytest` | `^8.3.5` | Test runner |
| `pytest-asyncio` | `^0.26.0` | `async` test support |
| `pytest-cov` | `^6.1.1` | Coverage reporting |
| `black` | `>=25.1,<27.0` | Code formatter |
| `isort` | `^6.0.1` | Import sorter |
| `flake8` | `^7.2.0` | Linter |
| `hypothesis` | `^6.131.9` | Property-based testing |
| `sphinx` | `^8.2.3` | Documentation builder |
| `sphinx-rtd-theme` | `^3.0.2` | ReadTheDocs HTML theme |

## Package Metadata (`pyproject.toml`)

```toml
[tool.poetry]
name = "ocpp"
version = "2.2.0rc1"
description = "Python package implementing the JSON version of the Open Charge Point Protocol (OCPP)."
license = "MIT"
readme = "README.rst"
repository = "https://github.com/mobilityhouse/ocpp"
documentation = "https://ocpp.readthedocs.io/en/latest/"

[tool.poetry.dependencies]
python = "^3.11"
jsonschema = "^4.23.0"

[build-system]
requires = ["poetry-core>=2.0.0,<3.0.0"]
build-backend = "poetry.core.masonry.api"
```

## Formatter and Linter Config

```toml
[tool.black]
line-length = 88

[tool.isort]
profile = "black"
```

`.flake8`:
```ini
[flake8]
max-line-length = 88
extend-ignore = E203
```

## CI / CD

- GitHub Actions workflows in `.github/workflows/`
  - `pull-request.yml` — runs lint and test matrix on PRs
  - `publish-to-pypi.yml` — publishes to PyPI on release tags
  - `inactive-issue.yml` — auto-closes stale issues
- Supports Python 3.11–3.14 matrix

## Installation

```bash
pip install ocpp            # from PyPI
pip install .               # from cloned source
poetry install              # with dev dependencies
```

## Recommended Equivalent on Replit / Generic Python Platform

| Current item | Equivalent |
|--------------|------------|
| Poetry build system | `pyproject.toml` + `hatchling` or `setuptools` |
| `websockets` (examples) | `websockets` (same package, available on PyPI) |
| `jsonschema` | `jsonschema` (same package) |
| GitHub Actions | Replit CI or external GitHub Actions |
