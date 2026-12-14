# Phase 4 report

Branch: `fix/phase-4-portal`, stacked on `fix/phase-3-agent` (`20e163e`). Nothing is pushed.

| Commit | What |
|---|---|
| `71093c9` | feat(agent): `POST /v1/sessions/:id/open` opens a session folder [B9-001] |
| `6c0a592` | test(portal): vitest for `agentClient`, `storeSync` and the session history [B7-002] |
| `72c34ed` | feat(portal): records on disk through the agent, with a write gate [B2-004, A2-002, A5-001, A5-002, A5-003, B2-001, B2-002] |
| `d27c87a` | feat(portal): launch and stop tools through the agent [B2-004, A2-002] |
| `5b800ff` | feat(launch): `serve.mjs` release server; `Rootline.bat` release mode [B2-004, B9-001] |

## What exists now

- **`src/services/agentClient.ts`** is the only module that talks to the agent.
  - It reports the five states from P4 §4.2. `not_paired` also carries the host and agent version.
  - It has typed errors: `AgentNotRunning`, `NotPaired`, `Forbidden`, `DataRootNotSet`, `DbConflict`, `AlreadyRunning(url)`, `AgentTooOld`.
  - Every request passes `targetAddressSpace: 'loopback'`. If the browser blocks the request, the state is `blocked` with the Chrome hint.
- **`src/services/storeSync.ts`** holds the records.
  - The store lives in `{dataRoot}\portal\db.json` and is read through the agent. Changes are saved 500 ms later with `If-Match`.
  - A conflict is merged by record when the two sides changed different records. Otherwise a banner asks the user to reload.
  - On first run it offers Copy, Merge or Skip for records already in this browser.
  - A damaged file opens a recovery dialog with restore from backup (admin only).
  - When the tab becomes visible again, it reloads from disk if the file changed.
- **The write gate is `db.assertWritable()`, called from `recordActivity()`.** It refuses a change when any of these is true:
  - the portal is read-only (no agent, not paired, no data folder);
  - the last save failed (NOT SAVED);
  - there is an open conflict;
  - the user is a viewer.

  The change is rolled back and `WriteBlockedError` is thrown, so the toast shows the reason.
- **Identity.** `CURRENT_USER` is the Windows user from `/v1/whoami` and is the actor on every activity event. The user menu only sets a display name. The old `__OS_USER__` and "actor of the last activity" fallbacks are gone.
- **Tools page.**
  - A chip at the top uses the exact P4 §4.3 strings.
  - Launch goes through the agent by `tools.json` id. When a tool is running it shows Running, Open and Stop.
  - A 409 `already_running` turns the button into Open.
  - The tool list refreshes every 5 s, only while the tab is visible.
  - The text "Launching needs the portal running on this PC" is gone; `grep` finds nothing.
- **Banners and dialogs.**
  - Persistent banners for NOT SAVED (Retry save, Export backup now), conflict (Reload), data folder unavailable (Recheck) and read-only (Retry). None can be dismissed while its condition is true.
  - A data-folder gate on first run.
  - The Settings page shows the data folder, an admin-only Change…, the portal and agent versions, the Windows user and the role.
- **Recent sessions** on Test Automation: the last 2, read from disk through the agent and refreshed every 10 s while visible. **Open folder** goes to the new agent endpoint, which only opens folders the agent itself listed under the data root.
- **Import** merges by default. Replace all and Erase are admin only, and the agent enforces the same roles.
- **Release mode.**
  - `server/serve.mjs` serves `dist/` on `localhost:5173` (`strictPort`). It uses only the Node standard library and has no `/api` routes.
  - `Rootline.bat` checks for Node 22.12 or newer and starts or reuses the agent. It then serves `dist/` if there is one; otherwise it runs developer mode (`npm ci` when needed, then Vite).
  - `npm run dev` runs the agent inside Vite. The legacy `/api/tools/launch` endpoint is removed.
- `CLAUDE.md` conventions now describe the agent, storeSync, the write gate and the actor.

## Decisions taken in this phase

| Decision | Why |
|---|---|
| **Changes are refused centrally in `recordActivity()` and rolled back.** Buttons are disabled only where a reason must show up front: Launch, admin actions, and the read-only banner. | Every mutation already goes through `recordActivity()`. One gate can't be forgotten in a new form, whereas disabling every edit control by hand would miss some. |
| **Only built-in tools (`integrated` and in `tools.json`, matched by `portalId`) can be launched.** User-added tools are documentation only. | The agent never runs a path that comes from the browser (D1). An allow-list for user tools in `agent.json` can come later. |
| **The bundled AC workbook is added once, after the first load from disk.** It is not added again if the browser marker exists or if the activity log already has "Imported AC_EV_Charger_Test_Suites_Complete.xlsx". | The records now outlive the browser, so the browser marker alone would bring the workbook back in a new browser or on the hosted origin. |
| **The first save on a PC uses `If-Match: *`.** That works only while there is no `db.json` (Phase 3 rule). | Two tabs starting on an empty PC can't both create the file. The second one gets a conflict and merges. |
| **Merge rule:** union by `id`. On a clash, the newer `updatedAt` wins, or the newer `at` for activity. Each merged record is logged as `imported`. A conflict merges silently only when the two sides changed different records. | This is P4 §4.4 step 3 and 4. The same record changed in two places is never merged automatically. |
| **Display name versus actor:** the display name is stored per browser (`rootline.user`) and shown in the UI. The actor is always the Windows user. | A free-text name could pretend to be someone else in the activity log (A2-002). |
| **`AGENT_DOWNLOAD_URL` comes from `VITE_AGENT_DOWNLOAD_URL` at build time.** When it is empty, no link is shown. | The repo URL isn't committed (no owner- or PC-specific values in source). **Owner action:** set it in the release build. |
| **No separate `--mode hosted` build.** The local and hosted portals are the same `dist/`. `DEPLOY_MODE` stays in `config.ts` but doesn't change how anything behaves. | Both run the same code and use the same agent. The only difference is the Origin, which the agent's allow-list handles. |
| **Changes from other windows are picked up when the tab becomes visible again** (`visibilitychange` → `refreshIfChanged`, which compares ETags). There is no polling. | Records change rarely. A save from a stale tab would be caught by `If-Match` anyway. |
| **vitest added** (`npx vitest run`, node environment). It doesn't use jsdom; storage is a small shim. | P4 asks for unit tests, and the services don't depend on the DOM. |

## Verify results

| Check | Result |
|---|---|
| `npx vitest run`: session history (push 3 → 2, corrupt → reset, storage event, no file APIs); agentClient (5 states, LNA option, error mapping, ETag, versions); storeSync (actor = whoami even after another actor; read-only, viewer, NOT SAVED + Retry, conflict merge versus conflict banner, `If-Match *` create, corrupt → nothing written, migration Copy) | pass: **27/27**, 3 runs |
| `npm run test:agent` (now also covers `sessions/:id/open` and `serve.mjs`) | pass: **44/44** |
| `npx tsc -b`, `npx eslint .`, `npm run build`, `npm run check:data` | pass (the build warns about chunk size, as it did before) |
| `grep` for "Launching needs the portal running" in `src` | no hits |
| `grep` for `/api/` calls in `src` | none: everything goes through `agentClient` |
| `serve.mjs` live, temp config, ports 5183/47813 | `/` and `/issues/ISS-1` → 200 `no-cache`; hashed asset → `immutable`; missing asset → 404; traversal → 404; POST → 405; a second instance → "Port 5183 is used by node.exe (pid …)", exit 1 |
| No local paths or usernames in the diff | pass |

## Needs bench check

- **A full browser pass** of the 03 acceptance steps listed for P4: 2.3, 2.4, 3.1–3.2, 4, 5, 9, 10, 11.1–11.2 and 13. The flows are covered by unit tests, but no real browser was driven here. Check in particular:
  - the pairing dialog;
  - the data-folder gate with the real folder dialog;
  - Copy/Merge for an origin that has old `rootline.db.v1` records;
  - Launch → Running → Open → Stop, with no second console (step 5);
  - the NOT SAVED banner after the data drive is pulled;
  - the same records at `http://localhost:5173` and `http://127.0.0.1:5173`.
- **Hosted mode:** serve `dist/` from a second origin that is added to `allowedOrigins`, then run 03 steps 14.3–14.7. The Chrome/Edge Local Network Access prompt appears only on a real `https` origin, so the final check is in Phase 8.
- **Open folder** with real Phase 2 session folders: Explorer opens the right folder and comes to the front.

## Owner actions

- Set `hostedOrigin` in `agent/defaults.json` (and in the `agent.json` of any PC set up earlier) before the hosted release.
- Set `VITE_AGENT_DOWNLOAD_URL` for the release build, so "Update needed" and the read-only banner show a download link.

## Done when

- [x] The portal never calls relative `/api/*`; everything goes through `agentClient`
- [x] All five agent states display, with the exact strings, and the old misleading message is gone (unit tests; the browser look **needs bench check**)
- [x] Records live in `{dataRoot}\portal\db.json`, so a port change, `127.0.0.1` versus `localhost`, clearing browser data, and hosted versus local all see the same records (by design and by unit test; the real browser **needs bench check**)
- [x] Data can't be lost silently: read-only mode, the NOT SAVED banner and corrupt-file recovery are tested
- [x] The actor is always the Windows user; admin-only actions are enforced in the UI and the agent
- [x] Only the last 2 sessions are shown, and they come from disk
