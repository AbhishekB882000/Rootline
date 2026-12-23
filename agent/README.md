# Rootline Agent

The Rootline Agent is a small program that runs on each test PC. The Rootline portal uses it to:

- launch, stop and show the test tools;
- choose the data folder;
- keep the portal's records;
- list the latest test sessions.

The portal you open from the hosted address and the one `Rootline.bat` starts on this PC both use the same agent. Design: `Review/Review/04_Local_Agent_Design.md`.

## Start it

- **`Rootline.bat`** starts the agent in a minimised window called "Rootline Agent", then the local portal.
- **The hosted portal only:** double-click `agent\Rootline-Agent.bat`, and keep its window open while you use Rootline.
- **Start it when you sign in:** run `agent\Rootline-Agent.bat --install-autostart`. This adds a shortcut to your Startup folder; no admin rights are needed. `--remove-autostart` undoes it.

The agent needs Node.js 22 LTS (22.12 or a later 22.x; newer major versions are not tested). If a `node.exe` sits next to `Rootline-Agent.bat`, the agent uses that one.

## Connect a browser (pairing)

1. In the portal, click **Connect this PC**.
2. The agent window shows a 6-digit code, valid for 2 minutes.
3. Type the code into the portal.

The browser keeps a token, and the agent stores only a hash of it. After 5 wrong codes, pairing is locked for 10 minutes. To unpair, click **Unpair** in the portal, or delete the token from `agent.json`.

**Chrome and Edge** (version 142 and later) ask once whether the hosted portal may "access other apps and services on this device". Click **Allow**, or the portal can't reach the agent. **Safari is not supported**: it blocks an `https` page from calling `http://127.0.0.1`.

## Roles

Roles are set in `%APPDATA%\Rootline\roles.json`:

```json
{ "admins": ["DOMAIN\\user"], "viewers": [] }
```

| Role | Can |
|---|---|
| viewer | see tools, sessions, the data folder and records |
| tester (anyone not listed) | the above, plus launch and stop tools, save records, and recheck the data folder |
| admin | everything, including choosing the data folder and restoring records from a backup |

If `roles.json` doesn't exist, the Windows user who pairs first becomes admin.

**Limitation:** the role belongs to the Windows account that runs the agent. If several people share one Windows login on a test PC, they all get the same role. Give each engineer their own Windows account if roles matter on that PC.

## Files

| File | What |
|---|---|
| `%APPDATA%\Rootline\agent.json` | Created on first run. Holds the bind address (`127.0.0.1` only), `hostedOrigin`, optional `allowedOrigins`, `testAutomationDir`, and the hashes of paired browsers. |
| `%APPDATA%\Rootline\config.json` | Shared with the tools. `dataRoot`, `ports.agent` (default 47800), `ports.portal` (default 5173: the local portal's port, the only one the agent allows for it), `minFreeSpaceMB`. The web tools read `ports.dlb`, `ports.ocpp`, `ports.rms` and `ports.evac`; `ports.ocppWs` and `ports.evacCsmsHttp` are not used (the OCPP test CSMS listens for chargers on 9091, set in its own Settings). |
| `%APPDATA%\Rootline\roles.json` | Roles (see above). |
| `{dataRoot}\portal\db.json` | The portal's records, with `db.json.bak1`–`bak3` and 14 daily `backup-YYYY-MM-DD.json` copies. |
| `{dataRoot}\audit.log` | One JSON line per pairing, launch, stop, data-folder change, restore, refused page and refused role. If no data folder is set, this goes to `%LOCALAPPDATA%\Rootline\agent\audit.log` instead. |

## Network

The agent listens on `127.0.0.1:47800` only, so other PCs can't reach it.

- **Host header:** a request must be addressed to `127.0.0.1` or `localhost`.
- **Allowed pages:** the hosted portal, and the local portal at `http://localhost` and `http://127.0.0.1` on `ports.portal` (5173 unless set; restart the agent after changing it). Any other page gets 403.
- **JSON only:** every change must be sent as JSON.
- **Port:** the agent never moves to another port. If 47800 is busy, it names the program that holds it and stops. To use another port, set `ports.agent` in `config.json` and `VITE_LOCAL_AGENT_URL` in the portal build.

## API (version 1)

`GET /v1/health` and `POST /v1/pair/*` need no token. Every other endpoint needs the `X-Rootline-Token` header.

```
GET  /v1/health                     agent, version, apiVersion, paired, user, host, dataRootSet, dataRootOk
POST /v1/pair/start | finish | forget
GET  /v1/whoami                     windowsUser, displayName, role
GET  /v1/tools                      manifest + installed, running, pid, url
POST /v1/tools/:id/launch           {pid} | 404 unknown_tool / not_installed | 409 already_running {url}
POST /v1/tools/:id/stop             {stopped, method: shutdown_url | close | kill | not_running}
GET  /v1/data-root                  {path, set, ok, reason}
POST /v1/data-root/pick             admin; the Windows folder dialog on this PC; 204 = cancelled
POST /v1/data-root/recheck          recreates a deleted data folder
GET  /v1/sessions?limit=2           newest sessions from sessions_index.json
GET  /v1/db                         records + ETag | 404 no_db | 409 db_corrupt {backups}
PUT  /v1/db                         If-Match: <ETag> (or * for the first save) | 412 db_conflict | 428
POST /v1/db/restore                 admin; {from: "bak1".."bak3" | "backup-YYYY-MM-DD"}
```

Every error has the shape `{error, message, fix}`.

## Tests

```bat
npm run test:agent
```

The tests use temporary folders and fake processes. They never touch `%APPDATA%\Rootline`, and they don't launch real tools.
