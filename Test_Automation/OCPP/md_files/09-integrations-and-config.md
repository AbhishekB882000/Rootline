# Integrations and Configuration

---

## Third-Party Services

This library has **no built-in integration** with any third-party service,
database, cloud provider, or external API.

It is a pure-Python protocol implementation. All external integrations
(WebSocket server, TLS, authentication, database persistence, billing, etc.)
are the responsibility of the application built on top of this library.

---

## WebSocket Library (Examples Only)

The bundled examples use the `websockets` package:

```python
import websockets

# Server
server = await websockets.serve(
    on_connect, "0.0.0.0", 9000, subprotocols=["ocpp1.6"]
)

# Client
async with websockets.connect(
    "ws://localhost:9000/CP_1", subprotocols=["ocpp1.6"]
) as ws:
    ...
```

`websockets` is **not** a declared dependency of the `ocpp` package. Any
WebSocket library can be used as long as the connection object provides:
- `async def send(message: str) -> None`
- `async def recv() -> str`

---

## Environment Variables

The library itself uses **no environment variables**.

Applications built on top of it typically configure:

| Variable | Purpose (application-defined) |
|----------|-------------------------------|
| `CSMS_HOST` | Hostname for the central system |
| `CSMS_PORT` | Port (default typically 9000) |
| `OCPP_VERSION` | Protocol version to use |
| `LOG_LEVEL` | Python logging level |

None of these are read by the library — they are convention for applications.

---

## Authentication

The library does **not** implement authentication. The OCPP specification
defines three security profiles:

| Profile | Mechanism |
|---------|-----------|
| 0 | Unsecured WebSocket (`ws://`) |
| 1 | HTTP Basic Auth over TLS (`wss://`) |
| 2 | Client certificate over TLS |
| 3 | Mutual TLS with certificate management via OCPP |

Implementing these is the responsibility of the application layer.

---

## Build and Packaging

### Install from PyPI

```bash
pip install ocpp
```

### Install from source

```bash
pip install .
```

### Development setup

```bash
pip install poetry
poetry install
```

### Build distribution

```bash
poetry build
# Produces: dist/ocpp-2.2.0rc1.tar.gz and dist/ocpp-2.2.0rc1-py3-none-any.whl
```

### Publish to PyPI

```bash
poetry publish
# or via GitHub Actions workflow: .github/workflows/publish-to-pypi.yml
```

---

## CI / CD (GitHub Actions)

### `.github/workflows/pull-request.yml`

Triggered on: Pull requests

Steps:
1. Set up Python 3.11, 3.12, 3.13, 3.14 matrix
2. Install Poetry
3. `poetry install`
4. Run linting: `flake8 ocpp tests`
5. Run tests: `pytest --cov=ocpp`

### `.github/workflows/publish-to-pypi.yml`

Triggered on: push of a version tag (e.g. `v2.2.0`)

Steps:
1. Build with `poetry build`
2. Publish to PyPI

### `.github/workflows/inactive-issue.yml`

Auto-marks issues as stale after 60 days of inactivity.

---

## Documentation Build

Uses Sphinx with the ReadTheDocs theme.

```bash
pip install sphinx sphinx-rtd-theme
sphinx-build docs/source docs/_build
```

Configuration: `docs/source/conf.py`
ReadTheDocs config: `.readthedocs.yaml`

---

## Code Quality Tools

### flake8

Configuration in `.flake8`:
- Lints `ocpp/` and `tests/` directories
- Max line length: 88 (to match Black)

### black

```bash
black .
```
Line length: 88

### isort

```bash
isort .
```
Profile: `black` (compatible with Black's import ordering)

---

## MANIFEST.in

Controls which files are included in the source distribution:

```
include README.rst
include LICENSE
recursive-include ocpp/v16/schemas *.json
recursive-include ocpp/v201/schemas *.json
recursive-include ocpp/experimental/v21/schemas *.json
```

The JSON schema files must be included in the distribution for validation
to work when the package is installed.

---

## `py.typed` Marker

`ocpp/py.typed` is an empty file that marks the package as typed per PEP 561.
This enables type checkers (mypy, pyright) to use the type annotations in
the library when it is installed as a dependency.

---

## Makefile

```makefile
install:
    poetry install

test:
    pytest

lint:
    flake8 ocpp tests

format:
    black .
    isort .

coverage:
    pytest --cov=ocpp --cov-report=html

docs:
    sphinx-build docs/source docs/_build
```
