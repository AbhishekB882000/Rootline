# Phase 0: Urgent secrets and security hotfixes

**Findings:** B5-001, B7-004, A1-001 (git part only), B5-002, A2-003/B5-004, B5-005
**Why first:** a production private key is in every zip, and any device on the LAN can write files onto the test PC. Each fix is small and self-contained, and nothing else should be committed until they're done.
**Branch:** `fix/phase-0-hotfixes`

---

## Owner actions (a person does these, not the agent)

- [ ] Email the RMS certificate owner: the production MQTT client key for the EVAC charger (`Prod_RMS_Certs`) and the RMS Dev key were included in Rootline zips handed out before today. Ask for **revocation and re-issue**. Record the ticket number in the Phase 0 report.
- [ ] List everyone who received a `Rootline_<date>.zip` and ask them to delete it. New zips come from CI only (Phase 7).
- [ ] Until Phase 5 is merged, don't run EVAC with `net_mode=sim` (the internet tunnel).

---

## Task 0.1: Stop secrets and machine state reaching git (B5-001, A1-001)

1. Append to `.gitignore` (keep the existing lines):

   ```gitignore
   # --- secrets (B5-001) ---
   **/*_Certs/
   **/certs/
   **/*.key
   **/*key*.txt
   **/*.pem
   **/*.p12
   **/*.pfx
   !**/tests/fixtures/**
   # --- per-PC state (A1-001) ---
   Test_Automation/**/*_settings.json
   !Test_Automation/**/*_settings.defaults.json
   Test_Automation/**/profiles.json
   Test_Automation/**/config/*_installed.json
   Test_Automation/**/config/sync_map.json
   Test_Automation/**/data/*.json
   !Test_Automation/**/data/*.defaults.json
   # --- tool output that must never be committed ---
   Test_Automation/**/logs/
   Test_Automation/**/Results/
   Test_Automation/**/sessions/
   Test_Automation/**/reports/
   Test_Automation/**/captures/
   Test_Automation/**/uploads/
   ```

   Before adding `Test_Automation/**/data/*.json`, list the tracked files under any `data/` folder (`git ls-files "Test_Automation/**/data/*.json"`). If one is a real input file (a lookup table, test vectors) and not per-PC state, keep it tracked: add a `!` exception for it and name it in the report.

2. For every tracked per-PC file (at least `Test_Automation/Load_Sim/load_sim_settings.json`):
   - copy it to `<name>.defaults.json`, reset to neutral values (no COM port, no IP, no absolute path)
   - run `git rm --cached <file>`
   - change the tool's settings loader so that, when the real file is missing, it copies `*.defaults.json`. This is a temporary bridge; Phase 2 moves settings to `%APPDATA%`.
3. Check the key is now ignored: `git check-ignore -v "Test_Automation/EVAC Testing/Prod_RMS_Certs/mqtts_client_key.txt"` must print a rule.
4. Check git history: `git log --all --full-history -- "*Certs*" "*.key" "*key*.txt" "*.pem"`. If **any** key was ever committed, write it at the top of the report as **"HISTORY CONTAINS SECRETS"** and do not rewrite history yourself. The owner decides between `git filter-repo` and accepting the risk now that the key is revoked.

## Task 0.2: `Package.bat` must not ship anything git doesn't track (B5-001, B7-003 interim)

Replace the robocopy exclude list with:

```bat
@echo off
setlocal EnableExtensions
cd /d "%~dp0"
git rev-parse --is-inside-work-tree >nul 2>&1 || (echo This folder is not a git clone. Package from a clone. & pause & exit /b 1)
for /f %%s in ('git status --porcelain') do (echo Commit or stash your changes first. Packaging needs a clean tree. & pause & exit /b 1)
for /f %%d in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HH-mm-ss"') do set "STAMP=%%d"
for /f %%v in ('git describe --tags --always') do set "VER=%%v"
set "ZIP=%~dp0dist-release\Rootline_%VER%_%STAMP%.zip"
if not exist "%~dp0dist-release" mkdir "%~dp0dist-release"
git archive --format=zip -o "%ZIP%" HEAD || (echo git archive failed & pause & exit /b 1)
echo Created "%ZIP%"
pause
```

Add `dist-release/` to `.gitignore`. Phase 7 replaces this with CI-built zips. The local script stays only as a fallback.

## Task 0.3: Commit the working tree cleanly (B7-004)

1. `git status`. Group the ~40 modified files by tool or topic.
2. Commit each group separately, with a message describing it. Do **not** use `git add -A`; add paths explicitly.
3. When you're done, `git status --porcelain` lists nothing except ignored files. Untracked files that are neither code nor ignored go in the report, and are left alone.
4. Install the pre-commit secret scan:
   - add `.pre-commit-config.yaml` with the `gitleaks` hook (`repo: https://github.com/gitleaks/gitleaks`, pin a current tag, hook `gitleaks`)
   - add a "Developer setup" section to `CONTRIBUTING.md` (create the file): `pip install pre-commit && pre-commit install`.

## Task 0.4: EVAC mock CSMS upload, path traversal (B5-002)

File: `Test_Automation/EVAC Testing/evac/ocpp/csms.py` (`Handler._upload`, about lines 510–528).

1. Add `MAX_UPLOAD_BYTES = 64 * 1024 * 1024` as a module constant.
2. Replace the handler body with the fixed version from B5-002 in the report:
   - URL-decode the path, normalise `\` to `/`, keep only the basename, run it through `evac.util.safe_name`, and default to `diagnostics.bin`
   - `resolve()` the target, and refuse with 400 unless `target.parent == upload_dir.resolve()`
   - refuse a `Content-Length` that is missing, ≤0 or larger than the cap with 413
   - pick a unique name (append `_2`, `_3`, … never overwrite) and open it with `"xb"`
   - copy in 1 MiB chunks, stopping exactly at `Content-Length`; never read the whole body into memory at once.
3. **Per-run path token:** create `secrets.token_urlsafe(16)` when the CSMS starts. Only accept uploads under `/u/<token>/<name>`. Every other path gets 404. Put the token into the URL the CSMS gives the charger in `GetDiagnostics` / `UpdateFirmware` (find where that URL is built and add it there).
4. Tests in `Test_Automation/EVAC Testing/tests/test_csms_upload.py` (start the handler on `127.0.0.1` with port 0):
   - `PUT /u/<token>/..%5C..%5Cx.bat` writes `uploads/x.bat` and nothing outside
   - `PUT /u/<token>/C:%5CUsers%5CPublic%5Cpwn.txt` writes `uploads/pwn.txt` and nothing outside
   - `PUT /x.bin` (no token) returns 404
   - a `Content-Length` of 1 GB returns 413, and memory use doesn't grow
   - two uploads with the same name produce `name` and `name_2`.

## Task 0.5: Host/Origin guard on EVAC (A2-003 / B5-004)

In `Test_Automation/EVAC Testing/evac/web/app.py`, add the same `before_request` guard that RMS, OCPP and DLB use (copy it from `Test_Automation/RMS/app.py:109-117`): Host must be `127.0.0.1` or `localhost`; any `Origin` must match the Host; a POST must be JSON (otherwise 415).
Phase 1 moves all four copies into `rootline_common.web.local_only`; for now a copy is fine.

Tests: `Origin: http://evil.test` → 403; `Host: evil.test` → 403; a form-encoded POST → 415; a normal JSON POST from the same origin → 200.

## Task 0.6: No stack traces in EVAC responses (B5-005)

In `evac/web/app.py` around lines 55–62: log the full traceback with an incident ID (`uuid4().hex[:8]`) through the app logger, and return
`{"ok": false, "error": "Unexpected error", "incident": "<id>", "fix": "Send the EVAC log with incident <id> to the Rootline owner."}` with status 500.
Leave `EvacError` responses unchanged; they already give a cause and a fix.

---

## Verify

```bat
git check-ignore -v "Test_Automation/EVAC Testing/Prod_RMS_Certs/mqtts_client_key.txt"
git status --porcelain
git ls-files | findstr /i /r "\.key$ \.pem$ key.*\.txt$ _Certs\\ _settings\.json$"
cd "Test_Automation\EVAC Testing" && .venv\Scripts\python -m pytest -q
Package.bat   (then: tar -tf dist-release\Rootline_*.zip | findstr /i "key pem Certs settings.json" → prints nothing)
```

Acceptance steps (03): step 1.2 (zip check), and steps 12.1 and 12.2 (security spot checks).

## Done when

- [ ] No key, certificate or per-PC settings file is tracked, and the zip check prints nothing
- [ ] The working tree is clean and the pre-commit gitleaks hook is installed
- [ ] B5-002 tests pass; EVAC refuses traversal, tokenless uploads and oversized bodies
- [ ] EVAC returns 403/415 for cross-origin or non-JSON requests, and no tracebacks
- [ ] The owner has sent the key revocation request (ticket number in the report)
