# Phase 1 report

Branch: `fix/phase-1-foundation`, stacked on `fix/phase-0-hotfixes` (`88e6a14`). Nothing is pushed.

| Commit | What |
|---|---|
| `47ab7b0` | feat(config): `shared/config.schema.json`, `config.example.json`, `.env.example`, `VERSION` = `1.0.0-rc.1` [B6-001, B7-002] |
| `3754246` | feat(common): `Test_Automation/_common` = `rootline_common` package and its tests [A1-003, B10-001] |
| `18b70f6` | feat(tools): `Test_Automation/tools.json`, `shared/tools.schema.json`, consistency test [A2-004] |
| `0144c3c` | chore(deps): bounded `requirements.txt`, hashed `requirements.lock` for every tool and `_common` [B1-001] |
| `c4058b9` | feat(launch): `_common/launch_tool.cmd`; every tool `.bat` calls it [B10-001, B1-001, B1-004] |
| `cf740f5` | chore(versions): `engines`, `.nvmrc` = 22, `.python-version` = 3.12 [B1-001] |
| `c6ed484` | feat(portal): `src/config.ts`, `writeStored` returns boolean, `writeCritical` + `StorageWriteError`, `__APP_VERSION__` [A5-001] |

## What exists now

- **`rootline_common`** (Python 3.12): `paths` (data root check: exists, writable, free space), `config` (atomic save + `.bak`, schema check), `naming` (D5 session names), `session` (start/finish/abort, `sessions_index.json` with a file lock, corrupt index kept as `.corrupt-<ts>`), `audit`, `lifecycle` (clean shutdown on close/logoff/shutdown), `applog`, `web` (`local_only` guard, error responses with cause and fix), `runinfo`, `ui` (data-root prompt for Qt, tkinter and console). No tool uses it yet; Phase 2 wires it in.
- **`tools.json`**: the 12 tools with id, portal id, code (D5), folder, launcher, kind, web port name and docs. Its tests check it against the schema, check that ids and codes are unique, that every launcher exists inside its folder, that every tool launcher on disk is listed, and that web tools name a configured port.
- **`launch_tool.cmd`**: one launcher for all tools. It finds Python 3.12, rebuilds a `.venv` copied from another PC, installs `requirements.lock` with `--require-hashes` when the lock is newer than `.venv\.installed`, installs `rootline_common` editable in a separate call, runs the import check, then starts the tool. A setup failure prints the step that failed, pauses and exits 2. A tool error pauses unless `ROOTLINE_NO_PAUSE=1`. The tool's own exit code is returned.
- **Tool-specific launcher parts stayed in each tool's `.bat`**: RMS's MQTTX warning, the closing pause of OCPP Demo and Thermal Logger, and Load_Sim's restart loop. Load_Sim does not restart on exit code 2 (setup failed). Phase 6 caps its restarts.
- **`src/config.ts`**: `APP_VERSION`, `DEPLOY_MODE`, `AGENT_URL`, `MIN_AGENT_API`, `MIN_AGENT_VERSION` and every localStorage key. The existing modules take their keys from it. Key values did not change, so saved data still loads. Every read has a fallback, because `npm run check:data` runs `db.ts` under tsx, outside Vite.

## Decisions taken in this phase

| Decision | Why |
|---|---|
| Console close / logoff / shutdown handled with `ctypes` `SetConsoleCtrlHandler`, not pywin32 | Same effect with no extra dependency in 12 venvs. |
| Locks compiled with `--constraints` = each venv's `pip freeze` | Every package keeps the version that runs today: no behaviour change under a working tool. The `# via` comments say this, not a local path. |
| RMS `reportlab>=4.0,<6` | RMS runs reportlab 5.1.3 today; `<5` would have downgraded it. |
| OCPP lock compiled from `requirements-dev.txt` | The OCPP launchers' import check includes `pytest`, as the old launchers' did. |
| DLB `PyQt5-Qt5==5.15.2` | Newer `PyQt5-Qt5` releases ship no Windows wheel, so the first lock made a fresh DLB setup fail. Found by the dry-run check below. |
| `engines.node` = `>=22.12 <23`, as the guide says (D7) | This PC runs Node 24.16.0: npm prints an `EBADENGINE` **warning** and continues. The build, lint and data check pass on 24. CI (Phase 7) uses 22. |
| `writeCritical` exists but nothing calls it yet | Phase 4 moves records to the agent (D3) and switches record saves to it. Preferences keep `writeStored`. |

## Verify results

| Check | Result |
|---|---|
| `_common`: `.venv\Scripts\python -m pytest -q` | pass: **44 passed** (39 `rootline_common`, 5 `tools.json`) |
| Every `requirements.lock` (12 tools + `_common`): `pip install --dry-run --ignore-installed --require-hashes --no-deps -r requirements.lock` in an **empty** Python 3.12 venv | pass: all 13. The first DLB lock failed (`pyqt5-qt5==5.15.19` has no Windows wheel). Fixed as above. |
| Launcher, run from `C:\`, on a copy at `...\Test Tools & Rigs é\Test_Automation\` with a test tool (folder name with a space) | pass: fresh setup (venv, lock, editable `rootline_common`); fast path; arguments passed through; exit code 7 passed back; venv whose `pyvenv.cfg` points at another PC's Python rebuilt; changed lock reinstalled; failing import check → "setting up Fake Tool failed at this step: import check: ...", pause, exit 2 |
| `OCPP\OCPP_Demo.bat` run from `C:\` on its existing venv | pass: lock reported "already satisfied", `rootline_common` installed, demo finished ("all three exchanges worked") |
| All 13 launchers and `launch_tool.cmd` have CRLF line endings (`*.bat`/`*.cmd -text`) | pass |
| `npx tsc -b`, `npx eslint .`, `npm run check:data`, `npx vite build` | pass |
| No local paths or user names in committed files (`git log -p main..HEAD`) | pass |

## Needs bench check

The GUI and web tools open windows or wait for hardware, so they were not started to the end here. On a PC with the tools, start each from Explorer and from the portal, and check that it opens as before:

- Bluetooth, Serial, Calibration, Oscilloscope, EV_Simulator (Qt windows)
- Energy Meter, Load_Sim (pywebview windows)
- DLB, OCPP CSMS, RMS, EVAC (web UIs on their ports)
- Thermal Logger (needs the MW100)

DLB and Thermal Logger have no `.venv` on this PC, so their first start also tests a fresh setup from the lock.

## Known gaps, left for later phases

- `Load_Sim/ble_policy_check.bat` has LF line endings in git (it was like that before). It has no labels, so it runs, but Phase 6 should normalise it.
- The editable install of `rootline_common` fetches the build backend (setuptools) from the package index. It is the only setup download not covered by a hash. A fully offline setup needs a wheelhouse; Phase 7 packages one.
- `engines` warns on Node 24 (see the decisions table).

## Done when

- [x] All `rootline_common` tests pass
- [ ] All 12 tools start through `launch_tool.cmd` with no change in behaviour: done for the launcher logic and OCPP Demo; the rest **need bench check**
- [x] Every tool has `requirements.lock`; `engines`, `.nvmrc` and `.python-version` exist
- [x] `tools.json` is valid and its consistency test passes
- [x] `config.schema.json`, `.env.example` and `src/config.ts` are committed
