# 05. Performance and scalability (Phase 5)

> **Everything about user counts in this report is an estimate from reading the code.** No load test, profiling or browser measurement was done. Nothing here claims that any user level is supported.

## Hot paths

### Portal (all in the user's browser; there is no server work)

| Path | What happens | Cost grows with |
|---|---|---|
| **Every change** (create, update, status, link) | The service mutates the in-memory store, then `recordActivity()` appends an event and calls `persist()`. On the next tick, `JSON.stringify` serialises the **whole store** and `localStorage.setItem` writes it (`src/services/db.ts:150-154,237-243`) | total store size, including the activity log (PERF-001) |
| **Every query** | Filter and sort over arrays, then `respond()` deep-clones the result (`structuredClone`) after an **artificial 80 ms delay** (`db.ts:193-198`) | result size; a fixed 80 ms per call (PERF-003) |
| **Start-up** | Parse the stored JSON, add the built-in tools, then: <br>• a regex scan of the whole serialised store for the highest id (`db.ts:214-218`); <br>• backlink normalisation, where every link does a linear lookup in its collection (`db.ts:246-261,289-296`). <br>The first import of the bundled AC workbook also runs once (`validationExcelService.ts:346-347`) | records × links × collection size (PERF-002) |
| **Dashboard** | Several full scans of issues, tasks, executions and activity (`src/services/dashboardService.ts`) | record count (fine at today's scale) |
| **Global search** | A linear `includes` over nine collections, top 12 (`src/services/searchService.ts:9-29`) | record count |
| **Excel import and export** | ExcelJS (929 kB, lazy-loaded) parses or writes the whole workbook on the main thread (`src/services/testWorkbook.ts:47,263`) | workbook size. There is no file-size limit, so a huge file freezes the tab |

### Tools

The ones that matter:
- **OCPP:** each frame is parsed twice, schema-validated on a worker thread and written synchronously to disk (SEC-011, DB-010). The operator page polls 4 times a second (PERF-006).
- **RMS:** one thread per WebSocket viewer, and one Node process per publish (PERF-008).
- **Bluetooth Brownout:** the whole state is copied on every progress tick (PERF-009).
- **Load_Sim:** the PDF summary loads every CSV row (PERF-010).
- **Calibration:** the whole session JSON is rewritten on the GUI thread for each log line (PERF-011).

## Payload sizes (production build made for this audit)

The build output went to a scratch folder; the project `dist/` is untouched.

| Asset | Raw | Gzip | Loaded |
|---|---|---|---|
| `index-*.js` (React, router, shell) | 252 kB | 79 kB | always |
| `PageHeader-*.js` (shared chunk; it contains the store module, which statically imports the 246 kB AC workbook, `db.ts:22`) | 363 kB | 89 kB | first page |
| `index-*.css` | 41 kB | 8.5 kB | always |
| `BarChart-*.js` (Recharts) | 356 kB | 103 kB | dashboard and chart pages |
| `exceljs.min-*.js` | 929 kB | 256 kB | only on Excel import or export |
| Module pages | 3–67 kB each | 1–15 kB | on navigation |
| Google Fonts CSS and Inter fonts | external | — | always (render-blocking stylesheet, `index.html:10`) |

**First visit to the dashboard:** about 280 kB gzip of JavaScript and CSS, plus the fonts. That is acceptable for an internal tool. Vite warned that a chunk is over 500 kB (exceljs), but that chunk is lazy-loaded, so it doesn't affect first load.

## Findings

### PERF-001: The whole store is serialised on every change

- **Where:** `src/services/db.ts:150-154` (`persist`), called from every mutation through `recordActivity` (`:237-243`).
- **Issue:** Each change costs O(store size) in `JSON.stringify` plus a synchronous `localStorage.setItem` on the main thread. The store only grows (DB-007).
- **Impact:** UI pauses that grow over months of use. A multi-megabyte store means a noticeable pause on every click that saves (estimate).
- **Recommended fix:**
  - Short term: debounce for longer, prune or archive activity, and move to IndexedDB with per-record writes.
  - Real fix: per-record API calls to a backend (ARCH-001).
- **Severity:** Medium. **Evidence:** Confirmed code; the size at which it hurts is an estimate.

### PERF-002: Start-up work grows faster than the data

- **Where:**
  - `db.ts:214-218`: a regex over the whole serialised store;
  - `db.ts:289-296`: backlink normalisation over every link, each one doing a linear `find` in `findRecord` (`:246-261`);
  - `linksService.describe` does the same per rendered link (`src/services/linksService.ts:16-66`). This is the in-memory equivalent of an N+1 query.
- **Impact:** Slower starts and slower detail pages as records and links grow.
- **Recommended fix:** Build `Map<id, record>` indexes once; let the server resolve links in one query (a join).
- **Severity:** Medium. **Evidence:** Confirmed.

### PERF-003: `respond()` adds 80 ms of fake latency and a deep clone to every call

- **Where:** `src/services/db.ts:193-198` (`LATENCY_MS = 80`, `structuredClone`).
- **Impact:** Every query and mutation waits an extra 80 ms in production. Large lists are copied in full.
- **Recommended fix:** Turn the simulated latency off in production builds (`import.meta.env.DEV`). It goes away anyway once a real API exists.
- **Severity:** Low. **Evidence:** Confirmed.

### PERF-004: Bundle composition

- **Where:**
  - `db.ts:22` statically imports the 246 kB generated workbook, so every visitor downloads it on every first load, although it is used only once per browser (`db.ts:170-174`);
  - Recharts is 103 kB gzip;
  - Google Fonts is a render-blocking third-party stylesheet (`index.html:8-10`).
- **Recommended fix:**
  - Load the workbook with a dynamic `import()` inside `takeBundledWorkbook`, or serve it as a static JSON file.
  - Self-host the font with `font-display: swap`.
  - Keep Recharts lazy, as it already is per page.
- **Severity:** Low. **Evidence:** Confirmed.

### PERF-005: OCPP keeps too much message history in memory

- **Where:** `Test_Automation/OCPP/csms/state.py:23-25`: up to 256 stations × 5000 frames × 64 KiB, about 80 GB in theory. Frames of disconnected stations stay until "Forget" is clicked (`:251-274`).
- **Impact:** Under abuse or long multi-charger runs, memory exhaustion (out-of-memory, or the PC swapping).
- **Recommended fix:** A global memory budget, much smaller per-station limits, evicting disconnected stations, and paging history from disk.
- **Severity:** Medium (High if exposed). **Evidence:** Confirmed caps; out-of-memory Likely.

### PERF-006: OCPP screen polling

- **Where:**
  - each open tab polls 4 times a second (`OCPP/csms/static/app.js:5,77-91,1079`);
  - every overview call does a hostname lookup (`csms/web.py:20-29,65`);
  - `station()` deep-copies the station under the global lock (`csms/state.py:545-547`), which competes with the charger loop.
- **Impact:** CPU use and lock contention grow with each operator tab.
- **Recommended fix:** Push updates (WebSocket or Server-Sent Events), cache the address list, and copy outside the lock.
- **Severity:** Low. **Evidence:** Confirmed.

### PERF-007: RMS memory grows without limit

- **Where:**
  - `ConnectionVerification.reports` is never trimmed (`RMS/automation/runner.py:245,580`); each report holds up to 2000 payloads plus the field map (`:552-575`);
  - `test_run_count` has no maximum (`RMS/config_store.py:35-47`);
  - Brownout `events` is never trimmed and is deep-copied and broadcast on every event (`runner.py:612-625`).
- **Impact:** Long or repeated automations slow down and eventually exhaust memory.
- **Recommended fix:** Cap these lists or write them to disk, and broadcast only what changed.
- **Severity:** Medium. **Evidence:** Confirmed.

### PERF-008: RMS uses one thread per viewer and one process per publish

- **Where:**
  - each WebSocket client holds a thread in a blocking loop (`RMS/app.py:123-134`) with a 5000-message queue (`mqtt_session.py:135-145`), and every message is re-serialised per client;
  - every publish starts a Node (MQTTX) process (`mqtt_session.py:503-511`);
  - every page polls `/api/status` once a second (`RMS/static/js/main.js:165`).
- **Impact:** Fine for one engineer; it doesn't scale to a shared deployment.
- **Recommended fix:** An async server and a persistent MQTT client library (for example paho-mqtt) instead of the CLI.
- **Severity:** Medium (only if the tool were shared). **Evidence:** Confirmed.

### PERF-009: Bluetooth Brownout state grows over long runs

- **Where:**
  - the event list is unbounded and copied by `report()` on every progress tick (`Bluetooth/ble_ate/brownout/runner.py:117-118,191-208,512-517`);
  - the event table's rows are unbounded and use `ResizeToContents` (`brownout_dialog.py:384,580-602`);
  - a run can be up to 10,000 cycles (`brownout_dialog.py:273`).
- **Impact:** The GUI slows down, and memory grows during multi-day runs.
- **Recommended fix:** A ring buffer for the UI, the full log on disk, and fixed column widths.
- **Severity:** Medium. **Evidence:** Confirmed.

### PERF-010: Load_Sim PDF summaries load every CSV row into memory

- **Where:**
  - `Load_Sim/pdf_report.py:64-73,121-130,163-168`; runs are designed for about 860k rows (`datafiles.py:4-6`);
  - the PDF is built synchronously inside the bridge call (`recorder.py:48-58`).
- **Impact:** The UI stalls and memory spikes at the end of a long run.
- **Recommended fix:** Aggregate and downsample while recording, and build the PDF on a worker thread.
- **Severity:** Medium. **Evidence:** Confirmed.

### PERF-011: Log and session write volume

- **Where:**
  - per-packet OTA traces at DEBUG (`Bluetooth/ble_ate/config.py:111`, `app.py:24,34-35`, `ble_controller.py:558-560`) push everything else out of the 2 MB × 3 log;
  - brownout trace files have no size cap (`brownout/runner.py:519-535`);
  - Calibration rewrites the whole session JSON on the GUI thread for each log line (`Calibration/calibration/ui/window.py:892-902`, `engine.py:225-231`).
- **Recommended fix:** A separate trace logger with its own rotation; save sessions on state changes only, or debounced and off the GUI thread.
- **Severity:** Low. **Evidence:** Confirmed.

## Other checklist items

- **File upload handling:**
  - The portal parses imports in the browser with no size limit (`UserMenu.tsx:55-61`, `src/features/validation/hooks.ts:94`). A very large or malicious workbook freezes only that user's tab.
  - A future backend upload endpoint needs size limits and streaming.
- **Background work:**
  - The portal has none, apart from the save debounce.
  - The tools use threads, QTimers and asyncio loops (01 §12).
- **Caching:**
  - TanStack Query caches for 30 s with no refetch on focus (`src/main.tsx:9-11`). In a multi-user setup that means up to 30 s of stale data; lower it or push updates.
  - Hashed assets can be cached forever; `index.html` must not be (06).
  - Once a backend exists, the dashboard's aggregates are the natural candidate for caching.
- **Connection and session limits:**
  - The portal has no sessions today.
  - The tools keep **all state in process memory**: OCPP stations and frames, the RMS session and automations, the DLB session.
  - None of them can run as more than one instance, and a restart loses their state.
  - A future portal backend must keep sessions in the database or Redis, never in memory, if it is to run more than one instance.

## Concurrent users: estimates from code analysis only

Three ways the system could be put online:
- **A.** The current SPA on static hosting, unchanged.
- **B.** The recommended target: the SPA plus one API service and PostgreSQL (after ARCH-001 and SEC-002).
- **C.** The OCPP CSMS shared by operators **as built**.

The Vite dev or preview server is not considered a hosting option (SEC-001).

| Users | A. Static SPA as-is | B. SPA + one API + PostgreSQL (target) | C. OCPP CSMS shared as-is |
|---|---|---|---|
| **5** | **First bottleneck:** none on the server (static files). **What fails:** not performance. Each user has an isolated, empty portal; data loss risks DB-001/002/005. **Change needed:** the backend (ARCH-001) | **First bottleneck:** none expected on one small VM (2 vCPU / 4 GB). **What fails:** nothing expected. **Change needed:** baseline monitoring (09) | **First bottleneck:** shared state; every operator sees and drives every charger. **What fails:** confusion and conflicting commands; no audit. **Change needed:** authentication and roles (SEC-010), command locking (CODE-005) |
| **25** | Same as 5. Static serving is not a constraint | **First bottleneck:** dashboard aggregations (full scans) and unindexed queries. **What fails:** slow dashboard if queries copy today's "load everything" pattern. **Change needed:** indexes (04), server-side pagination, aggregate queries | **First bottleneck:** about 100 polls a second (4 per tab) against the Werkzeug dev server, with a global lock and deep copies (PERF-006). **What fails:** a sluggish screen; command threads pile up (CODE-005). **Change needed:** push updates and a production server (SEC-017) |
| **50** | Same | **First bottleneck:** database connections (one pool per instance) and long-running imports. **What fails:** request queueing during big Excel imports. **Change needed:** a connection pool sized to the database, imports as background jobs | **First bottleneck:** lock contention plus memory from frame history (PERF-005). **What fails:** timeouts and dropped chargers. **Change needed:** redesign (ARCH-004) |
| **100** | Same | **First bottleneck:** single-instance CPU at peak. **What fails:** latency spikes. **Change needed:** a second app instance behind the reverse proxy, which requires stateless sessions (DB/Redis); response compression; HTTP caching | Not viable as built |
| **500** | Same. A CDN is optional | **First bottleneck:** database writes from activity events, and live-update fan-out. **What fails:** write contention, notification lag. **Change needed:** PgBouncer, read caching for dashboards, WebSocket or SSE for live updates, an archive and retention policy for activity (DB-007), load testing before launch | Not viable as built |

**Load testing is required before claiming any of these numbers** (08: performance, load and stress gaps).
