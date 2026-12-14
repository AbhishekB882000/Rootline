# Phase 1: Shared foundation

**Findings:** A1-003, B10-001, B1-001, B1-004; groundwork for A3, A4, A5, B4 and B6
**Goal:** build the shared pieces that every later phase uses. In this phase no tool changes how it behaves, apart from its launcher.
**Branch:** `fix/phase-1-foundation`

---

## Task 1.1: The config file and its schema (D4)

Create `shared/config.schema.json` (JSON Schema draft 2020-12). It describes `%APPDATA%\Rootline\config.json`:

```jsonc
{
  "schemaVersion": 1,                       // required, integer
  "dataRoot": "E:\\RootlineData",           // string or null; null = not set yet
  "ports": {                                // all optional; the defaults are below
    "agent": 47800, "portal": 5173,
    "dlb": 5000, "ocpp": 5100, "ocppWs": 9000, "rms": 5200, "evac": 5300, "evacCsmsHttp": 9080
  },
  "certsDir": null,                         // default: %APPDATA%\Rootline\certs
  "minFreeSpaceMB": 1024,
  "tools": { "<toolCode>": { } },           // free-form per-tool settings (Phase 2 moves *_settings.json here)
  "network": { "csmsBind": "adapter", "csmsAdapterIp": null, "allowAllInterfaces": false }
}
```

Rules:
- Unknown top-level keys produce a **warning**, not an error, so an older tool can read a newer file.
- Writes are atomic: write `config.json.tmp`, then `os.replace` / `fs.rename`, keeping one `config.json.bak`.
- If the file is missing, that is a valid state meaning "not configured". It is not an error until a session starts.
- Add `shared/config.example.json`, and `.env.example` (B6-001) documenting `ROOTLINE_CONFIG_DIR` (tests only: overrides `%APPDATA%\Rootline`), `VITE_LOCAL_AGENT_URL`, `VITE_DEPLOY_MODE` (`local` or `hosted`) and `VITE_MIN_AGENT_VERSION`.

## Task 1.2: The Python package `rootline_common`

Location: `Test_Automation/_common/` containing `pyproject.toml` (name `rootline-common`, `requires-python = ">=3.12,<3.13"`, dependencies `platformdirs`, `jsonschema`, and `pywin32` only on Windows) and `rootline_common/`.

Implement these modules with **exactly** these public functions (later phases depend on the names):

| Module | Public API | Notes |
|---|---|---|
| `timeutil.py` | `now() -> datetime` (aware, local: `datetime.now().astimezone()`), `iso(dt) -> str`, `utc_offset_tag(dt) -> "UTC+0530"` | The **only** place allowed to read the clock for stored data. |
| `paths.py` | `install_dir()`, `user_config_dir()`, `user_log_dir()`, `certs_dir()`, `data_root() -> Path` (raises `DataRootNotSet`), `ensure_data_root() -> Path` (raises `DataRootUnavailable(path, reason)`), `session_dir(tool_code, stem, start) -> Path`, `run_dir()` | `ensure_data_root`: mkdir(parents, exist_ok); a write probe (create and delete `.rootline_probe`); free space ≥ `minFreeSpaceMB`; must not be inside `install_dir()`; if the folder had to be created, log `data root recreated: <path>` and append to `audit.log`. A drive letter that doesn't exist gives the reason `"drive <X:> not available"`. **Never** fall back to another folder. A UNC path is allowed, with a warning in the app log. |
| `config.py` | `load() -> Config`, `save(cfg)`, `set_data_root(path, actor)` (validates with `ensure_data_root` logic before saving and writes an audit entry), `port(name) -> int`, `tool_settings(code) -> dict`, `save_tool_settings(code, d)` | Validates against `shared/config.schema.json` (bundled into the package as package data). Raises `ConfigError(field, reason, fix)`. |
| `naming.py` | `session_stem(tool_code, device, start) -> str`, `safe_part(s, maxlen=40) -> str`, `unique(path) -> Path` | Format `TOOL_DEVICE_YYYY-MM-DD_HH-MM-SS_UTC+HHMM`. Allowed characters `[A-Za-z0-9-]`; an empty device becomes `NA`. `unique` tries `p`, `p_2`, `p_3`… and reserves the name by creating it with mode `"x"` (for a directory, `mkdir(exist_ok=False)`). |
| `session.py` | `class Session` with `Session.start(tool_code, device, *, operator=None, meta=None) -> Session`; `.dir`, `.stem`, `.start_time`, `.path(name) -> Path`, `.finish(status="completed", summary=None)`, `.mark_failed(reason)`, `.abort(reason)`, `.add_note(key, value)`; usable as a context manager (an exception in the block → `aborted`) | `start()` calls `timeutil.now()` **once**, then `ensure_data_root()`, `session_dir`, and writes `session.json` `{schema:1, id, tool, device, stem, start, status:"running", operator, host, windowsUser, appVersion, gitDescribe, pid}`. It appends `{id, tool, device, start, status, dir}` to `{root}\sessions_index.json` under a file lock (`msvcrt.locking` on a `.lock` file, retry for up to 5 s) with an atomic replace. `finish/abort` update both files with `end`, `durationS`, `status` and `summary`. |
| `lifecycle.py` | `install_shutdown(cb)` | Handles SIGINT, SIGBREAK and `win32api.SetConsoleCtrlHandler` (CTRL_CLOSE, LOGOFF, SHUTDOWN). Calls `cb` at most once; must return within 5 s. |
| `applog.py` | `setup(tool_code) -> logging.Logger` | A `RotatingFileHandler` at `user_log_dir()\<tool>.log` (5 MB × 5) plus a console handler. Format: ISO time with offset, level, module, message. |
| `web.py` | `local_only(app)`, `error_response(exc, log) -> (json, 500)` | Moves the guard from Phase 0 here. |
| `runinfo.py` | `register(tool_code, *, url=None, shutdown_url=None) -> None`, `unregister(tool_code)` | Writes `{root}\run\<tool>.json` `{pid, url, shutdownUrl, started}` (D5). If the data root isn't set, writes to `user_config_dir()\run\` instead. The agent reads both locations. |
| `ui.py` | `require_data_root(parent=None) -> Path` | If the root isn't set: a tkinter folder dialog (or `QFileDialog` if a `QApplication` is running) with the title "Choose the Rootline data folder". Validate, save, and return the path. Cancel raises `DataRootNotSet`. If the folder is unavailable: show the path and reason, with Retry and Cancel. |
| `platform.py` | `open_folder(path)`, `is_windows()` | B1-002 |
| `version.py` | `APP_VERSION` (read from the repo's root `VERSION` file), `git_describe()` | |

Exceptions live in `errors.py`: `RootlineError(message, fix)`, with `DataRootNotSet`, `DataRootUnavailable` and `ConfigError` as subclasses. `str()` gives "<what happened>. <fix>".

**Tests** (`Test_Automation/_common/tests/`; use `ROOTLINE_CONFIG_DIR` pointed at `tmp_path`): every row in the "Tests" column of the 02 module table, plus:
- path with spaces, `&` and `é` as the data root
- `session_stem` never contains `:` and sorts chronologically
- two `Session.start` calls in the same second → `_2`
- 20 threads appending to `sessions_index.json` → 20 valid entries, and the JSON parses
- a context manager with a raised exception → `status == "aborted"`
- a missing drive letter (use one that doesn't exist, e.g. `Q:\` after checking it's absent) → `DataRootUnavailable` and no file written anywhere else.

## Task 1.3: The tool manifest `Test_Automation/tools.json`

This is the single list of tools, used by the agent (Phase 3) and the portal (Phase 4). Schema in `shared/tools.schema.json`:

```jsonc
{ "schemaVersion": 1, "tools": [
  { "id": "bluetooth", "code": "BLE-ATE", "name": "Bluetooth ATE Dashboard",
    "folder": "Bluetooth", "launcher": "Bluetooth.bat",
    "kind": "gui" /* gui | web | console */, "webPort": null,
    "needsDataRootToStartSession": true, "platforms": ["windows"],
    "docs": "Bluetooth/README.md" }
  /* … one entry per tool, 12 in total … */ ] }
```

Fill it from the existing `src/data/seed.ts` tool entries and the folders. The paths are relative to `Test_Automation`, with no `..`. Add a test that every launcher in the manifest exists and every `Test_Automation/*/*.bat` that is a tool launcher appears in the manifest.

## Task 1.4: One launcher template (B10-001, B1-001, B1-004)

Create `Test_Automation/_common/launch_tool.cmd <ToolFolder> <entry-module-or-script> [import-check]`. It must:

1. `@echo off`, `setlocal EnableExtensions`, `cd /d "%~dp0..\%~1"`
2. find Python 3.12: `py -3.12` first, then a `python` on PATH that reports 3.12. If neither exists: print "Rootline needs Python 3.12. Install it from python.org (tick 'Add to PATH'), then run this again.", `pause`, `exit /b 2`
3. create `.venv` if it's missing, or rebuild it if `.venv\pyvenv.cfg` points to another PC's Python (keep the existing logic from the current launchers)
4. install dependencies when `requirements.lock` is newer than `.venv\.installed`:
   `python -m pip install --require-hashes --no-deps -r requirements.lock`, then **separately** `python -m pip install --no-deps -e ..\_common` (an editable install can't be hashed, so it must be a separate call), then write `.venv\.installed`
5. run the optional import check, then start the entry: `python -m <entry> %*` (or a script path)
6. on any failure: a readable message with the step name, `pause`, a non-zero exit.

Each tool's `.bat` then becomes 3 lines:

```bat
@echo off
call "%~dp0..\_common\launch_tool.cmd" "Bluetooth" "ble_ate" "PySide6"
exit /b %errorlevel%
```

Keep any tool-specific behaviour (for example Load_Sim's restart loop) in that tool's `.bat`, around the call. Phase 6 caps the restarts.

## Task 1.5: Pin versions (B1-001)

- `package.json`: `"engines": {"node": ">=22.12 <23"}`; add `.nvmrc` containing `22`.
- `.python-version`: `3.12`.
- For each tool: add `platformdirs` to `requirements.txt` (it's also a dependency of `rootline_common`), give every open range an upper bound (`flask>=3.0,<4`), then generate the lock:
  `uv pip compile requirements.txt --python-version 3.12 --generate-hashes -o requirements.lock`
  Commit both files.
- `rootline_common`'s own dependencies go in `_common/requirements.lock` too, and every tool's lock must include them (compile with `-r ..\_common\requirements.in`).

## Task 1.6: Shared Node pieces (used in Phases 3–4)

- `src/config.ts`: `APP_VERSION` (from Vite `define`), `DEPLOY_MODE`, `AGENT_URL = import.meta.env.VITE_LOCAL_AGENT_URL ?? 'http://127.0.0.1:47800'`, `MIN_AGENT_API = 1`, `MIN_AGENT_VERSION`, and the storage key names. These are the only constants services may use.
- `src/lib/storage.ts`: `writeStored()` returns `boolean`; a new `writeCritical()` throws `StorageWriteError`. Keep the existing preference functions.
- Root `VERSION` file containing `1.0.0-rc.1`. `vite.config.ts` reads it into `__APP_VERSION__`.

---

## Verify

```bat
cd Test_Automation\_common && py -3.12 -m venv .venv && .venv\Scripts\pip install -e .[test] && .venv\Scripts\python -m pytest -q
for each tool: run its .bat from a DIFFERENT folder (e.g. from C:\) → the tool starts as before
npm ci && npx tsc -b && npx eslint .
```

Also run one tool's launcher from a copy of the repo at `C:\Temp\Test Tools & Rigs\Rootline-é\` to prove that quoting and encoding work.

## Done when

- [ ] All `rootline_common` tests pass
- [ ] All 12 tools start through `launch_tool.cmd` with no change in behaviour
- [ ] Every tool has `requirements.lock`; `engines`, `.nvmrc` and `.python-version` exist
- [ ] `tools.json` is valid and its consistency test passes
- [ ] `config.schema.json`, `.env.example` and `src/config.ts` are committed
