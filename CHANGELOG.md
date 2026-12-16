# Changelog

All notable changes to Rootline. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/). The version comes from the root `VERSION` file; a release is a commit of `VERSION` and this file, then the tag `vX.Y.Z` (see `CONTRIBUTING.md`).

Finding IDs (A…, B…) refer to `docs/review/01_Review_Report.md`. Each phase's details are in `docs/implementation/reports/`.

## [Unreleased]

### Fixed
- EVAC TC_02 over the charger's SIM (Cloudflare tunnel): OCPP never connected. The mock CSMS accepted only `/<random code>/ocpp/<ID>` through the tunnel, but the charger firmware ignores the OCPP path setting (0x60) and always dials `/ocpp/<charge point ID>`, so every attempt was refused ("the path does not carry this run's tunnel token"). The tunnel URL is now `wss://<random host>/ocpp`; only the charger under test's serial and charge point ID are accepted, and the host is new every run. Checked on a SPIN AIR LC (firmware 35.32.9.77): connected and BootNotification in 14 s.
- EVAC: when OCPP does not connect, the result says why the mock CSMS refused the charger (the last refusal and how often), not only the list of possible causes.

## [1.0.0-rc.7] - 2026-12-16

### Added
- **Knowledge Points** on Learning & Improvement (replaces "Recent Lessons & RCAs"): everyone with the tester or admin role adds a lesson (**Add knowledge point**) and edits any lesson or RCA in place. Each shows who added it and who edited it last; the history button shows every change with who made it. Only an admin can delete (also on a Knowledge Base entry's page); the delete stays in the history.
- The shared records (Worker) and the agent refuse a save from anyone who isn't an admin that leaves out a knowledge entry (403 `admin_required`), so the rule holds outside the portal too. For records kept on a PC this needs the agent from this release.

### Changed
- Editing a knowledge entry records only the fields that changed (and the old title), not every field of the form.
- "Install the Rootline Agent" downloads the installer directly (`Rootline-Setup-<version>.exe` of the portal's own version) instead of opening the GitHub releases page, when `VITE_AGENT_DOWNLOAD_URL` is a GitHub releases page. Publish a release's draft before people use the portal built from it: until then the link answers 404.

## [1.0.0-rc.6] - 2026-12-15

### Added
- **Start agent** in the portal. When the agent is installed but not running, the Retry button becomes **Start agent** (also in "Connect this PC"): it starts the agent on this PC and reconnects. The browser asks "Open Rootline Agent?" the first time. The installer registers a per-user `rootline-agent://` link for this; the link can only start the agent (nothing in it is passed on) and pairing still needs the code. Agents installed with an earlier installer need this installer once.

### Changed
- An agent started while another Rootline agent already runs on its port (the Start agent link, autostart, a second double-click) now says so and exits quietly, instead of stopping with "Port … is used by node.exe".

## [1.0.0-rc.5] - 2026-12-15

### Fixed
- The agent installer no longer offers "Install for all users". Choosing it asked for an administrator, and when the admin was another Windows account the agent was installed into that account's profile and started only when that account signed in, so the portal kept saying "Agent not running". It now always installs for the person running it, without admin rights. If you chose "all users" with 1.0.0-rc.4: uninstall Rootline Agent (Settings → Apps), then run this installer.

## [1.0.0-rc.4] - 2026-12-15

The first release with the agent installer attached (the release builds of 1.0.0-rc.2 and rc.3 failed at the installer step).

### Fixed
- The installer build's signature check of the Python installer runs Windows PowerShell with its own modules: started from a PowerShell 7 step it inherited PSModulePath and could not load `Get-AuthenticodeSignature`.

## [1.0.0-rc.3] - 2026-12-15

Not released: its release build failed at the installer step (fixed in 1.0.0-rc.4).

### Fixed
- The release build installs the Inno Setup it is tested with (6.7.3, pinned SHA256) instead of relying on the runner image or Chocolatey, which now installs Inno Setup 7.

## [1.0.0-rc.2] - 2026-12-15

The hosted portal keeps records online for everyone (only the URL and a company login are needed), and PCs that run tests get the agent from a one-click installer.

### Added
- Shared records on the hosted portal: tasks, issues, test plans and the rest are kept online (`worker/`: a Durable Object behind `/api/v1` on the `rootline` Worker) with the same ETag saving, conflict merge and backups (last 3 saves, 14 daily) as on a PC. Only the URL is needed to use records; nothing is installed. The API is off (503) until the Cloudflare Access login is set up, and checks every request's Access token (signature, audience, expiry). Roles for the shared records (first sign-in is admin; Settings → People and roles), admin restore in Settings → Backups, and **Copy records from this PC…** to merge a PC's records in.
- `Rootline-Setup-<version>.exe`: a per-user installer (no admin rights) for PCs that run tests. It installs the agent, tools, local portal and portable Node, installs Python 3.12 for the user if missing (python.org installer, pinned SHA256 and signature checked at build time), starts the agent at sign-in and opens the portal. Built by `scripts/build_installer.py` (Inno Setup) and attached to each release.

### Changed
- The hosted portal does not look for an agent on `127.0.0.1` until the browser has paired with one, so people who only use records get no local-network prompt. "Connect this PC" and the Tools page link to the installer.
- The local portal (`http://localhost:5173`) still keeps its records on its PC, for working offline.

## [1.0.0-rc.1] - 2026-12-15

The release candidate for 1.0.0: the review's correction plan, Phases 0 to 7. Phase 8 (deploy and fresh-machine acceptance) signs it off; 1.0.0 is then tagged from the same code with only this heading and `VERSION` changed.

### Security (Phase 0: urgent secrets and security hotfixes)
- Keys and certificates out of the repository and the zip; pre-commit gitleaks; EVAC upload path sanitised; local-only web APIs. A1-001, A2-003, B5-001, B5-002, B5-004, B5-005, B7-003, B7-004

### Added (Phase 1: shared foundation)
- `rootline_common`: config (`%APPDATA%\Rootline\config.json`), data root checks, session naming, sessions index, audit, lifecycle, app logs; one launcher for every tool; hashed `requirements.lock` per tool; `VERSION`. A1-003, A2-004, A5-001, B1-001, B1-004, B10-001, B6-001, B7-002

### Changed (Phase 2: every tool uses the data root, start-time naming and sessions)
- No tool writes into its program folder; a session starts at Start/Connect/Record and ends as completed, aborted or failed; data is refused rather than lost without a data folder. A1-001, A1-002, A2-003, A3-001, A3-002, A3-003, A3-004, A3-005, A3-006, A4-001, B3-001, B3-002, B3-003, B3-004, B4-001, B5-004, B5-005, B5-006

### Added (Phase 3: the Rootline agent)
- One local API on `127.0.0.1:47800`: pairing, roles, manifest-only tool launch and stop, data root, sessions, records on disk with ETags and backups. A2-004, A4-001, A5-001, A5-002, A5-003, B2-002, B2-003, B2-004, B4-003

### Changed (Phase 4: portal, local and hosted)
- The portal talks only to the agent; records live in `{dataRoot}\portal\db.json`; nothing is lost silently (read-only mode, NOT SAVED banner, conflict merge); the actor is the Windows user; `serve.mjs` release server. A2-002, A5-001, A5-002, A5-003, B2-001, B2-002, B2-004, B7-002, B9-001

### Security (Phase 5: network security and safe defaults)
- The CSMS servers listen on the chosen bench adapter, refuse unknown charger IDs at the handshake, optional OCPP security profile 1; tunnel URLs carry a per-run token; every other listener is loopback; invalid config gives a readable error everywhere. A1-004, B5-003, B6-001, B6-002

### Fixed (Phase 6: robustness and cleanup)
- Logging instead of print; no silent `except: pass`; Load_Sim restart cap; Windows-only entry points; tool addresses from config; the AC library fetched on demand. B1-002, B1-003, B10-002, B10-003, B10-004, B3-001, B3-003, B4-002, B9-002

### Added (Phase 7: CI, tests, packaging and release)
- CI on every push and pull request (secrets, portal, agent, Python suites, dependency audits, clean tree); an end-to-end smoke test; release zip built only by CI with the portable Node runtime and a content check; hosted deploy from the same tag after approval (`wrangler.jsonc`, security headers). B7-001, B7-002, B7-003, B8-001, B8-002

### Security (Phase 7: dependency audits)
- EVAC: `cryptography` 46.0.7 → 51.0.1 (bundled OpenSSL GHSA-537c-gmf6-5ccf, PYSEC-2026-3552/3553/3554).
- Portal dev tools: `cross-spawn` 7.1.2 (via `npm audit fix`); `unzipper` pinned to 0.12.5 through `overrides` (Zip Slip; only ExcelJS's Node streaming reader uses it, which the portal doesn't).
