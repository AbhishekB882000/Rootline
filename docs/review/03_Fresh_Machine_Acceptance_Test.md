# Rootline — Fresh-Machine Acceptance Test

Run this after the correction plan's groups 1–3 are done, before handing Rootline to anyone. Run it on a clean PC, as a person who is **not** the author.

Several steps test behaviour that does not exist yet (the data folder, sessions, the 2-session history, Stop). On today's code they are expected to fail. They are the definition of done for the fixes.

## Test PC requirements

| Condition | Why |
|---|---|
| Windows 10 or 11, fresh user profile | No leftover `%APPDATA%\Rootline`, browser storage or global Python packages |
| Windows account that is **not** an administrator and whose name is **not** the author's | Catches A1 user-name and admin assumptions |
| Install path with a space, a non-ASCII character and `&`, e.g. `C:\Users\<tester>\Test Tools & Rigs\Rootline-é` | Catches quoting and encoding bugs |
| A USB stick (or a second drive letter) to use as the data root | Used for the "drive unplugged" step |
| Node.js at the version in `.nvmrc` and Python at the version in the README; nothing else installed | Catches unlisted prerequisites |
| Hardware not required. Simulators: EVAC `sim_dryrun`, Energy Meter simulated meter, OCPP demo, Load_Sim test mode | Lets the test run anywhere |

Record every step in the results table at the end: **Pass / Fail + note + screenshot**.

## Steps

### 1. Get the build
1. Download the release zip produced by CI from the tag (not a `Package.bat` zip from someone's PC). Unzip it to the path with spaces.
2. **Check:** the zip's SHA256 matches `SHA256SUMS.txt` from the same release (`certutil -hashfile Rootline_vX.Y.Z.zip SHA256`).
3. **Check:** the zip contains no `*.key`, `*.pem`, `*_Certs`, per-PC `*_settings.json` (the shipped `*_settings.defaults.json` are fine), `logs`, `Results`, `sessions`, `node_modules` or `.venv`. Command, from the unzipped folder: `python scripts\check_release_content.py --zip ..\Rootline_vX.Y.Z.zip` must end with "0 not allowed". (CI already ran the same check; this repeats it on the downloaded file.)

### 2. First launch of the portal
1. Double-click `Rootline.bat`. Node is **not** installed on this PC beforehand: the zip brings its own (`runtime\node\node.exe`).
2. **Check:** it prints "Using Node.js v22.x (…\runtime\node\node.exe)"; it does not run `npm` at all; the Rootline Agent window opens; the browser opens at `http://localhost:5173`.
3. **Check:** the version shown in the user menu equals the zip's tag.
4. **Check:** the user shown is this Windows account, not the author's name and not "Engineer".

### 3. Blocked until a data folder is set (A4)
1. In the portal, go to Test Automation and launch **Bluetooth ATE**.
2. **Check:** the launch is refused with a blocking dialog, "Set the data folder before running any test." No console window opens and no folder is created anywhere.
3. Start `Test_Automation\Thermal_Logger\Thermal_Logger.bat` directly (not through the portal).
4. **Check:** it also refuses to log and names where to set the folder. Nothing is written under the install folder (`dir /s /b "<install>\*.log"` and `*.csv` find nothing new).

### 4. Set the data folder
1. In the setup dialog choose `E:\RootlineData` on the USB stick, using the native folder picker.
2. **Check:** these are refused with a clear reason: a folder inside the install folder; a read-only folder; a drive with less free space than the threshold.
3. **Check:** `%APPDATA%\Rootline\config.json` contains the path, the install folder contains no settings file, and `audit.log` in the data root has a "data root set" entry with the Windows user.

### 5. Run each tool once (simulators)
For each tool (Bluetooth, Serial, DLB, OCPP CSMS, RMS, Load_Sim, Energy Meter, Calibration, Oscilloscope, EV Simulator, EVAC, Thermal Logger): launch it from the portal, start a session in simulation or dry-run mode, let it run for at least 60 s, then stop it from the tool.

For **every** tool:
- **Check:** the files are in `E:\RootlineData\{TOOL}\{YYYY-MM}\{TOOL}_{device}_{YYYY-MM-DD}_{HH-MM-SS}_UTC+HHMM\`.
- **Check:** the timestamp in the name equals the **start** time shown in the tool (write the start time down before stopping), not the stop time.
- **Check:** `session.json` has `start`, `end`, `duration_s`, `status: "completed"`, `operator`, `app_version`.
- **Check:** launching the same tool a second time while it is running shows "already running → Open", and no second console appears.

### 6. Filename collision
1. Start two EVAC dry runs for the same serial within the same second (script or double click).
2. **Check:** the second folder ends with `_2`. Nothing is overwritten.

### 7. Data folder deleted
1. Close all tools. Delete `E:\RootlineData` in Explorer.
2. Start a Serial Debug session.
3. **Check:** the folder is recreated at the same path, the session is written there, and the app log contains "data root recreated: E:\RootlineData".

### 8. Data folder unavailable
1. Unplug the USB stick.
2. Start any tool session.
3. **Check:** a hard error names `E:\RootlineData` and the reason ("drive not available"). Nothing is written to the install folder, `%TEMP%` or Documents (search for files modified in the last 5 minutes).
4. Plug the stick back in. The next session works without any reconfiguration.

### 9. Portal data survives (A5-001)
1. Create a task and an issue in the portal.
2. Close the `Rootline.bat` window (the portal server, `serve.mjs`; the agent keeps running). Start any program listening on port 5173 (e.g. `python -m http.server 5173`). Start `Rootline.bat` again.
3. **Check:** the portal server refuses to start with "Port 5173 is used by <process> (pid N)". It does **not** silently open on 5174 with an empty portal. (Records come from the agent, not from this server; the agent's own port is checked in step 14.7.)
4. Free the port and start Rootline. Open `http://127.0.0.1:5173`. **Check:** the same task and issue are visible (data on disk, not tied to the browser origin).
5. Clear the browser's site data and reload. **Check:** the task and issue are still there.
6. Corrupt `<dataRoot>\portal\db.json` (delete its last character). Reload. **Check:** a recovery dialog lists the backups (`db.json.bak1`–`bak3` and the daily copies) with Restore for an admin; nothing is written meanwhile, and the corrupt file is kept and not overwritten.

### 10. Only the last two sessions on the website (A5)
1. Run three short sessions (any tools).
2. **Check:** the portal shows exactly the last 2, newest first. All 3 session folders still exist on disk.
3. Open a second browser tab. Run a fourth session. **Check:** both tabs update to show sessions 4 and 3.

### 11. Stop and kill mid-run (B4)
1. Start a Load_Sim recording. Press **Stop** in the portal.
2. **Check:** within 10 s there are no `python.exe` processes left (`tasklist /fi "imagename eq python.exe"`), and `session.json` has `status: "aborted"` (or `"stopped"`) with an end time.
3. Start a Thermal Logger session. Close its console window with the **X** button.
4. **Check:** the CSV is readable to the last second; `session.json` has `status: "aborted"`.
5. Start an RMS session, then kill it with Task Manager → End task. **Check:** the next RMS start restores the original Windows power plan and says so.

### 12. Security spot checks
1. From another PC on the same network, send `curl -X PUT --data x "http://<test-pc>:9080/C:%5CUsers%5CPublic%5Cpwn.txt"` while an EVAC run with the built-in CSMS is active. **Check:** the request is refused and `C:\Users\Public\pwn.txt` does not exist.
2. Run `curl -X POST -H "Origin: http://evil.test" http://127.0.0.1:5300/api/run/stop`. **Check:** 403.
3. Run `curl -X POST -H "Origin: http://localhost:5173" -H "Content-Type: application/json" -d "{}" http://127.0.0.1:47800/v1/tools/bluetooth/launch` (no pairing token). **Check:** 401 `not_paired`. Also `curl -i http://127.0.0.1:5173/api/tools/launch -X POST`: **Check:** 405 (the portal server has no API).
4. Connect an OCPP client with an ID not on the allow-list. **Check:** refused at the handshake.

### 13. Clean up
1. Delete the install folder. **Check:** no test data is lost (all of it is on `E:\RootlineData`).
2. Unzip the same release to a new path and start it. **Check:** it finds the existing config and data root, and the portal shows the same records and last 2 sessions.

### 14. Hosted (deployed) portal
1. Open the deployed URL in a fresh browser profile.
2. **Check:** a login (Cloudflare Access or SSO) is required before any page loads.
3. With the agent **not** running, go to Test Automation. **Check:** the chip reads "Agent not running" and Launch is disabled on every tool with "Rootline agent not running on this PC. Start 'Rootline Agent' (Rootline-Agent.bat in the Rootline folder), then click Retry." It must **not** read "Launching needs the portal running on this PC (Rootline.bat)" after a click, which is the bug reported on 2026-12-14.
4. **Check:** "Usage & details" still opens for each tool.
5. Start the agent as the non-admin test user (`agent\Rootline-Agent.bat` in the unzipped folder, or `Rootline.bat`). Pair: click "Connect this PC", type the 6-digit code shown in the agent window. **Check:** the browser's local-network permission prompt (Chrome/Edge) appears once and, after allowing it, the chip shows "Connected to <PC name> · agent vX.Y.Z".
6. Click Launch on each of the 12 tools. **Check:** each tool opens on **this** PC; the portal shows it as Running; Stop closes it with no `python.exe` left behind; `<dataRoot>\audit.log` (or `%LOCALAPPDATA%\Rootline\agent\audit.log` while no data folder is set) has one line per launch/stop with the Windows user.
7. Stop the agent and click Launch. **Check:** "Rootline agent not running on this PC" within 10 s.
8. Security: from a page on another origin (e.g. `https://example.com` devtools console) run `fetch("http://127.0.0.1:47800/v1/tools/bluetooth/launch",{method:"POST"})`. **Check:** blocked (CORS) and the agent logs a refused origin. With the right origin but no token: 401. From another PC on the LAN: `curl http://<test-pc>:47800/v1/health` fails to connect.
9. Agent version older than the portal requires: **Check:** the portal shows "Update the Rootline agent (have vA, need ≥ vB)" with the download link, and Launch stays disabled.
10. Repeat steps 5–7 in Firefox. Record Safari as unsupported if it blocks the request (expected; documented).

## Results

| Step | Pass/Fail | Note | Evidence |
|---|---|---|---|
| 1 Get the build | | | |
| 2 First launch | | | |
| 3 Blocked without data folder | | | |
| 4 Set data folder | | | |
| 5 Each tool (12 rows) | | | |
| 6 Collision | | | |
| 7 Folder deleted → recreated | | | |
| 8 Folder unavailable → hard error | | | |
| 9 Portal data survives | | | |
| 10 Last two sessions | | | |
| 11 Stop / kill | | | |
| 12 Security spot checks | | | |
| 13 Reinstall | | | |
| 14 Hosted portal | | | |

Tester: ____________  Windows account: ____________  Date: ____________  Release tag: ____________

**Gate:** every row passes. Any failure goes back into the correction plan, and the release stays blocked.
