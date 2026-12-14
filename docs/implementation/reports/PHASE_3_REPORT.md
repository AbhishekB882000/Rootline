# Phase 3 report

Branch: `fix/phase-3-agent`, stacked on `fix/phase-2-tools` (`e9cc09b`). Nothing is pushed.

| Commit | What |
|---|---|
| `cbf828e` | feat(agent): the Rootline Agent on `127.0.0.1:47800` [B2-004, A2-004, B4-003, B2-002, B2-003, A4-001, A5-001, A5-002, A5-003] |
| `5b533fe` | feat(launch): `Rootline.bat` starts the agent first; `npm run dev` runs it in-process [B2-004, D1] |
| `9e5df8e` | docs(review): `04_Local_Agent_Design.md` matches what was built |

## What exists now

- **`agent/agent.mjs`** plus the modules in `agent/lib/`:
  - `config`: `config.json` and `agent.json`
  - `http`: Host, Origin, CORS, PNA and body checks
  - `auth`: pairing, tokens, roles
  - `tools`: manifest, launch, status, stop
  - `dataRoot`: checks and the folder dialog
  - `db`: `/v1/db`
  - `sessions`
  - `audit`
- **The full API from P3 §3.3**, with the `{error, message, fix}` error shape throughout. Endpoint list: `agent/README.md`.
- **`agent/Rootline-Agent.bat`:**
  - checks for Node 22.12 or newer, or uses a `node.exe` placed next to it;
  - has `--install-autostart` and `--remove-autostart`;
  - pauses on error.
- **`Rootline.bat`** reuses an agent that already answers `/v1/health`. Otherwise it starts one in a minimised window and waits up to 10 s, then starts the portal as before. Phase 4 replaces Vite with `serve.mjs`.
- **`npm run dev`:** the Vite plugin starts the same agent code inside the dev server, or reuses the running agent. The old `/api/tools/launch` endpoint stays until Phase 4 moves the portal to `agentClient`.
- **First run** creates `%APPDATA%\Rootline\agent.json` from `agent/defaults.json`, with `testAutomationDir` = `..\Test_Automation`. If `tools.json` isn't there, the agent asks with the folder dialog.

## Decisions taken in this phase

| Decision | Why |
|---|---|
| **No `ajv`.** `config.json` is checked by a hand-written mirror of `shared/config.schema.json` (`configProblem`). | `ajv` is only here as eslint's v6 dependency. With no dependencies, the agent runs from the zip with just `node.exe`: no `npm install` on test PCs. A schema change must update `configProblem`. Phase 7 CI should test the two against each other. |
| **Stop order:** `shutdownUrl`, then `taskkill` **without** `/F` (a close request), then `taskkill /T /F` of the tool and its launcher console. | Node can't send CTRL_BREAK to another console. A close request makes Qt tools run their `lifecycle` shutdown, so the session ends as `aborted` instead of being left `running`. The real test below stopped EV Simulator this way (`method: close`). |
| **Running** = the pid the agent launched is alive, **or** a run file (`{dataRoot}\run\` or `%APPDATA%\Rootline\run\`) whose pid is alive. Run files of dead processes are ignored and removed on stop. | Tools started from Explorer also show as running. A crash leaves no "running" ghost. |
| **`PUT /v1/db` creates the file with `If-Match: *`** only when there is no `db.json`. On an existing file, `*` gets 412. | RFC `*` would match any existing file and bypass the conflict check. |
| **`GET /v1/db`, `/v1/sessions` and the db write** need no free-space margin (`minFreeSpaceMB` = 0). `GET /v1/data-root` and recheck use the configured margin. | A nearly full disk must not hide the records. The margin protects tool sessions, which the tools check themselves. |
| **The data-root pick audit line** goes to the **new** data folder's `audit.log`. | The audit log follows the data root (P3 §3.5). |
| **A damaged `roles.json` gives `viewer`.** | Least privilege: a broken file must not make everyone a tester. |
| **`hostedOrigin` is `null` in `agent/defaults.json`.** | The production URL isn't in the repo. Until it is set, only `localhost:5173` can use the agent, and the agent says so at start. **Owner action:** set it before the release (P8 8.2). Already-created `agent.json` files keep their value, so edit them on PCs set up before that. |
| **`npm run test:agent`** = `node --test "agent/test/*.test.mjs"` | `node --test agent/test` (as P3 writes it) treats the folder as a module on Node 24 and fails. |
| **User-added tools are not launchable yet.** `agent.json` has no allow-list for them. | 04 §4 mentions one. It belongs with Phase 4, which replaces the free-text launcher fields in `seed.ts` with `tools.json` ids. |

### Chrome Local Network Access (P3 §3.2: what we found)

Checked against Chrome's Local Network Access documentation in Dec 2026:

- From Chrome 142, a public `https` page calling `127.0.0.1` triggers a one-time **permission prompt**. This replaces the PNA preflight.
- From Chrome 145, loopback has its own permission, `loopback-network`.
- An insecure `http` top-level page is denied automatically.
- Pages should pass `targetAddressSpace: 'loopback'` to `fetch()`.

What this means for Rootline:

- The hosted portal (`https`) works once the user clicks **Allow**.
- The local portal on `localhost` is already in the loopback address space, so it isn't asked.
- The agent still answers the old PNA preflight header (harmless).
- Phase 4 adds `targetAddressSpace` in `agentClient` and a hint for a blocked prompt.

Sources:
- https://developer.chrome.com/blog/local-network-access
- https://developer.chrome.com/docs/modern-web-guidance/guides/security/local-network-access
- https://groups.google.com/a/chromium.org/g/blink-dev/c/Zl3P6NHhMBw

## Verify results

| Check | Result |
|---|---|
| `npm run test:agent` (42 tests: Host, Origin, preflight, 415, 413, 401, pairing, lockout, rate limit, single-use and expiry, forget, roles, manifest-only launch including `vite.cmd` and paths, a manifest that escapes, `not_installed`, `already_running` with url, 501, the stop order, stale run files, data root get/pick/cancel/inside-program/recheck, `checkDataRoot` failures, sessions newest-first, a damaged index left alone, the db ETag flow, corruption and restore, rolling and daily backups, concurrent PUTs, size limits, loopback bind, busy port, first-run `agent.json`, no LAN access) | pass: **42/42**, 3 runs |
| Real agent, temp config, port 47811: `curl /v1/health` | pass |
| `curl -X POST -H "Origin: https://example.com" …/v1/tools/bluetooth/launch` | 403 (audited `refused_origin`) |
| `curl -X POST -H "Origin: http://localhost:5173" …/launch` with no token | 401 `not_paired` |
| Pairing with the code printed in the agent window; `GET /v1/tools` | pass: all 12 tools `installed: true` |
| **Real launch and stop of EV Simulator** through the agent | pass: running after 3 s (pid from its run file), stop `method: close`, no process left (tool or launcher console), run file removed, `launch` and `stop` audited |
| `npm run dev` with a temp config | pass: "[rootline] agent started", `/v1/health` answers, and the agent is gone when Vite exits |
| A LAN address of this PC → the agent | refused (test) |
| `npx tsc -b`, `npm run lint` (now also covers `agent/**/*.mjs`), `npm run build`, `npm run check:data` | pass |
| The real `%APPDATA%\Rootline` is unchanged by the tests and the live run | pass |

## Needs bench check

- **Launch, stop and status for all 12 tools from `curl` with a paired token** (P3 "Done when"). Only EV Simulator was run for real here; the other launchers start hardware tools. After each stop, check in Task Manager that no `python.exe` is left.
  - Web tools (DLB, OCPP, RMS, EVAC) should stop with `method: shutdown_url`.
  - Thermal Logger is a console tool: expect `kill` (its CSV stays readable, as Phase 2 tested).
  - Load_Sim's restart loop: check that the stop also ends the launcher console, so it doesn't start Load_Sim again.
- **The folder dialog** (`POST /v1/data-root/pick`) on a real desktop. It must come to the front, accept a path with `&` and `é`, and return 204 on Cancel. Tests use a fake picker.
- **`sessions?limit=2`** against a data root that has real Phase 2 sessions in it.
- **Hosted portal:** once `hostedOrigin` is set and Phase 4 is in, check the Chrome/Edge permission prompt.

## Known gaps, left for later phases

- The portal doesn't use the agent yet (Phase 4: `agentClient`, connection chip, Connect/Unpair, records through `/v1/db`).
- The daily update check against `<hosted>/agent/latest.json` (04 §5) and the packaged `node.exe` / SEA build are Phase 7.
- No tray icon. The pairing code and the forget action are in the console window and the portal.

## Done when

- [x] All agent tests pass, and the agent can't be reached from the LAN
- [ ] Launch, stop and status for all 12 tools from `curl` with a paired token: done for EV Simulator; the other 11 **need bench check**
- [x] Data-root pick, recheck and `sessions?limit=2` work (tests, plus a live run on an empty data root); against real Phase 2 folders **needs bench check**
- [x] `/v1/db` passes the ETag, corruption and backup tests
- [x] `04_Local_Agent_Design.md` is updated: §1 (stores records, D3), §4 (the new endpoints), and §4a (roles). Both `docs/review/` and the working copy in `Review/Review/` were updated.
