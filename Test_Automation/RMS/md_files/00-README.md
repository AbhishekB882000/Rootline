# Exicom RMS Logger — Rebuild Documentation

## Project Overview

**Exicom RMS Logger** is a browser-based desktop dashboard for EV-charger engineers. It connects to an Exicom RMS Azure Event Grid MQTT broker, subscribes to live telemetry from AC chargers, streams and decodes MQTT packets in real time, and automates validation test sequences with PDF report generation.

The tool runs locally on a Windows PC (Flask dev server on `http://localhost:5000`). There is no cloud backend — all data lives in memory during a session. Persistence is limited to JSON config files on disk.

## Target Users

- Exicom QA / field engineers testing AC charger firmware over RMS
- Automation engineers validating boot-up and communication sequences

## How to Use These Docs

Each file below is self-contained and covers one aspect of the project.  
Read them in order for a full rebuild, or jump to a specific file.

## File Index

| # | File | Contents |
|---|------|----------|
| 01 | [01-tech-stack.md](01-tech-stack.md) | Stack, versions, dependencies |
| 02 | [02-architecture.md](02-architecture.md) | Folder tree, data flow, Mermaid diagram |
| 03 | [03-design-system.md](03-design-system.md) | Design tokens, typography, color palette |
| 04 | [04-pages-and-screens.md](04-pages-and-screens.md) | All screens, layout, text, states |
| 05 | [05-components.md](05-components.md) | Reusable UI components |
| 06 | [06-data-models.md](06-data-models.md) | JSON schemas and data structures |
| 07 | [07-api.md](07-api.md) | Every HTTP endpoint |
| 08 | [08-business-logic.md](08-business-logic.md) | Rules, validations, workflows |
| 09 | [09-integrations-and-config.md](09-integrations-and-config.md) | MQTTX CLI, certs, env, deploy |
| 10 | [10-code-review.md](10-code-review.md) | Bugs, security, performance findings |
| 11 | [11-rebuild-instructions.md](11-rebuild-instructions.md) | Step-by-step rebuild plan |
