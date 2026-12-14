# Phase 7: CI, tests, packaging and release

**Findings:** B7-001, B7-002, B7-003, B8-001, B8-002, plus a gitleaks scan in CI
**Goal:** nothing reaches `main`, a release zip or the hosted site unless the same automated checks pass on a clean machine. The release zip and the hosted portal are built from one tag, so their versions always match.
**Branch:** `fix/phase-7-ci`

---

## 7.1 CI on every push and pull request: `.github/workflows/ci.yml`

| Job | Runner | Steps |
|---|---|---|
| `secrets` | ubuntu-latest | `gitleaks/gitleaks-action` (pinned to a commit SHA) on the full history (`fetch-depth: 0`) |
| `portal` | ubuntu-latest **and** windows-latest | `actions/setup-node` with `node-version-file: .nvmrc` and npm cache → `npm ci` → `npx tsc -b` → `npx eslint .` → `npx vitest run` → `npx vite build` → `npm audit --audit-level=high` → `findstr`/`grep` check that the old launch message is gone → `node scripts/gen-readme-tools.mjs --check` |
| `agent` | ubuntu-latest and windows-latest | `node --test agent/test` (Windows-only tests are skipped on Linux with a clear skip reason) |
| `python-common` | windows-latest and ubuntu-latest | `setup-python` 3.12 → `pip install --require-hashes -r Test_Automation/_common/requirements.lock` → `pip install --no-deps -e Test_Automation/_common` → `ruff check Test_Automation` → `pytest Test_Automation/_common/tests` (includes `test_repo_rules.py`) |
| `python-tools` | windows-latest | Matrix over the tools that have hardware-free tests (EVAC sim profile, Energy Meter simulated meter, OCPP demo, Load_Sim test mode, Bluetooth, DLB, RMS, Calibration, Oscilloscope, EV Simulator, Serial, Thermal Logger smoke test): install from the tool's `requirements.lock`, then `pytest -q`. Tests that need hardware use `@pytest.mark.hardware` and are deselected (`-m "not hardware"`). |
| `python-audit` | ubuntu-latest | `pip-audit -r <each lock>`; fail on High or Critical |
| `clean-tree` | ubuntu-latest | `git ls-files` checks: no `*.key`, `*.pem`, `*_Certs/`, `*_settings.json` (except `.defaults.json`), `*Copy*`; `tools.json` validates against its schema |

Rules:
- Pin every third-party action to a full commit SHA, and set `permissions: contents: read` by default.
- **Branch protection on `main`** (the owner sets it in GitHub settings): require pull requests, require all CI jobs to pass, no force-push. Write the exact checks to tick in `CONTRIBUTING.md`.

## 7.2 Tests that must exist by the end of this phase (B8-001, B8-002)

Check that these exist from the earlier phases. Add any that are missing:
- `_common`: every module (P1 list), the repo rules, and netsel / bind rules (P5)
- `agent`: the P3 list
- portal (vitest): `sessionHistory`, every `agentClient` error → UI state, db migration/merge, the actor rule, read-only mode when not connected, the NOT SAVED banner on a failed save
- one end-to-end smoke test (`scripts/smoke.mjs`, run in the windows `portal` job after the build): start the agent with a temp `ROOTLINE_CONFIG_DIR` and a temp data root → start `serve.mjs` → `GET /v1/health` → pair using a test-only `ROOTLINE_AGENT_TEST_CODE` env var (only honoured when `NODE_ENV=test`) → launch a dummy tool from a test `tools.json` (a `.bat` that writes a session via `rootline_common` and exits) → `GET /v1/sessions?limit=2` returns it → stop.

## 7.3 Versioning (B7-002)

- The single source is the root `VERSION` file (semver). The portal (`__APP_VERSION__`), the agent (`/v1/health`), `rootline_common.version.APP_VERSION` and every `session.json` read it.
- `CHANGELOG.md` in Keep a Changelog format. The first entry, `1.0.0`, lists the closed finding IDs grouped by phase (copy them from the phase reports).
- Release = commit `VERSION` and `CHANGELOG`, then tag `vX.Y.Z`. CI fails the release job if the tag and `VERSION` differ.
- `MIN_AGENT_VERSION` in `src/config.ts` is raised whenever the agent API changes. Document that rule in `CONTRIBUTING.md`.

## 7.4 Release workflow: `.github/workflows/release.yml` (on a `v*` tag)

1. Run all of `ci.yml` (`workflow_call`). Stop if anything fails.
2. **Build the portal twice:**
   - local: `vite build` → `dist/` (`VITE_DEPLOY_MODE=local`)
   - hosted: `vite build --mode hosted` → `dist-hosted/` (`VITE_DEPLOY_MODE=hosted`, `VITE_LOCAL_AGENT_URL=http://127.0.0.1:47800`, `VITE_MIN_AGENT_VERSION=<VERSION>`), plus `dist-hosted/agent/latest.json` = `{"version":"X.Y.Z","url":"<GitHub release asset URL>","notes":"<CHANGELOG section>"}`.
3. **Build the release zip (B7-003):**
   - start from `git archive HEAD` (so only tracked files can be included), excluding `docs/review/*`, `archive/**` and tests (`.gitattributes` `export-ignore`)
   - add `dist/` (the local build)
   - add a portable Node runtime: download `node-v22.x-win-x64.zip` from nodejs.org at a version pinned in `.nvmrc`/`release.yml`, **verify its SHA256** against the published `SHASUMS256.txt`, and extract `node.exe` into `runtime\node\`. `Rootline.bat` and `Rootline-Agent.bat` use `runtime\node\node.exe` when present, otherwise Node from PATH (Node is then no longer a prerequisite; update 03 step 2 to "reports the Node version it uses")
   - name it `Rootline_vX.Y.Z.zip` and run the 03 step 1.2 content check **in CI** (fail if anything matches)
   - attach the zip and a `SHA256SUMS.txt` to a GitHub Release (a draft until Phase 8 signs it off).
4. **Deploy the hosted portal** with `cloudflare/wrangler-action` (pinned SHA), `command: deploy`, using `dist-hosted`. Secrets: `CLOUDFLARE_API_TOKEN` (scoped to Workers for this account only) and `CLOUDFLARE_ACCOUNT_ID`. Use a GitHub **environment** named `production` with required reviewers, so a person approves each production deploy.

## 7.5 Cloudflare configuration in the repo

Add `wrangler.jsonc`, so the hosted deployment is reproducible and reviewable:

```jsonc
{
  "name": "rootline",
  "compatibility_date": "2026-12-01",
  "assets": { "directory": "./dist-hosted", "not_found_handling": "single-page-application" }
}
```

- Turn **off** automatic production deploys from the Cloudflare dashboard's Git integration (Workers & Pages → rootline → Settings → Builds), or limit them to non-production preview branches. Production deploys come only from 7.4 step 4. Check the current dashboard wording when doing this; the setting has moved before.
- Headers for the hosted site (through `_headers` in `public/`, or a Worker if `_headers` isn't supported for this setup; check the current docs): a `Content-Security-Policy` that allows `connect-src 'self' http://127.0.0.1:47800 http://localhost:47800`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, and `frame-ancestors 'none'`.

## 7.6 `Package.bat`

Keep it as a **developer-only** fallback (from Phase 0, using `git archive`). Its first line prints: "Developer build. Official releases come from GitHub Releases."

---

## Verify

- Open a PR with a deliberate failure in each job type (a lint error, a failing test, a fake key file `test.key`). Each must fail CI. Then revert.
- Push the tag `v1.0.0-rc.1` → the release workflow produces the zip, `SHA256SUMS.txt` and `dist-hosted`, and waits for production approval.
- Download the zip on a clean PC and run 03 step 1.

## Done when

- [ ] `ci.yml` and `release.yml` exist; every job passes on `main`; branch protection is on
- [ ] The release zip is built only by CI, passes the content check, and includes `dist/` and the portable Node runtime
- [ ] The hosted deploy runs from the same tag, after approval, using `wrangler.jsonc`
- [ ] `VERSION`, `CHANGELOG.md` and tags are in place; the version shows in the portal, the agent and `session.json`
