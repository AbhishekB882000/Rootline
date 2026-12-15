# Phase 7 report

Branch: `fix/phase-7-ci`, stacked on `fix/phase-6-robustness` (`8a431aa`). Nothing is pushed, no tag exists, and nothing ran on GitHub or Cloudflare: the workflows were checked by running each job's commands on this PC (results below). Their first real run happens when the owner pushes.

| Commit | What |
|---|---|
| `4b92049` | test(ble): All Command Test tab runs against a temp Rootline config [B8-001] |
| `58250c6` | fix(deps): cryptography 51.0.1 for EVAC; npm audit clean at high [B7-001] |
| `9b5e9ea` | test(e2e): smoke test of agent, serve.mjs, pairing and a tool session [B8-002] |
| `fddf12c` | ci: secrets, portal, agent, Python suites, audits and clean tree [B7-001, B8-001] |
| `d5b34d1` | build(release): zip and hosted portal from one tag [B7-002, B7-003] |
| (this) | docs: CHANGELOG, CONTRIBUTING, Phase 7 report |

## What exists now

- **`.github/workflows/ci.yml`** runs on every push to a branch, every pull request, and as a reusable workflow (`workflow_call`) for releases. Default `permissions: contents: read`; every third-party action is pinned to a full commit SHA (the tag in a comment, peeled to the commit for annotated tags).

  | Job | Runner | What it runs |
  |---|---|---|
  | `secrets` | ubuntu | gitleaks on the full history (`fetch-depth: 0`) |
  | `portal` | ubuntu + windows | `npm ci`, `tsc -b`, `eslint .`, `vitest run`, `vite build`, `npm audit --audit-level=high`, the old-launch-message grep, `gen-readme-tools --check`, `check:data`; on Windows also the smoke test |
  | `agent` | ubuntu + windows | `npm run test:agent` (standard library only, no `npm ci`) |
  | `python-common` | windows + ubuntu | `_common` lock with hashes, the shared test lock, editable `rootline_common`, `ruff check Test_Automation scripts`, `pytest Test_Automation/_common/tests` (repo rules, bind rule, netsel) |
  | `python-tools` | windows | one job per tool: its own `requirements.lock` with hashes, editable `rootline_common`, then its suite exactly as on this PC (unittest or pytest `-m "not hardware"`; Load_Sim's four test scripts), headless (`QT_QPA_PLATFORM=offscreen`) |
  | `python-audit` | ubuntu | `pip-audit --require-hashes` on every `requirements.lock` |
  | `clean-tree` | ubuntu | `scripts/check_release_content.py --git --tools`: no keys, certificates, `*_Certs/`, per-PC `*_settings.json` (shipped `*.defaults.json` allowed), tool output or "- Copy" duplicates tracked; `tools.json` valid against `shared/tools.schema.json` |

- **`scripts/smoke.mjs`** (7.2): a real agent and `serve.mjs` as child processes, a temp config folder and data root (path with a space, `&`, `é`), pairing with the test-only code (`ROOTLINE_AGENT_TEST_CODE`, honoured only when `NODE_ENV=test`; unit-tested), a dummy tool from a test `tools.json` whose `.bat` starts and finishes a session through `rootline_common`, then `GET /v1/sessions?limit=2` must list it.
- **`.github/workflows/release.yml`** (7.4), on a `v*` tag:
  1. all of CI (`uses: ./.github/workflows/ci.yml`);
  2. fails unless the tag equals `v` + `VERSION` and `CHANGELOG.md` has that version's section;
  3. builds `dist/` (local) and `dist-hosted/` (hosted, `VITE_MIN_AGENT_VERSION` = the version, `VITE_AGENT_DOWNLOAD_URL` = the release page) plus `dist-hosted/agent/latest.json` (`scripts/release_notes.py`);
  4. builds the zip with `scripts/build_release_zip.py`, which runs the content check on the result;
  5. drafts the GitHub Release (marked pre-release for `-rc` versions) with the zip and `SHA256SUMS.txt`, using `gh` (no third-party release action);
  6. deploys `dist-hosted` with `cloudflare/wrangler-action` in the `production` environment, so a reviewer approves each deploy.
- **`scripts/build_release_zip.py`** (7.4 step 3): `git archive HEAD` (tracked files only; `.gitattributes` `export-ignore` leaves out `docs/review`, `docs/implementation`, audit papers, `archive`, `.github`, `.claude`, and every test suite), adds the fresh `dist/`, downloads `node-v<.nvmrc>-win-x64.zip` from nodejs.org, **checks its SHA256 against the published `SHASUMS256.txt`**, puts `node.exe` and its `LICENSE` in `runtime/node/`, runs the content check (the zip is deleted if it fails) and writes `SHA256SUMS.txt`. Everything is under one top folder `Rootline_vX.Y.Z/`.
- **Portable Node:** `Rootline.bat` and `agent/Rootline-Agent.bat` use `runtime\node\node.exe` when it is there, otherwise Node from PATH. `Rootline.bat` prints which Node it uses (03 step 2 already asks for that).
- **`.nvmrc`** pins `22.24.0` (the current Node 22 LTS on nodejs.org), used by CI and by the zip's runtime.
- **`wrangler.jsonc`** as in P7 7.5, and **`public/_headers`**: CSP `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' fonts.googleapis.com; font-src fonts.gstatic.com; connect-src 'self' http://127.0.0.1:47800 http://localhost:47800; frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'`, plus `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin` and `X-Frame-Options: DENY`.
- **`CHANGELOG.md`** (Keep a Changelog): the `1.0.0-rc.1` section lists the closed finding IDs by phase, taken from the phase reports.
- **`CONTRIBUTING.md`**: the checks to run, the exact CI check names to require on `main`, the `production` environment and its secrets, the `MIN_AGENT_VERSION` rule, and the release steps.
- **`Package.bat`** first prints "Developer build. Official releases come from GitHub Releases." (7.6).
- **`Test_Automation/_common/requirements-test.lock`**: hashed `pytest` 8.4.2 and its dependencies (the same pins as OCPP's lock), for RMS and Thermal Logger, whose own locks have no test runner, and for `python-common`.

## Decisions taken in this phase

| Decision | Why |
|---|---|
| **The workflows were not run on GitHub.** Each job's commands were run on this PC instead (below). | Pushing, tagging and touching GitHub or Cloudflare are owner actions. The first push is the first real CI run; the Linux jobs (portal, agent, python-common) have never run on Linux. |
| **`pip-audit` fails on any known vulnerability**, not only High or Critical, with one reviewed exception: `PYSEC-2026-1845` (pytest `tmpdir`, local, low impact). | pip-audit has no severity filter; failing on everything is stricter than P7 asks. The pytest fix needs pytest 9, which needs `pytest-asyncio` 1.x, a breaking change for the OCPP suite. The exception is written in `ci.yml` with its reason and when to remove it. |
| **EVAC `cryptography` 46.0.7 → 51.0.1.** | The audit found the bundled-OpenSSL advisory (High) and three more; 49.0.0 still had PYSEC-2026-3552, so it went to the newest release. Certificate generation (test CA, untrusted CA) and a TLS server context were checked; the EVAC suite passed. |
| **`npm audit fix` plus `overrides: { unzipper: 0.12.5 }`.** | `npm audit --audit-level=high` failed on cross-spawn (eslint's) and unzipper (ExcelJS's). npm's own fix for unzipper is a downgrade of ExcelJS to 1.7. unzipper is only used by ExcelJS's Node streaming reader, which the portal doesn't call, and the browser bundle has none of its code; the override clears the audit without touching the shipped portal. `npm run gen:workbook` output is unchanged. |
| **One Python checker for the clean tree and the zip** (`scripts/check_release_content.py`) instead of the `findstr` line in 03 step 1.2. | The `findstr` pattern matches by substring: `key` hits `keyboard.py`, `Copy` hits the `CopyText` component. The checker matches folder names and file patterns, allows `*.defaults.json` and `.env.example`, and prints each offending path. It runs on the git tree (CI) and on the zip (release). |
| **The zip has one top folder `Rootline_vX.Y.Z/`** and carries `node.exe` with Node's `LICENSE`. | Unzipping never spills files; Node's licence must travel with its binary. |
| **`.nvmrc` = `22.24.0`** (exact), not `22.12`. | CI and the zip's runtime must use the same, reproducible Node. `Rootline.bat` and `engines` still accept any 22.12+. |
| **The theme script moved to `public/theme-init.js`.** | It was the only inline script; with it gone the CSP can be `script-src 'self'` with no hash to keep in step. It still runs before first paint. |
| **`style-src` allows `'unsafe-inline'`.** | Charts and the UI set inline styles; style injection is far lower risk than script, and scripts stay strict. |
| **No sibling locks in `python-tools`.** | Calibration's and EV Simulator's own locks are what their launchers install, and their venvs here hold exactly that; the CI job mirrors a real install. |
| **`pytest` for RMS and Thermal Logger comes from `_common/requirements-test.lock`** (hashed, the pins OCPP's lock already had). | Their locks have no test runner. A shared hashed file keeps `--require-hashes` everywhere. |
| **`CHANGELOG.md` starts at `1.0.0-rc.1`**, the current `VERSION`, not `1.0.0`. | The release job needs a section for the tagged version. 1.0.0 is tagged after Phase 8 with only the heading and `VERSION` changed (written in the entry). |
| **The GitHub Release is a draft**, marked pre-release for `-rc` tags, created with `gh` (preinstalled on runners). | Phase 8 signs it off; no third-party release action to pin and trust. |


## Verify results (on this PC)

| Check | Result |
|---|---|
| `npx tsc -b`, `npx eslint .`, `npx vite build`, `npm run check:data`, `npm run check:readme` | pass |
| `npx vitest run` | pass: 30/30 |
| `npm run test:agent` (includes the test-only pairing code test) | pass: 50/50 |
| `npm audit --audit-level=high` | pass (after the fixes above; moderate advisories in ExcelJS's dev-only tree remain) |
| `node scripts/smoke.mjs` | **PASSED**: agent up, `serve.mjs` serves the portal, paired, dummy tool launched, its session (`completed`) listed by `GET /v1/sessions?limit=2` |
| `ruff check Test_Automation scripts` | pass |
| `pytest Test_Automation/_common/tests` | pass |
| Every tool suite exactly as the `python-tools` matrix runs it, each with an **empty temp `ROOTLINE_CONFIG_DIR`** (no data root, as on a runner), `QT_QPA_PLATFORM=offscreen` | pass: Bluetooth 156, Calibration 39, DLB 91, EVAC 225, EV_Simulator 31, Energy Meter 66, Oscilloscope 175, Serial 64, RMS 264, Thermal Logger 5, OCPP 507, Load_Sim 4 scripts ALL PASSED |
| Bluetooth before the fix, with an empty config | **hung** in `Tab.test_tab_runs_and_stops` (the data-folder dialog). Fixed in `4b92049`; it had passed earlier only because the real config had a data root |
| EVAC after the `cryptography` upgrade | 225/225 in 4 of 5 full runs; one run had a single failure that didn't reproduce in the next four (name not captured). Certificates + TLS context checked by hand |
| `pip-audit --require-hashes` on all 13 locks and the test lock | pass with the one documented exception |
| `check_release_content.py --git --tools` | pass: 0 of 1456 tracked files flagged; `tools.json` valid |
| `build_release_zip.py` (full, with Node) | pass: Node 22.24.0 SHA256 matched `SHASUMS256.txt`; content check 0 flagged; ~88 MiB. Extracted to a path with a space, `&` and `é`: `runtime\node\node.exe` runs `serve.mjs`, `/` and `/theme-init.js` answer 200 |
| Zip from the committed tree | no `.claude`, `.github`, `docs/`, `agent/test` or test suites inside |
| `release_notes.py 1.0.0-rc.1 --latest-json …` | writes `latest.json` and the notes from the CHANGELOG section |
| `ci.yml`, `release.yml` parsed with PyYAML; every `uses:` pinned to a 40-character SHA; every matrix tool folder has a lock | pass |
| The real `%APPDATA%\Rootline` | unchanged by all of the above |

## Needs a first real run (owner)

- **Push the branch**: the first CI run. The Linux jobs (`portal`, `agent`, `python-common` on ubuntu) have not run on Linux before; a Windows-only assumption may show up there.
- **The deliberate-failure check** from P7 Verify: a PR with a lint error, a failing test and a fake `test.key`; each must fail its job; then revert.
- **Push the tag `v1.0.0-rc.1`**: the release workflow should produce the zip, `SHA256SUMS.txt`, a draft pre-release and `dist-hosted`, then wait for production approval.
- **Download that zip on a clean PC** and run 03 step 1 (step 1.2 is now `python scripts\check_release_content.py --zip <zip>`).
- **Hosted headers**: after the first deploy, check in the browser that the CSP doesn't block fonts, the agent calls or charts (DevTools console), and that `_headers` is honoured by the Workers static-assets setup.

## Owner actions (GitHub and Cloudflare settings)

- Branch protection on `main` with the exact check names listed in `CONTRIBUTING.md`.
- The `production` environment with a required reviewer and the secrets `CLOUDFLARE_API_TOKEN` (Workers deploy, this account only) and `CLOUDFLARE_ACCOUNT_ID`.
- If the repository is owned by an organisation: a free `GITLEAKS_LICENSE` secret for the gitleaks action.
- In the Cloudflare dashboard, turn off automatic production deploys from the Git integration (Workers & Pages → rootline → Settings → Builds), so production comes only from `release.yml`.
- Still open from Phase 3/4: `hostedOrigin` in `agent/defaults.json`. `VITE_AGENT_DOWNLOAD_URL` is now set by the release workflow.

## Known gaps

- Moderate `npm audit` advisories in ExcelJS's dependency tree (glob, minimatch, uuid) remain; fixing them means replacing ExcelJS. They are below the High gate and not in the browser bundle's attack surface.
- `pip-audit` exception for pytest until the OCPP suite moves to pytest-asyncio 1.x.
- No suite needs hardware today, so `-m "not hardware"` deselects nothing yet; the convention is in `CONTRIBUTING.md`.

## Done when

- [x] `ci.yml` and `release.yml` exist (every job's commands pass on this PC; the first GitHub run and branch protection are **owner actions**)
- [x] The release zip is built only by CI, passes the content check, and includes `dist/` and the portable Node runtime (built and checked locally with the same script)
- [x] The hosted deploy runs from the same tag, after approval, using `wrangler.jsonc` (not run: no push/deploy from here)
- [x] `VERSION`, `CHANGELOG.md` are in place and the version shows in the portal, the agent and `session.json`; the first tag is an **owner action**
