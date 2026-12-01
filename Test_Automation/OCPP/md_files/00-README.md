# OCPP Python Library — Rebuild Documentation

## Overview

This documentation set fully describes the **`ocpp`** Python library so it can be
rebuilt on any target platform without access to the original source code.

**`ocpp`** is a pure-Python library implementing the JSON variant of the **Open
Charge Point Protocol (OCPP)**. It provides the core message-framing, schema
validation, routing, and serialisation needed to build a **Charge Point (CP)**
simulator or a **Central System / Charge-Station Management System (CSMS)**.

## Supported OCPP Versions

| Version | Status |
|---------|--------|
| OCPP 1.6 (errata v4) | Stable |
| OCPP 2.0.1 (Edition 2, Edition 3 errata 2024-11) | Stable |
| OCPP 2.1 (Edition 1) | Experimental |

## Target Users

- EV charging infrastructure developers who need a backend CSMS
- QA teams building Charge Point simulators for conformance testing
- Integrators connecting charge networks to fleet or energy-management systems

## How to Use These Docs

Read the files in order. Each file is self-contained.

| File | Contents |
|------|----------|
| [00-README.md](00-README.md) | This file — overview and index |
| [01-tech-stack.md](01-tech-stack.md) | Language, runtime, dependencies, package metadata |
| [02-architecture.md](02-architecture.md) | Folder tree, data flow, module dependency diagram |
| [03-design-system.md](03-design-system.md) | N/A for library; documents logging and error conventions |
| [04-pages-and-screens.md](04-pages-and-screens.md) | CLI entry points and example programs |
| [05-components.md](05-components.md) | Every reusable class, decorator, and helper function |
| [06-data-models.md](06-data-models.md) | All dataclass schemas for OCPP 1.6 and 2.0.1 |
| [07-api.md](07-api.md) | All OCPP message actions with fields and types |
| [08-business-logic.md](08-business-logic.md) | Routing rules, validation pipeline, error handling |
| [09-integrations-and-config.md](09-integrations-and-config.md) | Build, packaging, CI, dependencies |
| [10-code-review.md](10-code-review.md) | Bugs, security issues, code-quality findings |
| [11-rebuild-instructions.md](11-rebuild-instructions.md) | Step-by-step rebuild guide |

## Project Identity

- **Package name:** `ocpp`
- **PyPI slug:** `ocpp`
- **Current version:** `2.2.0rc1`
- **License:** MIT
- **Protocol standard:** Open Charge Point Protocol (OCPP), published by the Open Charge Alliance (OCA)
