# Rootline — Pre-Deployment Code Review Report

| | |
|---|---|
| Review date | 2026-12-14 |
| Commit reviewed | `f797d84` (`main`) plus the uncommitted working tree (≈40 modified files, several untracked) |
| Prompt | [Rootline_Code_Review_Prompt.md](Rootline_Code_Review_Prompt.md) |
| Companion files | [02_Correction_Plan.md](02_Correction_Plan.md) (section 5) · [03_Fresh_Machine_Acceptance_Test.md](03_Fresh_Machine_Acceptance_Test.md) (section 6) |
| Code changed in this pass | None. Review only. |

## 0. Scope, assumptions and coverage

### What Rootline actually is (verified from the code, not from the prompt)

The prompt describes a Cloudflare-hosted website talking to a local Python server. **That is not this repo.** What exists today:

```
Browser (http://localhost:5173, Vite DEV server started by Rootline.bat)
  │  React portal. ALL records (tasks, issues, test plans, executions…) live in
  │  ONE localStorage key "rootline.db.v1" in that browser profile.
  │
  └─ POST /api/tools/launch  ──►  server/toolLauncher.ts (Vite plugin, Node)
                                    └─ spawns  Test_Automation\<Tool>\<Tool>.bat  (detached console)
                                         └─ creates/reuses .venv, runs one of 12 independent Python tools:
     Bluetooth ATE (Qt) · Serial Debug (Qt) · DLB Monitor (Flask :5000) · OCPP CSMS (Flask :5100 + WS :9000 on 0.0.0.0)
     RMS Logger (Flask :5200 + MQTTX CLI) · Load_Sim (pywebview) · Energy Meter (pywebview) · Calibration (Qt)
     Oscilloscope (Qt) · EV Simulator (Qt) · EVAC Testing (Flask :5300 + mock CSMS on 0.0.0.0 + optional Cloudflare tunnel)
     MW100 Thermal Logger (console)
```

- The repo has **no** `wrangler.*` or other hosting config, no CI, no git tag and no CHANGELOG. **Update 2026-12-14:** the user has since deployed the built portal to a hosted URL. That deployment is outside the repo (so it is not reviewed here), and it produced finding B2-004.
- The portal does **not** start "sessions"; it only opens a tool's launcher. Each tool writes its own files into **its own install folder** (`Test_Automation\<Tool>\logs`, `Results`, `sessions`, `reports`…).
- "Deployment" today means: zip via `Package.bat`, or `git clone`, onto another engineer's Windows PC.

**Assumption used for grading:** Part A requirements apply to this real architecture. A2 (auth) is graded against "what must exist before more than one engineer uses it", and the findings say where a proportional fix (localhost-only + token) is enough versus where real login is needed (any hosted deployment).

### Coverage

| Area | How it was reviewed |
|---|---|
| Portal (`src/`, `server/`, `vite.config.ts`, `index.html`, `package.json`, tsconfig, eslint) | Key modules read in full (`db.ts`, `storage.ts`, `toolsService.ts`, `toolLauncher.ts`, `seed.ts` tools). Repo-wide greps for fetch, storage, console, `dangerouslySetInnerHTML`, `eval`. `tsc -b` and `eslint .` were run, and both passed with 0 errors. |
| Launchers (`Rootline.bat`, `Package.bat`, all 15 tool `.bat`) | Each one read or checked for `%~dp0`, `setlocal`, `pause`, errorlevel and how Python is found. |
| Python (474 files, excluding `.venv`) | Repo-wide sweeps for paths, file naming, timestamps, `open()` encoding, swallowed exceptions, `print`, `subprocess`, sockets and bind addresses, Flask guards and file-serving routes. The file-writing and server modules of every tool were read in full. |
| Secrets / git hygiene | `git ls-files`, `git status --ignored`, `git check-ignore` on every key/cert found. |

**Not reached line-by-line** (sweeps only): `Test_Automation/OCPP/ocpp/**` (vendored protocol library), `Test_Automation/OCPP/Test_Ref/**` (legacy reference code, see F-B10-002), `EVAC Testing/evac/steps/**`, most Qt UI modules, `src/features/**` components beyond grep hits.

**Not run:** `vite build` (only `tsc -b`), Python test suites, `npm audit`, `pip-audit`. Their results are unknown, so they are graded as "not evidenced".

---

## 1. Executive verdict

**Release gate: `FAIL`**

The five most dangerous problems, in plain language:

1. **A production RMS private key is one `git add .` away from being committed, and `Package.bat` already puts it in every zip you hand out.** `Test_Automation/EVAC Testing/Prod_RMS_Certs/mqtts_client_key.txt` (`-----BEGIN PRIVATE KEY-----`) is untracked and **not git-ignored**, and `Package.bat` has no exclusion for it.
2. **Any device on the same network can write any file on the test PC while an EVAC run is active.** The EVAC mock CSMS HTTP upload handler listens on `0.0.0.0` and writes the request path straight to disk. `PUT /C:\Users\x\AppData\...\Startup\a.bat` becomes remote code execution. With `net_mode=sim` the CSMS is also published to the internet through a Cloudflare quick tunnel.
3. **All portal records can silently vanish.** Everything lives in one `localStorage` key that is bound to the exact origin (`localhost:5173`). If Vite picks another port (5173 busy → 5174), or someone opens `127.0.0.1` instead of `localhost`, the portal comes up empty. If storage is full, the save error is swallowed, so nothing is saved and nobody is told. If the stored JSON is corrupt, the app loads seed data and the next edit overwrites the user's data.
4. **Log files are not named by session start time and are not kept separate per session.** The Thermal Logger, Load_Sim, OCPP CSMS and RMS append to **per-day or user-fixed files**. The Energy Meter names files at **export** time. No filename anywhere carries a timezone. The Thermal Logger rewrites the whole `.xlsx` every save, so closing the console window mid-save can corrupt the entire day's workbook, including earlier sessions.
5. **Launch does not work on the deployed portal, and the error tells the user the wrong fix** (B2-004, reported from the deployed site). The launcher exists only inside the local Vite server. On the hosted copy every Launch button fails with "Launching needs the portal running on this PC (Rootline.bat)", and running Rootline.bat does not fix a page loaded from the hosted URL.
6. **There is no data-folder concept and no access control.** Every tool writes into its own install folder (inside the git repo), several fall back silently to a default folder when the chosen one is missing, and the portal has no login or roles. The "actor" on every audit event is a free-text name anyone can change in the user menu.

What is done well and must be kept: all Python paths are built from `Path(__file__).resolve()`, with no absolute paths in code. Every `.bat` uses `cd /d "%~dp0"`, rebuilds a foreign `.venv`, and pauses on failure. `open()` always passes `encoding="utf-8"`. There are no bare `except:`. TypeScript `strict` is on, and `tsc` and ESLint are clean. The DLB, RMS and OCPP Flask apps bind to `127.0.0.1` and check Host and Origin. The launcher endpoint is same-origin, JSON-only, extension- and root-restricted, and avoids the CVE-2024-27980 `.bat` spawn issue. EVAC `new_run_dir` names the folder at start and suffixes it on collision. Load_Sim `set_folder` validates writability before switching.

---

## 2. Scorecard

10 = production-grade, 5 = "works on my machine".

| Area | Score /10 | Blockers | Majors | One-line reason |
|---|---|---|---|---|
| A1 Paths | 6 | 0 | 3 | No absolute paths in code, but all data and per-user settings live inside the install folder, there is no central config, and fallbacks are silent. |
| A2 Auth | 2 | 2 | 2 | No login, no roles, a spoofable actor, two unauthenticated network listeners, and one Flask app with no Host/Origin guard. |
| A3 Log naming | 3 | 2 | 3 | Per-day or fixed files that mix sessions, export-time names, two clocks per session, no timezone. |
| A4 Data folder | 1 | 1 | 1 | Not implemented: 12 tools, 12 different "logs" folders inside the repo, no blocking first-run setup. |
| A5 Session history | 1 | 2 | 1 | No session concept in the portal, the browser is the only source of truth, and storage is fragile across origin and quota. |
| B1 Portability | 6 | 0 | 2 | Launchers are robust; no Node engine pin, no Python version pin, open-ended dependency ranges, no lockfiles for Python. |
| B2 Portal ↔ local server | 3 | 2 | 2 | Launch fails on the deployed portal with a misleading message; dev server used in production; origin tied to an unpinned port; no fetch timeout, no tool status or stop. |
| B3 Data integrity | 4 | 1 | 2 | Whole-file xlsx rewrites, silent `except OSError: pass` on log writes, a 3 GB cap that deletes data. |
| B4 Process lifecycle | 5 | 0 | 3 | The portal cannot see or stop tools, a console-window close skips cleanup, and Load_Sim auto-restart has no cap. |
| B5 Security | 2 | 3 | 3 | Prod key exposure, an arbitrary file write, CSRF on EVAC, stack traces returned to the UI. |
| B6 Config & environments | 4 | 0 | 2 | No `.env.example`, no config schema, a per-PC settings file tracked in git. |
| B7 Build & release | 3 | 0 | 4 | No CI, no version shown or tagged, no CHANGELOG, `Package.bat` ships secrets. |
| B8 Testing | 6 | 0 | 2 | 10 of 12 tools have test folders and simulators exist; none of the Part A rules are tested, and the tests never run on any machine except the author's. |
| B9 UX & errors | 6 | 0 | 1 | Error messages are mostly excellent (what, why, fix); EVAC returns raw tracebacks. |
| B10 Maintainability | 5 | 0 | 2 | 12 copy-pasted `paths.py`/launcher/settings patterns, 140 KB of legacy `Test_Ref`, an 8.3k-line data module. |
| **Overall** | **3.8** | **12** | **31** | **FAIL: fix all blockers (correction plan groups 1–3) before anyone else installs it.** |

Unique findings are counted once in the Overall row. B5-003/A2-001, A2-003/B5-004 and A1-002 (A1 and A4) each appear in two rows.

---

## 3. Findings (sorted by severity)

### BLOCKERS

```
[ID]        B5-001
Severity    BLOCKER
Area        B5 Security / A2 secrets in repo
Location    Test_Automation/EVAC Testing/Prod_RMS_Certs/{mqtts_client_key.txt, mqtts_client_cert.txt, mqtts_rootca_cert.txt}
            .gitignore:46-50 ; Package.bat:16-30
Evidence    git status → ?? "Test_Automation/EVAC Testing/Prod_RMS_Certs/"
            git check-ignore → (no match, exit 1)
            mqtts_client_key.txt → "-----BEGIN PRIVATE KEY-----"
            .gitignore only lists: Test_Automation/RMS/example_certs/RMS_Certs/  and  Test_Automation/EVAC Testing/certs/
            Package.bat /XD list has "...\EVAC Testing\certs" but no Prod_RMS_Certs, no RMS\example_certs
Problem     A PRODUCTION MQTT client private key sits in the working tree, unignored. Package.bat copies the
            whole tree except listed folders, so every Rootline_<date>.zip already contains this key and the
            RMS Dev key (RMS/example_certs/RMS_Certs/Dev/rms_client.key).
Impact      The next "git add -A" publishes a production credential to every clone, forever (git history).
            Every zip handed to an engineer, vendor or contractor already carries it: anyone holding it can
            connect to charger-iot.spinrms.com:8883 as that charger and publish or subscribe to its topics.
Fix         1. Today: add to .gitignore
                 **/*_Certs/
                 **/*.key
                 **/*key*.txt
                 *.pem
                 !**/tests/fixtures/**
            2. Move certs OUT of the install tree, into the per-user config folder:
               %APPDATA%\Rootline\certs\<env>\  (see A1-001), and have EVAC/RMS read them from there.
            3. Package.bat: switch from an exclude list to an INCLUDE list (git ls-files is the source):
                 git -C "%ROOT%" archive --format=zip -o "%ZIP%" HEAD
               (fallback for a non-git copy: robocopy plus /XD *Certs* certs /XF *.key *.pem *key*.txt).
            4. Treat every zip made so far as leaked: ask the RMS owner to revoke and re-issue this charger's
               client certificate.
Prevention  Pre-commit hook: gitleaks or detect-secrets. CI step "gitleaks detect". Package.bat must
            never be able to include a file git would not track.
Effort      S (ignore and package) + M (move cert loading) + external (re-issue)
```

```
[ID]        B5-002
Severity    BLOCKER
Area        B5 Security (path traversal → remote code execution)
Location    Test_Automation/EVAC Testing/evac/ocpp/csms.py:510-521 (Handler._upload), :55 (host="0.0.0.0"), :528
            Test_Automation/EVAC Testing/evac/profile.py:31 ("csms": {"host": "0.0.0.0", "http_port": 9080})
Evidence    length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            name = self.path.rsplit("/", 1)[-1] or "diagnostics.bin"
            target = upload_dir / name
            target.write_bytes(body)
            do_PUT = _upload ; do_POST = _upload
Problem     The file name is the raw request path after the last "/". On Windows, "\" is a separator and
            "C:\..." is absolute, so  PUT /C:\Users\<u>\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\x.bat
            makes upload_dir / name == that absolute path. "..\..\x" also escapes. There is no auth, the server
            binds all interfaces, Content-Length is unbounded (it reads N bytes into RAM), and existing files are
            overwritten.
Impact      Any host on the bench LAN or hotspot (192.168.137.x), or the internet when net_mode=sim publishes
            the CSMS through trycloudflare (csms_driver.py:70-84), can drop an executable into Startup or
            overwrite a tool's .py and get code execution as the engineer, and can exhaust RAM with one request.
Fix         def _upload(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > MAX_UPLOAD_BYTES:            # e.g. 64 MiB
                    self.send_error(413); return
                raw = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path).rsplit("/", 1)[-1]
                name = safe_name(Path(raw.replace("\\", "/")).name) or "diagnostics.bin"   # evac.util.safe_name
                target = (upload_dir / name).resolve()
                if target.parent != upload_dir.resolve():
                    self.send_error(400); return
                target = unique_path(target)                             # never overwrite
                with open(target, "xb") as f:
                    shutil.copyfileobj(LimitedReader(self.rfile, length), f)
            Also give the HTTP side a per-run random path token (/u/<token>/name) that only the charger
            receives in the GetDiagnostics/UpdateFirmware URL.
Prevention  Unit test: PUT /..%5C..%5Cx, PUT /C:\x, and a 1 GB Content-Length must each be refused and write
            nothing outside uploads/. Add bandit (rule B108/B310) and a custom check that bans "/ name" with an
            unsanitised request value.
Effort      S
```

```
[ID]        B5-003 / A2-001
Severity    BLOCKER
Area        A2 Access control (network listeners)
Location    Test_Automation/OCPP/csms/server.py:230 (host="0.0.0.0"), :290 websockets.serve
            Test_Automation/EVAC Testing/evac/ocpp/csms.py:55,170 (WS on 0.0.0.0, plus HTTP :528)
            Test_Automation/EVAC Testing/evac/drivers/csms_driver.py:70-84 (cloudflared quick tunnel)
Evidence    def __init__(self, store, host="0.0.0.0", port=DEFAULT_PORT, tunnel=None)
            subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"] ...)
Problem     Both CSMS implementations accept any OCPP client on every interface with no Basic-Auth (OCPP
            security profile 1), no charger-ID allow-list, and on EVAC an optional public internet URL.
            Listening on the LAN is required (chargers must connect), but it is not opt-in, not limited, and
            not visible to the user as a risk.
Impact      Anyone on the office or bench network, or anyone who learns the trycloudflare URL, can connect as
            any charge-point ID, inject BootNotification/MeterValues into a test, and corrupt verdicts and
            reports. With B5-002 they get file write on the PC.
Fix         - Default bind = the IP of the selected bench adapter (or 127.0.0.1 when net_mode=sim, because the
              tunnel connects locally); 0.0.0.0 only when "Listen on all networks" is ticked.
            - Charger-ID allow-list (the ID under test), reject others at the WebSocket handshake.
            - Optional OCPP security profile 1 (HTTP Basic, password from per-user config, never in git).
            - Tunnel: random path segment in the URL, killed when the run ends (already done), logged in the
              run manifest.
Prevention  Startup log line "CSMS listening on <addr>; allow-list=<ids>". Test: a connect with an unknown
            ID must be refused.
Effort      M
```

```
[ID]        A2-002
Severity    BLOCKER
Area        A2 No login / roles / trustworthy audit
Location    src/services/db.ts:175-187 (loadUser, saveUser), :233-240 (recordActivity)
            src/components/layout/UserMenu.tsx ("Change your name…")
Evidence    const name = readStoredText(USER_KEY) || db.activity.at(-1)?.actor || __OS_USER__ || 'Engineer'
            const entry: ActivityEvent = { id: nextId('act'), at: nowIso(), actor: CURRENT_USER, entity, ...event }
Problem     The portal has no authentication or roles. The audit "actor" is free text from localStorage that
            any user can change, and it defaults to whoever made the LAST record (db.activity.at(-1)), so on a
            shared PC or an imported backup a new engineer silently signs records as someone else.
            Launch, delete, erase-all and import are open to anyone who can reach the page.
Impact      Traceability, which is the main purpose of the portal (CLAUDE.md "ActivityEvent… what makes
            traceability possible"), cannot be trusted: closure, RCA and verification records can carry the
            wrong engineer's name. Anyone can "Erase all data" with no role check.
Fix         Proportional to today's single-PC architecture:
            1. Identity = the Windows account. toolLauncher (or a /api/whoami endpoint in the same plugin)
               returns os.userInfo().username; the UI uses it as actor and does not allow editing it (a display
               name may be edited, but it is stored next to the account, not instead of it).
            2. Never default to db.activity.at(-1)?.actor.
            3. Roles: a local roles.json in %APPDATA%\Rootline (admin/tester/viewer). Erase, import,
               tool-launcher edits and data-folder changes require admin.
            Before ANY hosted or shared deployment: put Cloudflare Access (or an OIDC login) in front, and move
            records to a server-side store; actor = the authenticated subject.
Prevention  Test: actor on a new record equals the OS account, never the previous record's actor.
            ESLint rule or code review: recordActivity must not accept an actor parameter from UI code.
Effort      M (local identity and roles) / L (hosted auth)
```

```
[ID]        A5-001
Severity    BLOCKER
Area        A5 Session/record storage (source of truth in the browser)
Location    src/services/db.ts:47 (STORAGE_KEY), :62-73 (loadStore), :147-152 (persist); src/lib/storage.ts:30-36
            vite.config.ts (no server.port / strictPort); Rootline.bat:34
Evidence    const STORAGE_KEY = 'rootline.db.v1'
            saveTimer = setTimeout(() => writeStored(STORAGE_KEY, JSON.stringify(db)), 0)
            } catch { // Ignore: preference simply won't persist.
            return isStore(parsed) ? { ...seed, ...parsed } : seed       // corrupt → seed
Problem     Every record the engineer owns is one JSON blob in localStorage:
            (a) localStorage is per ORIGIN. Vite moves to 5174 when 5173 is busy (no strictPort), and
                localhost vs 127.0.0.1 are different origins, so the portal opens EMPTY with seed data.
            (b) A quota error (≈5 MB; the bundled workbook alone is 252 KB of source) is swallowed by a
                catch written for "preferences". Every later change is lost with no message.
            (c) Corrupt or invalid JSON → seed is loaded, and the next edit persists seed OVER the user's
                (recoverable) data.
            (d) Two tabs each keep a full in-memory copy and the last writer wins; there is no 'storage' listener.
            (e) Clearing browser data, a new Windows profile, or another browser loses everything; "Export
                backup" is manual.
Impact      Silent, total loss of tasks, issues, executions and RCA history. This happens on day one for an
            engineer who runs a second Vite app or opens a bookmark with 127.0.0.1.
Fix         Short term (this release):
            - vite.config.ts: server: { port: 5173, strictPort: true, host: 'localhost' },
              preview: { port: 5173, strictPort: true }; Rootline.bat prints a clear "port 5173 in use by <pid>".
            - persist(): on catch, set a global "NOT SAVED" banner and stop further writes.
              writeStored must return boolean; db.ts must not reuse the preference wrapper.
            - loadStore(): if raw exists but fails to parse or validate, copy it to
              'rootline.db.v1.corrupt-<ts>', show a recovery dialog, and DO NOT auto-persist seed.
            - window.addEventListener('storage', e => e.key === STORAGE_KEY && reloadPromptOrMerge()).
            Release after: make the disk the source of truth. The toolLauncher plugin (already Node on the
            same PC) gets GET/PUT /api/db that reads and writes <dataRoot>/portal/db.json with an atomic
            write (tmp + rename) and a .bak rotation. localStorage becomes a cache only.
Prevention  Unit tests: quota-exceeded → banner and no further writes; corrupt JSON → backup key created and
            seed not persisted. Acceptance test step 9 (see 03_…).
Effort      S (port, banner, corrupt-guard) / M (disk store)
```

```
[ID]        A5-002
Severity    BLOCKER
Area        A5 "Website keeps only the last TWO sessions" — not implemented
Location    src/services/toolsService.ts:133-151 (launch); no session model anywhere in src/
Evidence    recordActivity({ type: 'tool', id }, { action: 'executed', summary: `Launched ${body.path}` })
Problem     The portal has no concept of a tool session: it records "Launched X" and never learns when the
            tool started logging, what file it wrote, or its result. There is no ring buffer, no
            sessions_index.json and no link from a launch to its files.
Impact      The requirement cannot be met. Engineers have to go and find logs in 12 different folders by hand.
Fix         1. Shared Python module rootline_common/session.py (see 02_Correction_Plan): every tool calls
               Session.start(tool, device_id) → creates the folder, writes session.json {status:"running"},
               and appends to <dataRoot>/sessions_index.json (atomic, file-locked).
            2. Node plugin: GET /api/sessions?limit=2 reads sessions_index.json.
            3. src/lib/sessionHistory.ts: a ring buffer of 2 metadata entries under 'rootline.sessions.v1',
               try/catch, schema version, 'storage' event sync; it is a cache of /api/sessions and never
               deletes files.
Prevention  Unit test: push 3 → length 2, oldest dropped, no fs call. Acceptance test step 10.
Effort      L
```

```
[ID]        A3-001
Severity    BLOCKER
Area        A3 Log naming + B3 data integrity
Location    Test_Automation/Thermal_Logger/thermal_logger.py:188-206 (_open_for), :228-247 (flush), :341 (except KeyboardInterrupt)
Evidence    self.path = os.path.join(self.outdir, f"thermal_log_{self.day:%Y-%m-%d}.xlsx")
            if os.path.exists(self.path): self.wb = load_workbook(self.path)    # append to today's file
            self.wb.save(self.path)                                              # full rewrite every save
Problem     - Date-only name; every session that day goes into ONE workbook (or a new sheet when channels
              change), so sessions cannot be told apart by file.
            - openpyxl rewrites the whole file each save_every seconds: cost grows O(n) per save, O(n²) per run.
              An overnight soak at a 1 s interval is ~86k rows.
            - The save is not atomic. Closing the console window (CTRL_CLOSE_EVENT is not KeyboardInterrupt)
              or a power cut during wb.save leaves a truncated .xlsx, which destroys THAT DAY's earlier
              sessions too.
            - A midnight rollover splits one session across two files.
Impact      Overnight thermal soak data can be lost wholesale, including earlier runs from the same day.
Fix         - Name once at start: rootline_common.naming.session_filename("THERMAL", f"MW100-{ip}", start, "csv")
              → THERMAL_MW100-192-168-1-100_2026-12-14_09-30-05_UTC+0530.csv
            - Write CSV line-buffered (open(..., "x", newline="", encoding="utf-8", buffering=1)), flush each row.
            - Build the .xlsx once at stop (or on demand) from the CSV, via a tmp file + os.replace.
            - Handle the console close: SetConsoleCtrlHandler (win32api) or signal.SIGBREAK → stop and flush,
              then write session.json {status:"aborted"}.
Prevention  Test: kill -9 mid-run → CSV readable up to the last row. Filename test (see A3-005).
Effort      M
```

```
[ID]        A3-002
Severity    BLOCKER
Area        A3 Log naming (per-day files shared across sessions)
Location    Test_Automation/Load_Sim/logfile.py:47-48 (_path), :51-82 (_handle)
            Test_Automation/OCPP/csms/state.py:326 and :371
            Test_Automation/RMS/mqtt_session.py:117-128 (user-fixed log_file_path, appended by mqttx)
Evidence    return LOG_DIR / f"{name}_{date}_{part:03d}.log"            # load_sim_2026-12-14_001.log
            name = f"{_safe_filename(station_id)}_{entry['t'][:10]}.log"  # UTC date, appended
            path = self._log_dir / f"network {entry['t'][:10]}.log"
            log_path = Path(str(body["log_file_path"]).strip())           # same file reused every session
Problem     Bus, network and MQTT logs are per day (Load_Sim and OCPP) or a single user-chosen path (RMS),
            opened in append mode. There is no session start in the name. OCPP uses the UTC date, so in IST
            everything 00:00–05:30 local goes into "yesterday's" file. The OCPP "network <date>.log" name has
            a space.
Impact      Two test runs on the same day, or two engineers' re-runs, are interleaved in one file. Attaching
            "the log of run X" to an Issue is impossible without manual slicing, and RMS overwrites or appends
            to the previous session's evidence.
Fix         Open the session's file once at Session.start with the A3 name; keep the per-day rolling files
            ONLY as an optional "bus trace" inside the session folder:
              {root}/LOAD-SIM/2026-12/LOAD-SIM_SN123_2026-12-14_09-30-05_UTC+0530/bus_001.log
            OCPP: one folder per charger connection session (start = WebSocket accept time).
            RMS: the UI no longer asks for a file; the server builds the path inside the session folder and
            shows it.
Prevention  Test that two Session.start calls in the same second give two different paths (suffix _2).
Effort      M per tool
```

```
[ID]        A4-001
Severity    BLOCKER
Area        A4 Mandatory data folder — not implemented
Location    Every tool's paths module, e.g. Bluetooth/ble_ate/config.py:68, Calibration/calibration/paths.py:19-22,
            DLB/dlb_monitor.py:17, EVAC Testing/evac/paths.py:11-12, EV_Simulator/ev_simulator/paths.py:13,
            Energy Meter/energy_meter/paths.py:9, Load_Sim/logfile.py:28, OCPP/csms/__main__.py:23-24,
            Oscilloscope/oscilloscope/paths.py:21-22, Serial/serial_dbg/config.py:8-10,
            Thermal_Logger/thermal_logger.py:286
Evidence    LOG_DIR = APP_DIR / "logs" ; RESULTS_DIR = APP_DIR / "Results" ; SESSIONS_DIR = APP_DIR / "sessions"
Problem     There is no configured data root. Every tool writes into its own install folder (inside the git
            repo and inside the zip); runs start without any check, and nothing blocks the first run.
Impact      - Reinstall, re-clone or "delete the old folder and unzip the new version" deletes all test
              evidence.
            - Install under C:\Program Files (non-admin) → PermissionError on the first log write.
            - Package.bat must keep a hand-maintained list of 20 log folders to exclude (and already misses
              some, see B7-003).
Fix         rootline_common/config.py + paths.py (02_Correction_Plan §New modules):
              data_root() → reads %APPDATA%\Rootline\config.json; raises DataRootNotSet if missing.
              ensure_data_root() → mkdir(parents=True, exist_ok=True); writability probe; free space
              ≥ 1 GB; not inside the install dir; logs "recreated <path>" when it had to create it;
              raises DataRootUnavailable(path, reason) otherwise. It NEVER falls back.
            Each tool calls ensure_data_root() before Session.start; GUI tools show a blocking dialog with
            "Choose folder…" (QFileDialog / webview folder dialog). The portal's launcher endpoint returns
            412 {"error":"data_root_not_set"} and the UI shows the setup dialog, with the folder picked by
            the Node side (PowerShell FolderBrowserDialog), not the browser.
Prevention  Unit tests for each state: not set / deleted → recreated / unplugged drive → error, no fallback.
            Acceptance test steps 3-8.
Effort      L (shared module + 12 call sites)
```

```
[ID]        B2-001
Severity    BLOCKER
Area        B2 / B7 The production portal runs on the Vite DEV server
Location    Rootline.bat:34 ; package.json "dev": "vite"
Evidence    node "node_modules\vite\bin\vite.js" --open
Problem     Every engineer runs the development server: unminified on-the-fly transforms, HMR websocket,
            the source tree served, devDependencies required at runtime, and `npm install` on first launch
            (network plus a moving ^ range of ~300 packages). The tool launcher only exists because the dev
            server hosts it.
Impact      A different PC can get different package versions (package-lock is honoured by `npm ci`, not
            by the `npm install` the launcher runs), and startup takes minutes and fails offline or behind a
            proxy. Any dev-only Vite behaviour (port hopping A5-001, HMR full reloads that drop unsaved
            dialogs) is shipped to users.
Fix         Rootline.bat: `npm ci --omit=dev` is not possible while Vite is the server, so ship a built
            bundle plus a tiny Node server:
              npm run build  →  dist/
              server/serve.mjs: node:http static server for dist/ plus the same /api/tools/launch and
              /api/db handlers, binding 127.0.0.1:5173 strictly.
            Rootline.bat runs `node server\serve.mjs`. Keep `npm run dev` for development only.
            At minimum, for this release: change `call npm install` to `call npm ci`.
Prevention  CI builds dist and smoke-tests serve.mjs. Release zip contains dist/ and no node_modules.
Effort      M
```

```
[ID]        B2-004
Severity    BLOCKER
Area        B2 Deployed website ↔ local launcher (reported from the deployed portal, 2026-12-14)
Location    src/services/toolsService.ts:133-151 (launch), :147 (the message)
            server/toolLauncher.ts:44-58 (endpoint exists only in configureServer / configurePreviewServer)
            src/features/tools/ToolsPage.tsx (Launch button always enabled)
Evidence    Screenshot of the deployed portal, Test Automation → Bluetooth ATE Dashboard → Launch:
              "Launching needs the portal running on this PC (Rootline.bat)"
            const body = (await res.json().catch(() => ({}))) as { path?: string; error?: string }
            if (!res.ok || !body.path) throw new Error(body.error ?? 'Launching needs the portal running on this PC (Rootline.bat)')
Problem     The launcher is a Vite dev/preview middleware. `npm run build` produces static files only
            (dist/), so on the deployed site POST /api/tools/launch goes to the static host, which answers
            404/405 or the SPA index.html with no JSON `path`. Every Launch button on the deployed portal
            therefore fails, for all 12 tools.
            This message is also MISLEADING on the hosted site. Running Rootline.bat does not help a page
            loaded from the hosted URL, because the request goes to the hosted origin (relative URL), not to
            this PC. Even a real server at the hosted origin could only start programs on the SERVER, never
            on the engineer's PC.
            The same deployment exposes two related gaps:
            - A2: the hosted URL has no login (see A2-002), so anyone with the link can open it.
            - A5: records live in localStorage per origin, so the hosted portal and the local
              (localhost:5173) portal are two separate, unconnected record stores on the same PC.
Impact      Test Automation is unusable from the deployed portal. Engineers are told to do something
            (run Rootline.bat) that does not fix it, so every one of them will raise the same support question.
Fix         Decide the architecture explicitly. Recommended order:
            1. This release (S): the hosted build detects that it has no launcher and says so honestly.
               - Plugin and serve.mjs add GET /api/health → {"launcher": true, "version": "..."}.
               - toolsService.launcherAvailable(): fetch('/api/health', {signal: AbortSignal.timeout(2000)})
                 and check JSON launcher === true; cache the result.
               - When it is false, disable Launch and show: "Launching tools works only in the local portal on
                 the test PC. Double-click Rootline.bat there, then open http://localhost:5173." with a
                 copy-link button. Keep "Usage & details".
               - Treat a non-JSON or 404/405 response as "no launcher here", not "portal not running".
            2. REQUIRED, decided by the project owner on 2026-12-14 ("engineers need to launch from the hosted
               URL"): a local agent. Design: 04_Local_Agent_Design.md.
               - Rootline.bat (or a tray app) runs an agent on http://127.0.0.1:47800 only.
               - CORS: allow ONLY the exact deployed origin (never *), answer the preflight with
                 Access-Control-Allow-Private-Network: true (Chrome Private Network Access / Local Network
                 Access; newer Chrome shows a one-time permission prompt).
               - Pairing: the agent prints a one-time code; the hosted page stores the resulting token and
                 sends it in X-Rootline-Token; the agent launches by toolId only (A2-004).
               - The hosted page calls the agent through its own configurable URL in src/config.ts
                 (VITE_LOCAL_AGENT_URL), with a 10 s timeout, and shows "Local agent not running on this PC"
                 when it is unreachable.
               - Check browsers: Chrome/Edge (PNA prompt), Firefox (allows loopback), Safari (may block an
                 https → http://127.0.0.1 request; document it as unsupported).
            3. Before the hosted URL is shared at all: put Cloudflare Access (or equivalent SSO) in front of
               it (A2-002), and decide whether hosted records replace or sync with local ones (A5-001).
Prevention  Acceptance test step 14 (hosted build). CI smoke test: build dist, serve it with a plain
            static server, assert that the Launch button is disabled with the hosted-mode message.
Effort      S (honest hosted mode) / L (local agent + pairing)
```

```
[ID]        B3-001
Severity    BLOCKER
Area        B3 Data integrity (silent write failures)
Location    Test_Automation/Load_Sim/logfile.py:76-77, :118-119, :123-133
Evidence    f = open(p, "a", encoding="utf-8", buffering=1)
            except OSError:
                return None                 # caller drops the line
            ...
            except OSError:
                pass                        # write failed: data dropped, nobody told
Problem     Any write error (USB drive removed, share offline, disk full, file locked) silently drops bus-log
            lines for the rest of the run. The low-disk "PAUSED" notice is itself written through the same path.
            (46 `except …: pass` sites repo-wide; this is the one that loses test data.)
Impact      An overnight Load_Sim run reports success while hours of bus data are missing.
Fix         Count failures in status(): {"write_errors": n, "last_error": str(exc), "since": ts}; the UI shows a
            red "LOGGING FAILED" banner; Session.mark_failed("log write error") once n > 0; retry opening
            once per housekeep cycle.
Prevention  Ruff rule S110 (try-except-pass) on with an allow-list; test that a read-only folder makes
            status().write_errors > 0.
Effort      S
```

### MAJORS

```
[ID]        A1-001
Severity    MAJOR
Area        A1 Per-user settings inside the repo / tracked in git
Location    Test_Automation/Load_Sim/load_sim_settings.json (TRACKED, modified in working tree);
            Calibration/calibration_settings.json, EV_Simulator/ev_simulator_settings.json,
            Energy Meter/energy_meter_settings.json, Oscilloscope/oscilloscope_settings.json,
            Thermal_Logger/thermal_logger_settings.json, RMS/profiles.json, Serial/data/serial_settings.json,
            Bluetooth/data/*.json, EVAC Testing/config/rms_certs_installed.json (untracked, not ignored)
Evidence    rms_certs_installed.json:6  "key_path": "D:\\Rootline\\Rootline-new\\Test_Automation\\EVAC Testing\\Prod_RMS_Certs\\mqtts_client_key.txt"
Problem     COM ports, IPs, cert paths and last-used values are written next to the code. One is tracked (so
            every pull fights the local value) and one holds absolute D:\ paths to a private key. Package.bat
            needs a 20-item /XF list to keep them out.
Impact      git pull conflicts; a new PC inherits the author's COM ports and D:\ paths; secrets paths leak.
Fix         rootline_common.paths.user_config_dir() = platformdirs.user_config_dir("Rootline", appauthor=False)
            → %APPDATA%\Rootline\<tool>\settings.json. git rm --cached Test_Automation/Load_Sim/load_sim_settings.json;
            ship *.defaults.json instead. Migrate on first run (copy the old file if present, then rename it to .migrated).
Prevention  .gitignore: Test_Automation/**/*_settings.json, **/profiles.json, **/config/*_installed.json.
            CI check: no tracked file matches *_settings.json.
Effort      M
```

```
[ID]        A1-002
Severity    MAJOR
Area        A1 / A4 Silent fallback to another folder
Location    Test_Automation/Serial/serial_dbg/ui/main_window.py:240-242
            Test_Automation/Load_Sim/load_sim.py:192-194
Evidence    if not folder.is_dir():  # saved on another PC, or a drive that is gone
                folder = config.CAPTURE_DIR
            self.log_dir_error = logfile.set_folder(saved...); if self.log_dir_error: logfile.set_folder("")
Problem     When the chosen folder is missing, Serial does not try to recreate it and quietly offers the
            install folder. Load_Sim recreates it if possible (good), but on failure switches to Load_Sim/logs
            and only shows the reason in a status field.
Impact      Data ends up in the wrong place; the engineer later "can't find" the logs, or they are
            deleted with the install folder.
Fix         Use ensure_data_root() (A4-001): recreate; if impossible, a blocking error naming the path and
            the reason; no fallback.
Prevention  Unit test: a folder on an unmounted drive letter → DataRootUnavailable, no file written anywhere.
Effort      S
```

```
[ID]        A1-003
Severity    MAJOR
Area        A1 No central config module (12 copies)
Location    11 separate paths/config modules listed in A4-001 + src/data/seed.ts tool launchers/locations
Problem     Every tool re-implements APP_DIR, LOG_DIR, SETTINGS_FILE, venv bootstrap and settings load/save.
            A change to the data-root rule means 12 edits that will drift.
Fix         Test_Automation/_common/rootline_common/ (installed into each venv with `pip install -e ../_common`):
            config.py, paths.py, naming.py, session.py, applog.py. See 02_Correction_Plan.
Prevention  CI grep: `APP_DIR / "logs"` is forbidden outside _common.
Effort      L
```

```
[ID]        A2-003 / B5-004
Severity    MAJOR
Area        B5 CSRF / DNS-rebinding on EVAC (the only Flask app without the guard)
Location    Test_Automation/EVAC Testing/evac/web/app.py (create_app has no before_request);
            compare RMS/app.py:109-117, OCPP/csms/web.py:52-60, DLB/app.py:50-58
Evidence    @app.post("/api/run/<action>")  … elif action == "stop": r.stop()
            @app.post("/api/profiles/<name>") prof = merged(body()) … save_profile(name, prof)
Problem     Any web page the engineer visits can send a simple (no-preflight) form POST to
            http://127.0.0.1:5300/api/run/stop or /api/profiles/<existing> (empty body → profile overwritten
            with defaults). With no Host check, a DNS-rebinding page can also READ the API and drive full runs
            on the real bench (relays, firmware flashing).
Impact      Test runs aborted or charger hardware commanded by a web page; profiles reset.
Fix         Copy the existing guard into evac/web/app.py:
              LOCAL_HOSTS = {"127.0.0.1", "localhost"}
              @app.before_request
              def local_only():
                  if urlsplit(f"//{request.host}").hostname not in LOCAL_HOSTS: abort(403)
                  o = request.headers.get("Origin")
                  if o and urlsplit(o).netloc != request.host: abort(403)
                  if request.method == "POST" and not request.is_json: abort(415)
            Better: move it to rootline_common.web.local_only(app) and use it in all four apps.
Prevention  A test per app: POST with Origin: http://evil.test → 403; Host: evil.test → 403.
Effort      S
```

```
[ID]        A2-004
Severity    MAJOR
Area        A2 Launcher endpoint scope
Location    server/toolLauncher.ts:21, :49-50, :94-104
Evidence    const LAUNCHABLE = new Set(['.bat', '.cmd', '.exe'])
            roots = [config.root, ...extra]
            if (!origin) return // same-origin fetches without Origin are still JSON-gated above
Problem     The allowed root is the whole project, so every node_modules\.bin\*.cmd and every
            .venv\Scripts\*.exe is "launchable" by any record whose Launcher field a user edits. A local
            process (any user-level malware or script) can call it without Origin; there is no token and no
            log beyond console.log.
Impact      Low on a single-user PC, but it is a generic "run any exe under this tree" endpoint with no audit.
Fix         Launch by TOOL ID, not by path: POST {toolId}. The server resolves the launcher from a manifest
            (Test_Automation/tools.json) that it owns; the UI cannot supply paths. Add a per-start random
            token, injected into index.html by the plugin and required in the X-Rootline-Token header. Write
            an audit line {ts, user, toolId, pid} to <dataRoot>/audit.log.
Prevention  Test: launching "node_modules\.bin\vite.cmd" → 403.
Effort      M
```

```
[ID]        A3-003
Severity    MAJOR
Area        A3 Name generated at export/stop time
Location    Test_Automation/Energy Meter/energy_meter/app.py:229 and :239
Evidence    path = self.log_dir / f"modbus_log_{time.strftime('%Y%m%d_%H%M%S')}.csv"   # inside export_log()
Problem     The file is named when the user clicks Export, not when the session started; the contents are
            whatever is in the in-memory ring at that moment.
Impact      Filenames don't identify the test session; data that scrolled out of the ring is lost.
Fix         Start a session at Connect: stream the Modbus log to the session CSV as it happens; "Export" becomes
            "Open session folder".
Prevention  A3-005 test.
Effort      M
```

```
[ID]        A3-004
Severity    MAJOR
Area        A3 Start time taken more than once per session
Location    Test_Automation/Load_Sim/recorder.py:33 and :40 ; Test_Automation/DLB/logger.py:37 and :52
Evidence    self.started = time.strftime("%Y-%m-%d %H:%M:%S")
            self.csv = RotatingCsv(..., "record_" + time.strftime("%Y%m%d_%H%M%S"), header)
            stamp = datetime.now().strftime(...)  …  f"# DLB Monitor Log — started {datetime.now().isoformat(...)}"
Problem     Two clock reads per session; across a second boundary the header/manifest and the filename differ.
            Both are naive local time with no timezone.
Fix         start = rootline_common.session.now() once; pass it to naming and to the header.
Prevention  Lint rule: datetime.now() / time.strftime are banned outside rootline_common.timeutil.
Effort      S
```

```
[ID]        A3-005
Severity    MAJOR
Area        A3 No timezone, inconsistent formats across tools
Location    All file names found: %Y%m%d_%H%M%S (Bluetooth, Calibration, DLB, EVAC, Energy Meter, Load_Sim),
            %Y%m%d-%H%M%S (Bluetooth commands/store.py:104), %Y-%m-%d only (Thermal, Load_Sim, OCPP),
            user-typed (RMS, Serial). 73 naive datetime.now()/localtime vs 24 timezone-aware uses.
Problem     There is no single format; no UTC offset anywhere; files from the IST bench and a remote PC cannot
            be ordered.
Fix         rootline_common/naming.py:
              def session_stem(tool, device, start: datetime) -> str:
                  start = start.astimezone()                       # aware, local
                  off = start.strftime("%z"); off = f"UTC{off[:3]}{off[3:]}"
                  dev = re.sub(r"[^A-Za-z0-9-]+", "-", device or "NA").strip("-")[:40]
                  return f"{tool}_{dev}_{start:%Y-%m-%d_%H-%M-%S}_{off}"
              def unique(path: Path) -> Path:  # _2, _3 … never overwrite (open with "x")
Prevention  Parametrised tests: illegal chars stripped, offset present, sortable, collision → _2.
Effort      S (module) + per-tool adoption in A3-001/002
```

```
[ID]        A5-003
Severity    MAJOR
Area        A5 Backup/restore
Location    src/components/layout/UserMenu.tsx:44-50 (exportBackup); README "Give the project to someone"
Problem     The only protection against A5-001 is a manual JSON export that nobody is reminded to do.
Fix         Until the disk store exists: an automatic daily export to <dataRoot>/portal/backup-YYYY-MM-DD.json
            through the Node plugin (keep 14), plus a "last backup: n days ago" chip in the user menu.
Effort      S
```

```
[ID]        B1-001
Severity    MAJOR
Area        B1 Version pinning
Location    package.json (no "engines"; all deps ^); no .nvmrc; Python: no .python-version, requirements use
            open ranges (DLB/requirements.txt and RMS/requirements.txt have NO upper bounds: flask>=3.0 …)
            Launchers pick "py -3" → whatever newest Python is installed (Thermal_Logger.bat: any ≥3.9).
Problem     Two PCs set up a week apart get different dependency trees; a new major Python (3.14) or Flask 4
            will be picked up silently.
Fix         package.json "engines": {"node": ">=22.12 <23"} + .nvmrc "22"; Rootline.bat uses `npm ci`.
            Python: one supported version (3.12), launchers try "py -3.12" first; per tool a
            requirements.lock generated with `uv pip compile requirements.txt -o requirements.lock` (or
            pip-tools), and the installer uses the lock with --require-hashes.
Prevention  CI job installs from the locks on a clean runner.
Effort      M
```

```
[ID]        B1-002
Severity    MAJOR
Area        B1 Windows-only, undocumented per tool
Location    server/toolLauncher.ts:76 (501 on non-Windows, good); os.startfile in 6 tools (e.g.
            DLB/logger.py:84, Load_Sim/load_sim.py:1149, OCPP/csms/web.py:314); .bat-only launchers
Problem     Fine as a decision, but it is not stated per tool, and os.startfile raises AttributeError on Linux
            where tests may run (CI).
Fix         rootline_common.platform.open_folder(path) with Windows/macOS/Linux branches; README states
            "Windows 10/11 only" per tool.
Effort      S
```

```
[ID]        B2-002
Severity    MAJOR
Area        B2 Fetch without timeout; no tool status
Location    src/services/toolsService.ts:138-148
Evidence    res = await fetch(LAUNCH_ENDPOINT, { method: 'POST', headers: …, body: … })
Problem     No AbortController timeout. The portal never learns whether the tool is running, crashed, or
            already open (double launch = second console, a port clash for the Flask tools).
Fix         const ctl = AbortController; setTimeout(() => ctl.abort(), 10_000).
            The plugin keeps {toolId → pid}; GET /api/tools/status; the UI shows Running/Stopped and offers
            "Open" instead of "Launch" when it is already running (Flask tools: probe /api/health).
Effort      M
```

```
[ID]        B2-003
Severity    MAJOR
Area        B2 Port conflicts on tool web UIs
Location    DLB/app.py:21 (:5000), OCPP/csms/__main__.py:25 (:5100), RMS/app.py:33 (:5200), EVAC (:5300),
            seed.ts:69,85,101,197 hard-coded URLs
Problem     Fixed ports with no detection. Port 5000 is commonly taken (other Flask dev servers, Windows
            components on some PCs). Seed text tells the user a URL that may be wrong.
Fix         Ports in rootline_common config; on bind failure print "Port 5000 is used by <process> (pid n).
            Close it or set dlb.port in %APPDATA%\Rootline\config.json"; the tool registers its actual URL in
            <dataRoot>/run/<tool>.json, which the portal reads.
Effort      S
```

```
[ID]        B3-002
Severity    MAJOR
Area        B3 Automatic deletion of test data
Location    Test_Automation/Load_Sim/logfile.py:31 (TOTAL_CAP_BYTES = 3 GB), :104-115
Evidence    for p in files: … if total <= TOTAL_CAP_BYTES: break … p.unlink()
Problem     The tool deletes the oldest bus logs in the (user-chosen) log folder once 3 GB is reached. Good
            that it is pattern-restricted, but it deletes evidence without asking, and with no record of what
            was deleted.
Fix         Rotation must stay inside the CURRENT session folder (cap per session), never touch older
            sessions; a deletion writes an entry into session.json {"rotated_out": [...]}. Old-session cleanup
            is a manual admin action.
Effort      S
```

```
[ID]        B3-003
Severity    MAJOR
Area        B3 App logs vs data logs; print()
Location    141 print() calls (EV_Simulator/main.py 37, Thermal_Logger 15, OCPP/csms/__main__.py 9 …)
Problem     Console-only diagnostics vanish when the window closes; there is no app log to attach to a bug.
Fix         rootline_common.applog.setup(tool) → RotatingFileHandler(%LOCALAPPDATA%\Rootline\logs\<tool>.log,
            5 MB × 5) + console; replace print with log.info (CLI tables may keep print).
Prevention  Ruff T20 (flake8-print) on non-CLI modules.
Effort      M
```

```
[ID]        B4-001
Severity    MAJOR
Area        B4 Console close / kill skips cleanup
Location    DLB/app.py:231, RMS/app.py:440, Oscilloscope/oscilloscope_app.py:42-43 (atexit only);
            Thermal_Logger/thermal_logger.py:341 (KeyboardInterrupt only); RMS "changes the Windows power plan,
            then restores it" (seed.ts:101, RMS/power.py)
Problem     Closing the console window (X), logging off, or the portal-launched detached cmd being killed does
            not raise KeyboardInterrupt, and atexit is not guaranteed. Files stay unflushed, no "aborted"
            status is recorded, and RMS leaves the PC on a modified power plan.
Fix         rootline_common.lifecycle.install_shutdown(cb): signal.SIGBREAK + win32 SetConsoleCtrlHandler
            (CTRL_CLOSE/LOGOFF/SHUTDOWN) → cb() within ~5 s; RMS writes the original power plan GUID to
            <dataRoot>/run/rms_powerplan.json and restores it on next start if present.
Effort      M
```

```
[ID]        B4-002
Severity    MAJOR
Area        B4 Unbounded auto-restart
Location    Test_Automation/Load_Sim/Load_Sim.bat:9-15
Evidence    :run … if "%errorlevel%"=="0" exit /b 0 … session_store.py --pending || goto :failed … ping -n 11 … goto :run
Problem     A crash at startup with a pending session restarts every 10 s forever (crash loop overnight, a new
            pywebview window every 10 s).
Fix         set /a TRIES+=1 & if %TRIES% GEQ 5 (echo Gave up after 5 restarts & goto :failed); reset the counter
            after a run lasts more than 10 minutes.
Effort      S
```

```
[ID]        B4-003
Severity    MAJOR
Area        B4 The portal cannot stop or see launched tools
Location    server/toolLauncher.ts:165-179 (detached, unref, stdio ignore)
Problem     The prompt requires Stop to kill children and grandchildren. Today there is no stop at all, and
            the pid returned is cmd.exe's, not Python's.
Fix         Track the pid; Stop = `taskkill /PID <pid> /T` (graceful first: the tool exposes /api/shutdown or
            listens for CTRL_BREAK via GenerateConsoleCtrlEvent), then /F after 10 s.
Effort      M
```

```
[ID]        B5-005
Severity    MAJOR
Area        B5 / B9 Stack traces returned to the browser
Location    Test_Automation/EVAC Testing/evac/web/app.py:55-62
Evidence    return jsonify({"ok": False, "error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()[-2000:]}), 500
Problem     Internal paths and code are exposed; the UI shows a traceback instead of what-why-fix (which EVAC
            otherwise does well via EvacError(cause, fix)).
Fix         Log the trace with an incident id; return {"error": "Unexpected error", "incident": id,
            "fix": "See logs/evac.log, entry <id>"}.
Effort      S
```

```
[ID]        B5-006
Severity    MAJOR
Area        B5 Path accepted from the browser
Location    Test_Automation/RMS/mqtt_session.py:117-128, :318
Evidence    log_path = Path(str(body["log_file_path"]).strip()) … Path(config["log_file_path"]).parent.mkdir(parents=True, …)
Problem     The browser decides an arbitrary absolute write location (any drive, any folder, creating folders).
            The local guard limits who can call it, but this is still the pattern B5 forbids.
Fix         Remove the field (A3-002): the path is derived as <dataRoot>/RMS/<yyyy-mm>/<session>/mqtt.log.
Effort      S
```

```
[ID]        B6-001
Severity    MAJOR
Area        B6 Configuration
Location    repo root (no .env.example); ROOTLINE_LAUNCH_ROOTS read in toolLauncher.ts:49 is the only env var
Problem     Settings are scattered over ~15 JSON files with no schema; a bad value is discovered at use time.
Fix         One %APPDATA%\Rootline\config.json validated at startup (pydantic or a dataclass + explicit checks;
            zod on the Node side), and .env.example documenting ROOTLINE_LAUNCH_ROOTS, ROOTLINE_DATA_ROOT,
            ROOTLINE_PORT.
Effort      M
```

```
[ID]        B6-002
Severity    MAJOR
Area        B6 Unsafe defaults
Location    EVAC profile.py:31 (csms host 0.0.0.0), OCPP/csms/server.py:230, DLB/app.py:237 allow_unsafe_werkzeug=True
Problem     The defaults are the permissive ones (see B5-003). DLB runs the Werkzeug development server
            explicitly marked unsafe.
Fix         Safe defaults (bind to a specific adapter, auth on); DLB: use flask-socketio with simple-websocket
            under waitress, or document why the dev server is accepted (localhost-only, single user).
Effort      S
```

```
[ID]        B7-001
Severity    MAJOR
Area        B7 No CI
Location    no .github/workflows, no pipeline config
Fix         GitHub Actions (or the team's CI) on push: npm ci → tsc -b → eslint → vite build; per tool:
            ruff check, pytest (windows-latest and ubuntu-latest where the tool is not hardware-bound),
            gitleaks, npm audit --audit-level=high, pip-audit -r requirements.lock.
Effort      M
```

```
[ID]        B7-002
Severity    MAJOR
Area        B7 Versioning / changelog
Location    package.json "version": "0.1.0" (never shown in the UI); EVAC exposes __version__ (good);
            no git tags; no CHANGELOG.md
Fix         Single VERSION file at root; Vite define __APP_VERSION__ (shown in the user menu); every
            session.json records app_version and git describe; tag releases vX.Y.Z; keep CHANGELOG.md
            (Keep a Changelog format).
Effort      S
```

```
[ID]        B7-003
Severity    MAJOR
Area        B7 Package.bat is an exclude list
Location    Package.bat:16-30
Problem     Misses Prod_RMS_Certs and RMS\example_certs (private keys), EVAC config\rms_certs_installed.json
            (absolute D:\ key paths), and will miss any new tool's logs/settings folder until someone edits
            this list. Bluetooth\firmware is included by design (README), which is easy to forget.
Fix         git archive (B5-001 fix 3). The zip then contains exactly what is in git, by construction.
Effort      S
```

```
[ID]        B7-004
Severity    MAJOR
Area        B7 Working tree not committable as-is
Location    git status: ~40 modified files, untracked Prod_RMS_Certs/, EVAC config/rms_certs_installed.json,
            config/sync_map.json, Load_Sim/ble_policy_check.*
Problem     A release build from this tree would include unreviewed changes and machine-specific state.
Fix         Commit in reviewed groups after B5-001/A1-001 ignores are in place; never release from a dirty tree
            (CI checks `git status --porcelain` is empty in the release job).
Effort      S
```

```
[ID]        B8-001
Severity    MAJOR
Area        B8 Part A rules untested
Problem     The test suites (10 of 12 tools) cover protocol and decoding logic well, but nothing tests path
            resolution, filename generation, folder recreation, the 2-entry ring buffer or config validation,
            because none of those modules exist yet.
Fix         Tests for every rootline_common module (listed in 02_Correction_Plan) + src/lib/sessionHistory.test.ts
            (vitest). Thermal_Logger and Serial get at least a smoke test.
Effort      M
```

```
[ID]        B8-002
Severity    MAJOR
Area        B8 Tests only run on the author's PC
Fix         CI matrix windows-latest + ubuntu-latest (hardware-free suites; the simulators already exist:
            EVAC sim profile, Energy Meter simulated_meter, OCPP demo). A fresh-machine checklist (03_…).
Effort      M
```

```
[ID]        B9-001
Severity    MAJOR
Area        B9 Data-loss states not visible
Location    src/ (no "not saved" state; see A5-001), Load_Sim logging errors (B3-001)
Fix         A global persistent banner component for "Changes are NOT being saved: <reason> — Export backup now".
Effort      S
```

```
[ID]        B10-001
Severity    MAJOR
Area        B10 Duplicated infrastructure
Location    12 launchers with an identical :setup block; 11 paths modules; 4 Flask local-guards (3 copies + 1
            missing); settings load/save per tool
Fix         rootline_common + one shared launcher template (_common/launch_tool.cmd <tool> <entry> <imports>)
            called from each tool's 3-line .bat.
Effort      L
```

```
[ID]        B10-002
Severity    MAJOR
Area        B10 Dead/legacy code shipped
Location    Test_Automation/OCPP/Test_Ref/OCPP_Server/src/OcppServerMain_Rev02 - Copy.py,
            OcppServerMain_Rev02.py, OcppServerMain_Rev02_PingPong_2024.py, CheckSendChargerResponse.py
Evidence    Packet_SendTime= strftime("%Y:%m:%d_%H:%M:%S :")   (":" is illegal in Windows filenames)
Problem     A "- Copy.py" file and three near-duplicate legacy servers are tracked and shipped; they confuse
            greps and reviews (they show up in every A3 search).
Fix         Move to a separate archive repo or delete; if kept as reference, rename the folder to
            Test_Ref_ARCHIVED and exclude it from packaging and lint.
Effort      S
```

### MINORS

```
[ID]        A1-004   MINOR   Location: Test_Automation/EVAC Testing/evac/drivers/csms_driver.py:30
Evidence    Path("C:/Program Files (x86)/cloudflared/cloudflared.exe"), Path("C:/Program Files/cloudflared/cloudflared.exe")
Problem     Fixed install paths (used only after shutil.which, which is good); the drive letter is assumed.
Fix         Use os.environ["ProgramFiles"], os.environ["ProgramFiles(x86)"]; allow config override evac.cloudflared_path.
Effort      S
```

```
[ID]        A3-006   MINOR   Location: Bluetooth/ble_ate/command_function/ui/window.py:367
Evidence    stamp = outcome.entries[0].time.strftime("%Y%m%d_%H%M%S") if outcome.entries else "empty"
Problem     Same-second exports collide ("…_empty.csv" every time); check that the writer opens with "x" or a unique suffix.
Fix         naming.unique().
Effort      S
```

```
[ID]        B1-003   MINOR   Location: Rootline.bat:12
Problem     The Node check accepts 20.19+, 22.12+ or any >22, while README says "20.19+ or 22.12+". Node 20 is
            EOL in April 2026, so it is already past end-of-life.
Fix         Require ≥22.12 and align the README with .nvmrc.
Effort      S
```

```
[ID]        B1-004   MINOR   Location: all tool .bat files (setlocal: 0 of 15)
Problem     No setlocal: PY, TRIES and similar variables leak into the caller's console when a .bat is run from
            an existing cmd.
Fix         Add `setlocal EnableExtensions` after @echo off.
Effort      S
```

```
[ID]        B3-004   MINOR   Location: OCPP/csms/state.py:326-335, :371-375
Problem     Open, append and close per message is safe, but slow under load (one open per OCPP frame) and has
            no write-error surfacing.
Fix         Keep one handle per session (A3-002) with line buffering.
Effort      S
```

```
[ID]        B9-002   MINOR   Location: src/data/seed.ts:69,85,101,197 (tool descriptions)
Problem     Operating instructions (ports, log folders) are hard-coded prose that will be wrong after A4/B2-003.
Fix         Generate from the tool manifest (Test_Automation/tools.json).
Effort      S
```

```
[ID]        B10-003  MINOR   Location: src/data/acChargerWorkbook.ts (8,299 lines / 252 KB)
Problem     The bundled test library is TypeScript source: it bloats the main chunk and gets seeded into localStorage.
Fix         Ship it as /public/data/ac-charger-workbook.json, fetched lazily on first use.
Effort      S
```

```
[ID]        B10-004  MINOR   Location: README.md:3
Problem     "plus five test tools" — there are 12; README lists 9 READMEs; Thermal Logger, Load_Sim and EV
            Simulator are missing from the requirements table.
Fix         Generate the table from tools.json or update it by hand each release (PR checklist).
Effort      S
```

### NITS

- `NIT` OCPP `network <date>.log` has a space in the name (`OCPP/csms/state.py:371`). Use `network_<…>`.
- `NIT` `Load_Sim.bat:14` uses `ping -n 11 127.0.0.1` as a sleep. Use `timeout /t 10 /nobreak >nul`.
- `NIT` `DLB/dlb_monitor.py:174` `os.system("cls")`. Use `print("\033[2J\033[H")` or leave it, but it is the only `os.system` in the repo.
- `NIT` Two `.flake8` configs (OCPP, RMS) and no repo-wide ruff config. Consolidate into one `ruff.toml`.

---

## 4. Future-risk register

| # | Trigger | Consequence | Prevention |
|---|---|---|---|
| R1 | A 13th tool is added by copy-pasting an existing folder | Another `APP_DIR/"logs"`, another unguarded Flask app, another Package.bat exclusion forgotten | rootline_common + tools.json manifest + a CI check that every tool imports `rootline_common.session` |
| R2 | Portal records grow (one year of executions + activity) | localStorage quota is reached and saves fail silently (A5-001b) | Disk store; meanwhile show the storage size in the user menu and warn at 3 MB |
| R3 | Two engineers share one bench PC with one Windows login | Records and logs are attributed to whoever typed their name last | Per-engineer Windows accounts or a login (A2-002) |
| R4 | The team wants to see each other's results | Browser-only data can't be shared except by manual JSON import, which overwrites (`replaceStore`) | Server-side store (one shared DB/API), and before that, merge-import instead of replace |
| R5 | Python 3.14 / Flask 4 / PySide 7 released | Fresh installs break while old PCs keep working ("works on my machine" returns) | Lockfiles + pinned Python (B1-001) |
| R6 | Data root put on a network share | File locking, latency and offline drops during overnight runs | Write locally first and sync to the share at session end; `ensure_data_root` warns for UNC paths |
| R7 | The OCPP/EVAC CSMS gets used on the office LAN or with the internet tunnel more often | Exposure of B5-002/003 grows | Auth + allow-list + bind-to-adapter as defaults |
| R8 | A cert rotation happens for RMS | Certs scattered in 2 tool folders and a JSON with absolute paths go stale | One cert store in %APPDATA%\Rootline\certs, referenced by environment name |
| R9 | Load_Sim/EVAC runs spanning midnight or a DST change (if used abroad) | Per-day files split one session; naive timestamps duplicate or skip an hour | Session-scoped files + aware timestamps (A3-005) |
| R10 | **Already happening (2026-12-14):** the portal is hosted | Launch is broken (B2-004), the hosted URL has no login, and hosted and local records are separate stores | Treat hosting as a new architecture: auth first, server DB, and a local agent with paired-token auth plus Private Network Access headers (B2-004 fix 2–3) |

---

## 5. Final correction plan

See **[02_Correction_Plan.md](02_Correction_Plan.md)**.

## 6. Fresh-machine acceptance test

See **[03_Fresh_Machine_Acceptance_Test.md](03_Fresh_Machine_Acceptance_Test.md)**.
