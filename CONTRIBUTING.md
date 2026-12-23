# Contributing to Rootline

## Developer setup

Install the pre-commit secret scan once per clone. It runs gitleaks on every commit and stops one that contains a key, a certificate or a password [B5-001]:

```bat
pip install pre-commit
pre-commit install
```

Run it on the whole tree at any time with `pre-commit run --all-files`.

## Rules

- Never commit keys, certificates, per-PC settings (`*_settings.json`) or tool output (`logs/`, `Results/`, `sessions/`, `reports/`). `.gitignore` blocks them; don't force-add them.
- Certificates live only under `%APPDATA%\Rootline\certs\`.
- Commit messages use Conventional Commits and end with the review finding IDs, e.g. `fix(evac): sanitise CSMS upload path [B5-002]`.
- The implementation plan is in `docs/implementation/`; the review it answers is in `docs/review/`.

## Checks before a change is done

The same checks run in CI (`.github/workflows/ci.yml`) on every push and pull request:

```bat
npm ci && npx tsc -b && npx eslint . && npx vitest run && npx vite build && npm audit --audit-level=high
npm run test:agent
npm run check:readme && npm run check:data
node scripts\smoke.mjs                         (Windows; PYTHON = a Python with rootline_common's dependencies)
Test_Automation\_common\.venv\Scripts\ruff.exe check Test_Automation
Test_Automation\_common\.venv\Scripts\python.exe -m pytest -q Test_Automation\_common\tests
python scripts\check_release_content.py --git --tools
```

Each tool's own suite runs from its folder with its `.venv` (the command for each tool is in the `python-tools` matrix of `ci.yml`). No suite needs hardware today (instruments are faked). A future test that needs a real instrument must be marked `@pytest.mark.hardware` (register the marker in that tool's pytest config) or, in a unittest suite, skip itself unless `ROOTLINE_HARDWARE=1` is set; the pytest jobs in CI run with `-m "not hardware"`.

## Branch protection on `main` (owner, in GitHub settings)

Settings → Branches → add a rule for `main`:

- Require a pull request before merging.
- Require status checks to pass, and tick every CI job: `secrets (gitleaks, full history)`, `portal (ubuntu-latest)`, `portal (windows-latest)`, `agent (ubuntu-latest)`, `agent (windows-latest)`, `python-common (windows-latest)`, `python-common (ubuntu-latest)`, each `python-tools (<tool>)` (Bluetooth, Calibration, DLB, EVAC, EV_Simulator, Energy Meter, Oscilloscope, Serial, RMS, OCPP, Thermal_Logger, Load_Sim), `python-audit` and `clean-tree`.
- Require branches to be up to date before merging.
- Do not allow force pushes or deletions.

Also create the GitHub environment `production` (Settings → Environments) with at least one required reviewer, and add its secrets `CLOUDFLARE_API_TOKEN` (Workers deploy for this account only) and `CLOUDFLARE_ACCOUNT_ID`.

## Versions and releases

- The only version is the root `VERSION` file (semver). The portal, the agent (`/v1/health`), `rootline_common.version.APP_VERSION` and every `session.json` read it.
- **Raise `MIN_AGENT_VERSION` in `src/config.ts`** (the default of `VITE_MIN_AGENT_VERSION`) whenever the agent API changes in a way the portal depends on: a new endpoint, a changed response or a changed rule. A portal then tells users with an older agent to update it.
- To release: update `VERSION` (and the same version in `package.json` and `package-lock.json`) and add its section to `CHANGELOG.md`, commit, then tag `vX.Y.Z` and push the tag. `release.yml` runs all of CI, fails if the tag and `VERSION` differ, builds the zip (`scripts/build_release_zip.py`: `git archive`, `dist/`, a portable Node checked against nodejs.org's SHASUMS256, then the content check), drafts the GitHub Release with `SHA256SUMS.txt`, and deploys the hosted portal after a reviewer approves the `production` environment.
- Release zips come only from CI. `Package.bat` is a developer fallback.
