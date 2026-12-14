# Phase 0 report

**No key was ever committed:** `git log --all --full-history -- "*Certs*" "*.key" "*key*.txt" "*.pem"` prints nothing. History rewriting is not needed. The key was still shipped **outside** git, in `Package.bat` zips, so the revocation request below still applies.

Branch / commits: `fix/phase-0-hotfixes` (from `main` at `f797d84`)

| Commit | What |
|---|---|
| `b6a7e5c` | chore(evac): in-progress EVAC work, committed as-is [B7-004] |
| `59444e0` | chore(bluetooth): in-progress BLE app screens [B7-004] |
| `c32b699` | chore(load-sim): in-progress BLE link/UI, BLE policy check [B7-004] |
| `9fab4ab` | chore(oscilloscope, ev-sim): Fit view button; voltage map verified [B7-004] |
| `27c5e5f` | docs(ocpp): OCPP reference PDFs [B7-004] |
| `d2e1109` | docs: review package and implementation guide in `docs/` |
| `0648ef8` | chore(git): ignore keys, certificates, per-PC settings, tool output [B5-001, A1-001] |
| `f1932fd` | fix(settings): stop tracking per-PC settings, ship `*.defaults.json` [A1-001] |
| `8c707c1` | fix(package): `git archive` zip [B5-001, B7-003] |
| `1c630e7` | chore(security): gitleaks pre-commit hook, CONTRIBUTING [B5-001, B7-004] |
| `3a1049a` | fix(evac): CSMS upload path, size cap, per-run token [B5-002] |
| `557e13e` | fix(evac): Host/Origin/JSON guard, no tracebacks [A2-003, B5-004, B5-005] |

Commits use the repo's existing author identity (`Abhishek1`), passed per command; the git config was not changed.

## Findings closed

- **B5-001** (code part): keys and certs ignored; zip built by `git archive`. The owner still needs to request revocation.
- **A1-001** (git part): `Load_Sim/load_sim_settings.json` and `Bluetooth/data/brownout_no_ack.json` are no longer tracked. Neutral `*.defaults.json` files ship instead, and the loaders fall back to them.
- **B7-004**: the working tree was committed in 5 topic groups; `git status --porcelain` is empty.
- **B5-002**: upload traversal, oversized bodies and tokenless uploads are refused.
- **A2-003 / B5-004**: the EVAC guard is in place.
- **B5-005**: no tracebacks in EVAC responses.

## Findings partly done

- **B7-003**: `Package.bat` is the interim `git archive` version. CI-built zips come in Phase 7.
- **Gitleaks hook**: `.pre-commit-config.yaml` (gitleaks `v8.30.1`, the newest v8 tag on 2026-12-14) and `CONTRIBUTING.md` are committed. The hook is **not installed** in this clone: `pre-commit install` downloads gitleaks and changes how every later commit runs on this PC, so the owner should run it.

## Verify results

| Check | Result |
|---|---|
| `git check-ignore -v ".../Prod_RMS_Certs/mqtts_client_key.txt"` | pass: `.gitignore:80:**/*_Certs/` |
| `git status --porcelain` | pass: empty |
| Tracked `*.key`, `*.pem`, `*key*.txt`, `_Certs/`, `*_settings.json` | pass: none (the only `settings.json` is `RMS/tests/fixtures/settings.json`, a test fixture) |
| EVAC suite (`python -m unittest discover -s tests`, the command in the EVAC README; EVAC uses unittest, not pytest) | pass: **196 tests OK**, 17 of them new (`test_csms_upload.py` 10, `test_web_guard.py` 7) |
| `Package.bat` → zip content scan | pass: 1533 entries, no key, cert, settings, logs or Results. The phase file's `findstr "key pem Certs settings.json"` also matches 5 harmless files (`config/ocpp_config_keys.json`, `evac/ocpp/certs.py` (the test-CA generator), the Keysight driver, `RMS/tests/fixtures/settings.json`, `src/lib/queryKeys.ts`). Phase 7's CI check must use exact patterns (`\.key$`, `\.pem$`, `_Certs/`, `key[^/]*\.txt$`), not substrings. |

## Acceptance steps from 03 run

- **1.2 (zip content):** pass on the `Package.bat` zip, with exact patterns as above.
- **12.1 (LAN upload refused):** proven on loopback by `test_csms_upload.py`, against the real handler, with encoded `\`, raw `\`, an absolute `C:\` path, no token, and a 1 GB `Content-Length`. Not yet run from a second PC (needs bench check).
- **12.2 (EVAC cross-origin POST is 403):** pass, in `test_web_guard.py`.

## Needs bench check

- A real charger's `GetDiagnostics` upload to the new `upload_url` (`http://<pc>:9080/u/<token>/`). The simulator PUTs to `<location>/diag_<id>.log` and passes. A real charger that POSTs **multipart** data to the location gets the raw multipart body saved, the same as before this fix; that behaviour did not change.
- `curl -X PUT --data x "http://<test-pc>:9080/C:%5CUsers%5CPublic%5Cpwn.txt"` from a second PC during an EVAC run → 404, and no file is created.

## Owner actions (the agent cannot do these)

- [ ] **Request revocation and re-issue** of the production RMS client certificate in `EVAC Testing/Prod_RMS_Certs` and the RMS Dev key (`RMS/example_certs/RMS_Certs/Dev`). Both were in every `Package.bat` zip made before today. Ticket number: ____
- [ ] List who received a `Rootline_<date>.zip` and ask them to delete it.
- [ ] Don't run EVAC with `net_mode=sim` (internet tunnel) until Phase 5 is merged.
- [ ] Run `pip install pre-commit && pre-commit install` in this clone.

## Found, not fixed

- `Test_Automation/Bluetooth/.gitignore` already ignored `data/brownout.json` while its twin `brownout_no_ack.json` was tracked. Both are now consistent.
- The local `Review/` folder (your working copy of the review package) is now git-ignored. The tracked copies live in `docs/review` and `docs/implementation`.
- Git warns "LF will be replaced by CRLF" on many files: `core.autocrlf` is on and `.gitattributes` has no `* text=auto`. This is harmless, but Phase 7 should add `* text=auto eol=lf` (keeping `*.bat -text`) so all machines agree.

## Decisions taken (with reason)

- **Output-folder ignores are anchored** to `Test_Automation/*/logs/` and so on, rather than the phase file's `Test_Automation/**/reports/`. The `**` form would hide new files in `Oscilloscope/oscilloscope/reports/`, which is a source package.
- **`Bluetooth/data/commands.json` and `ble_command_function.json` stay tracked** (with `!` exceptions). They are the shared command library and BLE UUID settings, not per-PC state. `commands.backup-*.json` was untracked.
- **The upload response code** for a missing or zero `Content-Length` is 413, as the phase file says (not 411).
- **EVAC tests use unittest** (the project's own convention), so the new tests are `unittest.TestCase`s; they also run under pytest.
- **EvacError responses** keep their message, cause and fix, minus the traceback that the old wrapper added to every error.
