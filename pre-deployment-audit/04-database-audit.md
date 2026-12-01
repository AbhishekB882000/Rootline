# 04. Database and data integrity (Phase 4)

## What the "database" is today

| Store | Technology | Where | Shared? |
|---|---|---|---|
| Portal records | One JSON document in browser `localStorage`, key `rootline.db.v1` (`src/services/db.ts:46`) | inside one browser profile | no: per browser, per user |
| Portal preferences | separate `localStorage` keys (01 §6) | same | no |
| Tool settings | JSON files in each tool folder | bench PC | no |
| Tool evidence | logs, CSV, JSON sessions, PDF reports, serial captures (01 §12.2) | bench PC | no |
| OCPP runtime state | memory (stations, frames) plus `csms_data/settings.json` | bench PC | no |

There is no database server, so several of the checklist items don't apply. Each is answered below with why.

## Checklist

| Item | Finding |
|---|---|
| **Connection management and pooling** | Not applicable: no database connections. The equivalent for the tools is open file and serial handles. Leaks there are CODE-012, CODE-021 and CODE-025. |
| **Credentials handling** | The portal has no database credentials. The tools' credential files are SEC-014 (RMS keys inside the project) and the OCPP `id_tags` in `csms_data/settings.json` (excluded from the zip). |
| **Schema, keys, constraints, indexes** | The schema is TypeScript types only (`src/types/*`). Primary keys are generated strings (`prefix-<n>`, `db.ts:220-224`). Foreign keys are `{type,id}` references kept in both directions by application code (`db.ts:263-269`). Nothing enforces uniqueness, non-null fields or referential integrity at runtime (DB-004, DB-009, DB-016). There are no indexes: every query is a linear scan of an array (for example `issuesService.ts:39-46`, `linksService.ts:16-66`). That is fine at today's size; see PERF-002. |
| **Transactions** | None. Services mutate the shared in-memory store step by step, and the whole store is saved on the next tick (`db.ts:150-154`). See DB-006. |
| **Concurrent writes, lost updates** | Two tabs overwrite each other (DB-002). There is no versioning or optimistic locking. Several tool settings writers race (DB-015). |
| **Duplicate and null data** | Human keys (ISS-n, TC-n, TP-n…) are max+1 over the current records, so they are **reused after a delete** (DB-016). There is a per-tab id counter (DB-002). Imported data is not checked for missing fields (DB-004). |
| **Migrations** | None. The key carries "v1", but there is no version field and no upgrade code. Loading shallow-merges over the empty seed (`db.ts:68`) or silently discards the data (DB-003). Nothing can be rolled back. |
| **Backup and restore** | Manual only: Export and Import in the user menu (`UserMenu.tsx:44-67`). Nothing is automatic, restores aren't verified, and an import replaces everything (DB-005). Tool data, including Calibration sessions holding the original gains, exists only on the bench PC. |
| **Database user permissions** | Not applicable. Browser storage belongs to the browser profile, and tool files have the Windows user's permissions. Anyone with access to the profile or the folder can read everything (SEC-014, SEC-025). |
| **Retention and deletion** | No policy anywhere. The activity log grows forever (DB-007), as do the OCPP logs (DB-010) and tool traffic logs (DB-012). Deletion is immediate and permanent, with no soft delete, including signed-off plans (DB-008). |

## Findings

### DB-001: Saving silently stops once browser storage is full

- **Where:**
  - `src/lib/storage.ts:30-36`: `writeStored` swallows every exception ("Ignore: preference simply won't persist");
  - it is used for the whole store by `persist()` (`src/services/db.ts:150-154`) and `replaceStore()` (`:164`).
- **Issue:** `localStorage` holds roughly 5 MB per origin. The exact limit depends on the browser and was not measured. Once the store outgrows it, `setItem` throws `QuotaExceededError`; the error is swallowed and nobody is told.
- **Why it will happen:**
  - The store only grows. Every change adds an activity event (`db.ts:237-243`) and nothing is ever pruned (DB-007).
  - The bundled AC charger test library alone is about a quarter of a megabyte; the generated source is 246,645 bytes.
- **Impact:**
  - Everything entered after the limit exists only in memory, and is lost at the next reload, crash or browser restart.
  - The user sees no difference until the data is gone.
- **Recommended fix:**
  - Short term: catch the quota error in `persist()`, show a blocking warning, and offer "Export backup now". Show the store size against an estimated quota (the user menu already shows the size, `UserMenu.tsx:104`). Move to IndexedDB, which has much larger quotas.
  - Real fix: the server database (ARCH-001).
- **Severity:** Critical (silent data loss). **Evidence:** code path Confirmed; the size at which it triggers is Likely (browser-dependent).

### DB-002: Two open tabs overwrite each other's work

- **Where:**
  - each tab loads its own copy of the store at startup (`db.ts:145`);
  - every change writes the **whole** in-memory store (`db.ts:153`);
  - nothing listens for the `storage` event (searched `src/`, no match);
  - ids come from a per-tab counter (`db.ts:214-224`).
- **Issue:** Last writer wins at the level of the whole store.
- **Example:**
  1. Tab A records a test result.
  2. Tab B, opened earlier, then edits a task.
  3. Tab B's save replaces the store, and tab A's result disappears at the next reload.
- **Also:** both tabs can hand out the same next id. Opening a record in a new tab (middle-click on a link, or the "Open dashboard" link pattern) makes this routine.
- **Impact:** Silent loss of records. It also breaks the "only one active task" rule across tabs.
- **Recommended fix:**
  - Short term: listen for `storage` events and reload or merge; or use a `BroadcastChannel` plus a single-writer lock; or keep a revision counter in the stored document and refuse to save over a newer one.
  - Real fix: the server database with optimistic concurrency, using a `version` or `updatedAt` check on every update.
- **Severity:** Critical (data loss). **Evidence:** Confirmed.

### DB-003: Corrupt or incompatible data is silently replaced by an empty store

- **Where:**
  - `db.ts:62-72`: when the stored JSON doesn't parse, or fails the loose `isStore` check (`:56-60`), `loadStore()` returns the empty seed;
  - `ensureBuiltIns` then adds the eight built-in tools, sets `changedBuiltIns` (`:113-143`), and `persist()` runs immediately (`:156-157`), **saving the empty store over the stored data**.
- **Issue:** There is no schema version and no migration step. Any future release that changes the shape of a collection — for example turning an array into an object, or renaming the key — makes every user's data fail the check and be overwritten at the first load.
- **Impact:** Total, silent loss of a user's data at upgrade time or after any corruption. The bad copy is not kept anywhere for recovery.
- **Recommended fix:**
  - Store a `schemaVersion`.
  - Write explicit migration functions (v1 → v2 …), with tests.
  - On failure, copy the raw value to a quarantine key (for example `rootline.db.v1.corrupt-<date>`) and show a recovery screen, instead of saving over it.
  - With a backend: normal database migrations (see 06).
- **Severity:** High. **Evidence:** Confirmed code path; the trigger depends on future changes (Likely).

### DB-004: One malformed record stops the app loading

- **Where:**
  - `db.ts:56-60`: `isStore` checks only that the known keys are arrays;
  - `db.ts:289-296`: `normalizeLinks()` runs at module load and spreads `r.links` for every record (`[...r.links]`), with no guard;
  - imports pass through the same loose check (`dataService.ts:22-33`).
- **Issue:** A backup file with one record missing `links` throws a TypeError while the module is being evaluated. Such a file could come from an older version, a hand edit or another tool.
- **Impact:** After that import and a reload, the app shows a blank or error page on **every** load. The only way out is clearing site data, which deletes everything (DB-001 and DB-005 then apply).
- **Recommended fix:**
  - Validate imports and stored data with a real schema (for example zod), record by record, with defaults for missing optional fields.
  - Reject the file with a readable error.
  - Wrap startup normalisation in a guard that drops or quarantines bad records.
- **Severity:** High. **Evidence:** Confirmed code path. It was not executed, because no browser was run.

### DB-005: No automatic or off-device backup

- **Where:**
  - backup is manual only (`src/components/layout/UserMenu.tsx:44-53,102-105`: "Export a backup regularly"; `README.md:36`);
  - restore replaces everything after one `window.confirm` (`UserMenu.tsx:55-67`, `dataService.ts:22-33`), with no automatic copy of the current data first;
  - tool data — Calibration sessions with the original gains (`Test_Automation/Calibration/sessions/`), reports, captures — exists only on the bench PC's disk.
- **Impact:** Clearing site data, resetting the browser profile, a "clean up storage" prompt, a new laptop or a disk failure loses everything. A mistaken import loses the current data.
- **Recommended fix:**
  - The server database with scheduled backups and tested restores (09).
  - Until then:
    - make an automatic local export before every import or erase;
    - remind the user when the last export is older than N days;
    - put tool evidence folders on a backed-up location.
- **Severity:** High. **Evidence:** Confirmed.

### DB-006: Multi-step writes are not atomic

- **Where:**
  - services change several records in place before the single save, for example `validationExcelService.ts:179-307` (`applyImport`: plans, suites, cases, questions, runs) and `toolsService.ts:101-116` (`remove`: tool plus links in every collection);
  - an exception midway (for example `findOrThrow` at `validationExcelService.ts:234` on inconsistent data) leaves the earlier mutations in memory;
  - the next successful mutation's `recordActivity()` → `persist()` then saves the half-applied state.
- **Impact:** Partially applied imports, deletes or moves; dangling links.
- **Recommended fix:**
  - Build changes on a copy, then commit, or roll back on error.
  - With a backend, wrap each operation in one database transaction.
- **Severity:** Medium. **Evidence:** Likely (needs an exception path).

### DB-007: The activity log grows without limit, and the audit trail can be erased

- **Where:**
  - every mutation appends an event (`db.ts:237-243`) and nothing prunes them;
  - `eraseAll` (`dataService.ts:41-45`) and `importJson` (`:22-33`) replace the history wholesale;
  - actors are self-asserted (SEC-002).
- **Impact:**
  - It drives DB-001 and PERF-001.
  - There is no tamper-evident history for validation sign-offs, and there is no retention policy at all.
- **Recommended fix:**
  - Server-side, append-only audit table (no update or delete rights for the app role).
  - Archive or summarise old events.
  - Define retention per record type.
- **Severity:** Medium. **Evidence:** Confirmed.

### DB-008: A signed-off release record can be hard-deleted

- **Where:** `validationService.ts:560-587`: "A plan can always be deleted". This includes signed-off and archived plans, with all their suites, cases and recorded runs (`removeScope`). Suites and cases inside signed-off plans are protected (`:573,579`), but the whole plan is not.
- **Impact:** The evidence of what was validated for a release can disappear with one action, and there is no undo.
- **Recommended fix:** Soft delete (an archived or deleted flag with restore), a lead or admin role for deleting signed-off plans, and keeping executions immutable.
- **Severity:** Medium. **Evidence:** Confirmed.

### DB-009: Referential integrity exists only in application code

- **Where:**
  - links are kept both ways by convention (`db.ts:263-269`, `linksService.ts:77-100`);
  - `issuesService.update` can replace `links` without backlinks (`issuesService.ts:78-83`);
  - `scripts/check-fixtures.ts:15-22` checks only the empty seed and the bundled workbook, never users' data.
- **Impact:** One-sided or dangling links accumulate; the UI drops dangling ones when it renders them (`linksService.ts:72-74`).
- **Recommended fix:** Foreign keys and join tables in the server database. Until then, a "check my data" action that runs the integrity check against the live store.
- **Severity:** Low. **Evidence:** Likely.

### DB-010: OCPP logs grow forever

- **Where:** `Test_Automation/OCPP/csms/state.py:309-320` (one file per charger per day, every frame in full) and `:340-362` (a network log of every TCP event). Each write opens and closes the file synchronously on the event-loop thread. Only `csms.log` rotates (`csms/__main__.py:48-50`).
- **Impact:** Any client, or a port scanner, can fill the disk, which then breaks the CSMS and the PC. File I/O slows every charger session.
- **Recommended fix:** A rotating, size-capped writer on its own thread; a retention period; redaction (SEC-012).
- **Severity:** High. **Evidence:** Confirmed code; impact Likely.

### DB-011: OCPP `settings.json` durability

- **Where:** `Test_Automation/OCPP/csms/state.py:134-171`.
  - The write uses a temp file and replace, but with no `fsync`, and the temp name is fixed and shared.
  - A save failure is only logged, so memory and disk drift apart.
  - A damaged file silently falls back to defaults (`:150-153`), which resets `next_transaction_id` to 1 (`:136`) and reuses OCPP 1.6 transaction ids.
  - A counter above 2³¹−1 also resets (`:159`).
- **Impact:** Duplicate transaction ids in test evidence after a crash or power loss.
- **Recommended fix:** `fsync` before replace, unique temp names, a backup copy, an alert on corruption, and the counter derived from the logs or kept in a database.
- **Severity:** Medium. **Evidence:** Confirmed code; impact Likely on power loss.

### DB-012: Tool session and traffic logs don't rotate

- **Where:**
  - RMS MQTTX `--file-write` (`RMS/mqtt_session.py:302-303`);
  - DLB DataLogger (`DLB/logger.py:32-59,95-105`);
  - Serial `.log` and `.raw` captures (`Serial/serial_dbg/capture.py:40-77`);
  - Bluetooth brownout trace files (`ble_ate/brownout/runner.py:519-535`).
- **Good example to copy:** Load_Sim already caps its logs and guards free space (`Load_Sim/logfile.py:28-33`).
- **Impact:** Long runs fill the disk, and the evidence files become too large to open.
- **Recommended fix:** Size or time rotation and a free-space check, as Load_Sim does.
- **Severity:** Medium. **Evidence:** Confirmed.

### DB-013: The Calibration audit trail misses in-flight and unconfirmed gain writes

- **Where:**
  - a gain write is recorded only after a matching read-back (`Calibration/calibration/engine.py:591-612`);
  - Stop cancels at once (`ui/window.py:812-816` → `Bluetooth/ble_ate/command_function/service.py:198-202`), although the tooltip says "after the frame in flight" (`window.py:436`);
  - a SET error, timeout or read-back mismatch aborts without recording the attempt and without re-reading the gain.
- **Impact:** The session file can claim a gain that isn't what the charger holds. "Restore originals" still works, because the originals are saved first.
- **Recommended fix:** Record each write before sending it; re-read and record the actual gain on stop or abort; optionally restore the originals automatically on abort.
- **Severity:** Medium. **Evidence:** Confirmed.

### DB-014: Calibration keeps writing gains when the session file can't be saved

- **Where:** `Calibration/calibration/ui/window.py:895-902`: an `OSError` when saving the session, which holds the **original gains**, is only logged, and the engine carries on.
- **Impact:** If the disk is full or the folder is read-only (ARCH-006), the charger is modified with no record of its original gains, so "Restore originals" is impossible.
- **Recommended fix:** Abort before the first SET if the session can't be saved, and stop the run on any later save failure.
- **Severity:** Medium. **Evidence:** Confirmed.

### DB-015: Settings files have races and non-atomic writes

| Tool | Where | Problem |
|---|---|---|
| DLB | `settings_manager.py:90-93`; `monitor_session.py:203-204,324-325,350-351` | `save()` has no lock and a fixed `.tmp` name; `update()` mutates the dict while it is being serialised |
| RMS | `config_store.py:185-188` | read-modify-write outside the lock |
| Serial | `serial_dbg/settings.py:39-44` | non-atomic write; a corrupted file silently resets to defaults (`:30-32`) |
| Load_Sim | `load_sim.py:90-95` | fixed `.tmp` name; saved after the hardware action and not guarded (a failed save reports an error while the module is running) |
| Energy Meter | `energy_meter/app.py:33-39` | one shared `.tmp` used from several threads |

- **Impact:** Occasional lost settings, or a reset to defaults after a crash.
- **Recommended fix:** One shared settings writer: lock, unique temp name, `fsync`, replace, and keep the last good copy.
- **Severity:** Low. **Evidence:** Confirmed code; effect Likely.

### DB-016: Human-readable keys are reused after a delete

- **Where:**
  - `db.ts:227-230` (`nextKey`: max+1 over the **current** records);
  - `validationService.ts:198-202` (`nextCaseKey`: max+1 within the suite);
  - Excel import matches cases by key within the plan (`validationExcelService.ts:113,125`).
- **Issue:** Delete the highest-numbered case (or plan), create a new one, and it gets the same key.
- **Impact:** An older exported workbook re-imported later updates the **new** case with the old case's content and results. Activity text that mentions the key becomes ambiguous.
- **Recommended fix:** Keep a per-collection high-water mark that never decreases (persisted), or use a database sequence.
- **Severity:** Low. **Evidence:** Confirmed.

## How data can be lost or corrupted

1. **The storage quota is reached.** Saving silently stops, and everything since is lost at the next reload (DB-001).
2. **Two tabs are open.** The later save erases the other tab's changes (DB-002).
3. **A new release changes the stored shape, or the stored value is damaged.** The app silently writes an empty store over it (DB-003).
4. **A backup with one malformed record is imported.** The app won't start again until site data is cleared, which deletes everything (DB-004).
5. **Browser data is cleared, or the profile, PC or disk is replaced.** No other copy exists unless the user exported one (DB-005).
6. **The wrong file is imported.** Current data is replaced with no automatic safety copy (DB-005).
7. **An exception happens part-way through an import or delete.** The half-done state is saved (DB-006).
8. **Someone deletes a signed-off plan, or erases or imports over the history.** The validation evidence is gone for good (DB-007, DB-008).
9. **A record is deleted and its key is reused.** A re-import overwrites the wrong case (DB-016).
10. **Tool evidence files fill the disk.** The OCPP logs (DB-010) or traffic logs (DB-012) fill it, so the tools and the PC fail mid-test.
11. **Calibration aborts or can't save its session.** The charger's real gains differ from the record, or the originals were never saved (DB-013, DB-014).
12. **OCPP settings are damaged after a power loss.** Transaction ids restart at 1 (DB-011).
13. **Settings write races or crashes.** Tools reset to defaults (DB-015).

## Recommended target data design

Sized to the project:
- **Database:** one PostgreSQL instance (or SQLite only for a single-node pilot), with tables matching `src/types/*`:
  - foreign keys for the parent/child chains (plan → suite → case → execution);
  - one `links` join table `(from_type, from_id, to_type, to_id)` with a unique constraint;
  - an append-only `activity` table;
  - `version` columns for optimistic locking;
  - unique `(collection, key)` sequences;
  - `NOT NULL` on required fields.
- **Indexes:** on the filters the services use: `issues(status, severity, source, updated_at)`, `tasks(status, due_date)`, `test_cases(suite_id)`, `test_executions(case_id, plan_id, executed_at)`, and `links(to_type, to_id)`.
- **Migrations:** versioned and run once per deploy, with a backup taken first (06).
- **Backups:** nightly full plus point-in-time recovery, and a monthly restore test (09).
- **Moving existing users:** import each user's JSON export through the same validation as DB-004.
