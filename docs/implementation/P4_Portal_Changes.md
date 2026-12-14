# Phase 4: Portal changes (local and hosted)

**Findings:** B2-004 (steps 1 and 3, UI side), A2-002, A5-001, A5-002 (UI), A5-003 (UI), B9-001, B2-001, B2-002 (client side), B7-002 (version in the UI)
**Goal:** the same built portal works from `http://localhost:5173` and from the hosted URL. It talks only to the agent, keeps records on disk through the agent, shows the last two sessions, and never loses data silently.
**Branch:** `fix/phase-4-portal`

---

## 4.1 Production local server (B2-001, D2)

- `server/serve.mjs`: `node:http` static server for `dist/`, with SPA fallback to `index.html`. It binds `127.0.0.1` and `localhost` on port 5173 (`config.json.ports.portal`). No port hopping: if the port is busy, print the owner process (same method as the agent) and exit 1. Set `Cache-Control: no-cache` on `index.html` and `immutable` on hashed assets. **No `/api` routes** (D1). Standard library only, so the release needs no `node_modules`.
- `vite.config.ts`: `server: { host: 'localhost', port: 5173, strictPort: true }`, and the same under `preview`. `define: { __APP_VERSION__: JSON.stringify(<VERSION file>) }`.
- `Rootline.bat`: if `dist\index.html` exists (release zip): start the agent, then `node server\serve.mjs`. If not (developer clone): print "Developer mode", run `npm ci` (never `npm install`), then `npm run dev`. Keep the Node version check, aligned to ≥22.12 (B1-003).

## 4.2 `src/services/agentClient.ts` (new)

The only module that talks to the agent. It uses `AGENT_URL` from `src/config.ts`.

```ts
export type AgentState =
  | { kind: 'not_running' } | { kind: 'not_paired' } | { kind: 'too_old'; have: string; need: string }
  | { kind: 'blocked'; reason: string }            // CORS/LNA denied, Safari, etc.
  | { kind: 'connected'; host: string; user: string; version: string; dataRootSet: boolean; dataRootOk: boolean };

health(): Promise<AgentState>                       // AbortSignal.timeout(3000); fetch(url, { targetAddressSpace: 'loopback' } as RequestInit) where supported
pairStart(), pairFinish(code), unpair()
tools(), launch(id), stop(id)                       // 10 s timeout
dataRoot(), pickDataRoot(), recheckDataRoot()
sessions(limit = 2)
getDb(): Promise<{ db: Store; etag: string } | 'none'>, putDb(db, etag): Promise<string /* new etag */>, restoreDb(from)
whoami()
```

- The token is stored under `localStorage['rootline.agent.v1']` with try/catch, and sent as `X-Rootline-Token`.
- Map errors to typed classes: `AgentNotRunning` (a network error or timeout), `NotPaired` (401), `Forbidden` (403, with role or origin), `DataRootNotSet` (412 `data_root_not_set`), `DbConflict` (412 `db_conflict`), `AlreadyRunning` (409, with `url`), `AgentTooOld`.
- The minimum version comes from `MIN_AGENT_VERSION`; compare with semver.

## 4.3 Tools page and the hosted-mode fix (B2-004)

`src/services/toolsService.ts:133-151`: delete the relative `/api/tools/launch` call and use `agentClient.launch(tool.id)`. The tool list comes from `agentClient.tools()` merged with the descriptive text the portal already holds. Keep "Usage & details" working with no agent.

`src/features/tools/ToolsPage.tsx`: add a connection chip at the top, and disable Launch with the matching message. These exact strings are what acceptance step 14 checks:

| State | Chip | Launch button / message |
|---|---|---|
| `not_running` | grey "Agent not running" | Disabled: "Rootline agent not running on this PC. Start 'Rootline Agent' (Rootline-Agent.bat in the Rootline folder), then click Retry." with a Retry button |
| `not_paired` | amber "Not connected" | Disabled; a **Connect this PC** button opens the pairing dialog (enter the 6-digit code shown in the agent window) |
| `too_old` | amber "Update needed" | Disabled: "Update the Rootline agent (have vA, need ≥ vB)." plus the download link from `config.ts` |
| `blocked` | red "Browser blocked" | "This browser blocked access to the agent on this PC. Use Chrome, Edge or Firefox and allow 'local network access' when asked." |
| `connected` | green "Connected to <host> · agent vX" | Launch enabled. A running tool shows **Running**, an **Open** button (web tools: opens `url`) and **Stop**. |

- Launch → 409 `already_running`: switch the button to Open. Don't start a second copy (03 step 5).
- Poll `tools()` every 5 s while the page is visible (`document.visibilityState`), and stop polling otherwise.
- **The text "Launching needs the portal running on this PC (Rootline.bat)" must not appear anywhere** (`grep` check in Verify).

## 4.4 Records on disk (A5-001, D3)

`src/services/db.ts`:

1. **Startup:** `health()` → if connected and the data root is set: `getDb()`.
   - Data found → use it, and keep a copy in localStorage as a *cache* under `rootline.db.cache.v1`.
   - `'none'` (first time on this PC) → run the **migration** in step 3.
   - `db_corrupt` → a blocking recovery dialog listing the backups. Restore needs admin. Don't load seed data, and don't write anything.
2. **Not connected** (no agent, or no data root) → **read-only mode**: show the cached copy if there is one, otherwise seed data. A persistent banner reads "Read-only: records are saved on this PC through the Rootline agent. <state message>". Every create, edit or delete is disabled. This replaces the silent quota failure (A5-001b) and seed-overwrite (A5-001c) paths.
3. **Migration from browser storage (one time per origin):** if the disk has no DB and `localStorage['rootline.db.v1']` holds valid records, show "Found N records saved in this browser. Copy them to this PC's Rootline data folder?" → **Copy** does `putDb(records, '*')` (`If-Match: *` creates) and keeps the old key renamed to `rootline.db.v1.migrated-<date>`. **Skip** starts from seed data. If the disk already has a DB and this origin also has local records (for example, the hosted portal used before this fix), offer **Merge**: union by record `id`; on a clash keep the newer `updatedAt`; log each merged ID in the activity log as `imported`.
4. **Saving:** debounce 500 ms → `putDb(db, etag)`. On `DbConflict`: reload from disk, re-apply the pending local change if it touches different records, otherwise show "This record was changed in another tab or window. Reload to see the latest." On any other failure: the **NOT SAVED** banner (B9-001) with the reason and an "Export backup now" button. Further edits are blocked until the save succeeds.
5. Remove the `storage`-event and quota code paths that only existed for localStorage-as-database; keep a `storage` listener for the agent token and the session cache.
6. **Import (UserMenu):** change "replace" to **merge** by default (risk R4). Replace becomes an admin-only option with a confirmation.

## 4.5 Identity and roles (A2-002, local part)

- `CURRENT_USER` comes from `agentClient.whoami().windowsUser`. The display name can be edited and is stored next to it, but `ActivityEvent.actor` is **always** the Windows user. `recordActivity` takes no actor argument.
- Delete the `db.activity.at(-1)?.actor` fallback.
- Not connected → actor = `"unknown (read-only)"`, and no writes happen anyway.
- Hide or disable by role: Erase all, Import (replace), DB restore and the data-folder change need `admin`. Viewers get a read-only UI.
- Test (vitest): a new record's actor equals the whoami user, even when the previous record has a different actor.

## 4.6 Data folder setup and the last two sessions (A4-001, A5-002)

- **First-run gate:** when connected and `dataRootSet === false`, show a blocking dialog: "Set the data folder before running any test." with **Choose folder…** (`pickDataRoot()`). If the user isn't an admin and no root is set, the first pairing user is admin (Phase 3.4), so this case only happens for later non-admins; show "Ask a Rootline admin on this PC to set the data folder."
- `dataRootOk === false` (folder deleted and can't be recreated, drive unplugged) → a red banner with the path and reason, and **Recheck**.
- **Settings page:** shows the data folder and an admin-only **Change…** button. It also shows the agent version, portal version, Windows user and role.
- `src/lib/sessionHistory.ts`: a ring buffer of 2 metadata entries `{id, tool, device, start, status, dir}` stored under `rootline.sessions.v1` (`{schema:1, items:[…]}`), with try/catch; a bad or old schema resets it. It's filled from `agentClient.sessions(2)` on load and every 10 s while visible, and synced across tabs through the `storage` event. It **never** deletes files.
- A "Recent sessions" card on the Test Automation page shows the 2 entries, newest first: tool, device, start time, status, and an **Open folder** button that asks the agent to open it (add `POST /v1/sessions/:id/open` to the agent if you need it; restrict it to folders under the data root).
- Tests (`sessionHistory.test.ts`): push 3 → 2 remain, the oldest is dropped; a corrupt value → reset; a storage event updates the other instance; no file APIs are called.

## 4.7 Version and banners

- The user menu shows `Rootline v<__APP_VERSION__>`, plus the agent version when connected.
- One global `<PersistentBanner>` component (B9-001) is used for: NOT SAVED, read-only, data folder unavailable, and agent too old. Banners stack; none can be dismissed while its condition is true.

---

## Verify

```bat
npm ci && npx tsc -b && npx eslint . && npx vitest run && npx vite build
findstr /s /i /c:"Launching needs the portal running" src\*   → no output
node server\serve.mjs   (with the agent running) → open http://localhost:5173 and http://127.0.0.1:5173: same records
```

Hosted-mode check, before Phase 8: `npx vite build --mode hosted` (with `VITE_DEPLOY_MODE=hosted`), serve `dist` with a plain static server on another port added to `allowedOrigins` for the test, and run 03 steps 14.3–14.7 locally.

Acceptance steps (03): 2.3, 2.4, 3.1–3.2, 4, 5 (launch, Open, no second console), 9, 10, 11.1–11.2, 13.

## Done when

- [ ] The portal never calls relative `/api/*`; everything goes through `agentClient`
- [ ] All five agent states display correctly, and the old misleading message is gone
- [ ] Records survive a port change, `127.0.0.1` vs `localhost`, clearing browser data, and the hosted vs local origin (same PC → same records)
- [ ] Data cannot be lost silently: read-only mode, the NOT SAVED banner and corrupt-file recovery are all tested
- [ ] The actor is always the Windows user; admin-only actions are enforced in both the UI and the agent
- [ ] Only the last 2 sessions are shown, and they come from disk
