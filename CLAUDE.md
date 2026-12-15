# Validation Engineering Portal

A centralized work-management portal for a Validation Engineer working on EV chargers. One workspace for validation, production support, field issues, debugging, automation, tools, and a knowledge base.

## The problem this solves

The engineer handles validation, production support, field investigations, debugging, automation, and learning, all at once. The volume of work is not the main problem. The problem is that **no single system connects it**, so the engineer has to hold those connections in memory. This leads to:

- **Lost context** when urgent work interrupts planned work. Nothing records where they stopped.
- **Missed bugs and follow-ups.** Observations from testing, production, or the field never become tracked items.
- **Repeated investigations.** Root causes and workarounds are not stored anywhere reusable.
- **No traceability** from discovery → investigation → fix (firmware version) → retest → regression → closure.
- **Invisible impact of unplanned work** on planned validation commitments.

The portal must answer three questions each morning:

1. What needs me now?
2. What did I leave half-done?
3. What is waiting on someone else?

## Phase 1 scope (current)

Build the **UI/UX foundation** as a real, runnable frontend app with realistic sample data. It is a foundation for a working application, not a throwaway mockup.

**In scope:** navigation, layouts, module hierarchy, reusable components, interaction patterns, and mock data covering EV charger scenarios.

**Out of scope for now:** real database, authentication, sync, live test execution, and tool integrations. The architecture must still anticipate them so the UI won't need a redesign later.

## Tech stack

- React + TypeScript + Vite
- Tailwind CSS
- React Router
- Mock data in `src/data/` as typed TS fixtures
- **Data access goes through a repository/service layer** (e.g. `issuesService.list()`). Components must never import fixtures directly. This lets a real API replace the mocks later.
- Charts: Recharts. Icons: lucide-react.

## Core data model (shared across all modules)

Records are **linked**, not siloed. Key entities:

- **Task** has these fields:
  - title, description
  - category: validation | production | field | debugging | automation | learning
  - priority, status: todo | in_progress | blocked | done
  - planned: boolean
  - due date
  - `resumeNote` (where I stopped)
  - `blockedReason`
  - `waitingOn` (team/person)
  - links
- **Issue / Bug**: one entity for all sources. Fields:
  - `source`: validation | production | field | other
  - product, charger model, HW revision, firmware version
  - repro steps, expected vs actual
  - evidence (logs, screenshots, traces)
  - severity, priority, impact
  - root cause, owner, actions
  - fix version, verification result
  - status: new → investigating → fix_pending → fix_available → verifying → closed / reopened
  - Production and Field views are **filtered lenses on Issues**, plus their own context records.
- **TestPlan / TestSuite / TestCase / TestExecution**
  - Execution result: pass | fail | blocked | not_executed
  - Each execution records firmware + HW config.
  - A failed execution can create a linked Issue.
- **FieldCase**: site, charger details, field conditions, logs collected, observations, investigation steps, suspected cause, resolution, pending actions. Links to Issues.
- **ProductionCase**: failure record, recurrence, corrective action. Links to Issues.
- **KnowledgeEntry**
  - type: RCA | known_issue | troubleshooting | firmware_behavior | procedure | tool_guide | lesson
  - Links to issues, test cases, products, firmware versions.
- **Tool**: name, purpose, usage, links. Plus an automation flag: `documented` vs `integrated/executable`.
- **AutomationScript**: scenarios covered, execution history, results.
- **ActivityEvent**: a timeline entry for every change. This is what makes traceability possible.

Example of the full chain the UI must show: failed test → bug → dev fix in FW v2.4.1 → retest + regression → closed → RCA saved to knowledge base.

## Modules / navigation

1. **Dashboard**
   - "Needs attention now": critical field/production issues, overdue items
   - "Resume where you left off": in-progress tasks with resume notes
   - "Waiting on others"
   - Bugs awaiting verification
   - Upcoming validation deadlines
   - Planned vs unplanned work this week
   - Recent activity
   - Quick tools
2. **My Tasks**: today view, planned/unplanned filter, quick add
3. **Issues**: list + detail with a lifecycle timeline and linked records
4. **Validation**: plans, suites, cases, executions, release summary / sign-off
5. **Production Support**
6. **Field Issues**
7. **Knowledge Base**: searchable, linked
8. **Tools & Utilities**
9. **Test Automation**
10. **Learning & Improvement**

## UX principles

- Show actionable information first. Vanity stats come last.
- Global search plus a quick-create action (task/issue) available from anywhere, e.g. Cmd/Ctrl+K.
- Use consistent status and priority badges everywhere.
- Use consistent page layout across modules: header, filters, list/table, detail drawer or page.
- Every detail page shows **linked records** and an **activity timeline**.
- **Closing an issue prompts the user to create a KnowledgeEntry.**
- **Pausing a task prompts for a one-line resume note.**
- Clean, professional, dense-but-readable engineering UI. Support light and dark mode.
- Design for scale: pagination or virtualization, saved filters.

## Visual theme (Exicom / Harmony Connect style)

- Dark navy top bar (`bg-topbar`) with the white Exicom logo (`public/exicom-logo-white.png`), hamburger toggle, search pill, Quick Create, user menu. Browser-tab icon is `public/spin-logo.png`.
- Light sidebar with plain icons; active item = grey background + teal icon. White content canvas.
- Font: Inter (Google Fonts). Dense type: 13px body, 11px labels, 18px bold page titles.
- Accent: cyan-teal (`accent`, `accent-strong` for text on white). Status tones: danger (critical), major (orange), warning (minor/yellow), success, info.
- Use the shared building blocks in `src/components/ui/`: `KpiCard` (cyan gradient headline metric), `Panel` (bordered widget with title + info icon), `StatTile` (coloured number over label), `SeverityTile` (coloured top rule), `FilterSelect`, `EmptyState`. Colours come only from tokens in `src/index.css`.

## Build order

1. Scaffold the project, layout shell, sidebar nav, routing, theme tokens.
2. Types + mock data + service layer.
3. Dashboard.
4. Issues (list + detail with timeline & links).
5. My Tasks.
6. Validation.
7. Remaining modules.

## Conventions

- `src/components/` holds shared UI.
- `src/features/<module>/` holds module pages.
- `src/types/` holds the data model.
- `src/services/` holds the data access layer.
- `src/data/` holds mock fixtures.
- Keep components small and typed. No `any`.
- Only `src/services/db.ts` imports fixtures. Services are async (`respond()` simulates latency) and every mutation calls `recordActivity()`. Components fetch via TanStack Query hooks (e.g. `features/dashboard/useDashboard.ts`).
- Records are saved by `src/services/storeSync.ts` to one of two backends with the same contract (one JSON document, ETag/If-Match), chosen by `RECORDS_MODE` (`src/config.ts`): **cloud** for the hosted build: `cloudClient` → `/api/v1/db` on the Worker (`worker/`: a Durable Object behind the Cloudflare Access login, roles kept with the records); **agent** for the local portal and `npm run dev`: `agentClient` → `/v1/db` → `{dataRoot}\portal\db.json`. In cloud mode the agent is used for tools only, and is not probed until this browser has paired (`AgentState` `unchecked`). `recordActivity()` checks the write gate (read-only, NOT SAVED, conflict, viewer role: the change is rolled back and `WriteBlockedError` thrown) and then calls `persist()`; storeSync saves 500 ms later. Any new mutation must call `recordActivity()` (or `assertWritable()` + `persist()`) or it won't be saved. Backup/import (merge by default)/erase go through `dataService` (user menu). Browser storage only holds preferences and a read-only cache (`rootline.db.cache.v1`).
- The store starts empty (`src/data/seed.ts`); all records are entered through the UI. If seed data is ever added, use relative dates (`at(dayOffset, hour)` in `src/data/time.ts`) so it never goes stale.
- One exception: the AC charger test library (`public/data/ac-charger-workbook.json`, generated from `AC_EV_Charger_Test_Suites_Complete.xlsx` by `npm run gen:workbook`) is fetched and added once, after the first load from disk (`applyBundledWorkbook()`). It is not in the JS bundle. The `rootline.bundled.acCharger` marker and the "Imported AC_EV_Charger_Test_Suites_Complete.xlsx" activity entry stop it coming back after a delete or erase.
- Excel import/export: `services/testWorkbook.ts` is file ↔ plain data (no store), `services/validationExcelService.ts` does preview, apply and export. Import previews first, matches cases by Case ID within the plan, and never deletes. ExcelJS is lazy-loaded, so never import it statically. `CASE_COLUMNS` and the parsers must stay in step.
- There is no fixed product catalogue: product/model/HW/firmware are free text with suggestions learned from existing records (`productsService.listModels()`).
- Status/priority/severity badges come only from the maps in `src/components/ui/badges.ts`. Record links go through `entityPath()` in `src/lib/entities.ts` (`/<module>/:id`).
- Chart colours use the validated `--chart-*` tokens.
- Detail pages are built from `src/components/records/`: `RecordHeader`, `LinkedRecords`, `ActivityTimeline`, `StatusChange`, `EditableText`, `RecordNotFound`/`DetailSkeleton`. List filters live in the URL via `useUrlParams()` (`src/lib/useUrlParams.ts`).
- The **Launch** button calls `toolsService.launch()` → `agentClient.launch(<tools.json id>)` → the Rootline agent (`agent/`, `127.0.0.1:47800`), the portal's only local API (D1). The agent only starts launchers listed in `Test_Automation/tools.json` (matched by `portalId`), never a path from the browser. Locally the portal has no `/api` routes: `npm run dev` runs the agent in-process (`server/toolLauncher.ts`), a release serves `dist/` with `server/serve.mjs`. Only the hosted Worker answers `/api/v1` (shared records). PCs get the agent from `Rootline-Setup-<version>.exe` (`installer/Rootline.iss`, built by `scripts/build_installer.py`).
- Nothing may depend on this PC: no absolute paths or usernames in source or shipped data. Built-in tools use a `location` relative to the project folder. Tools resolve files from their own folder (`APP_DIR`), and a saved path that no longer exists must fall back quietly. `.bat` launchers rebuild a `node_modules`/`.venv` that doesn't run here. `Package.bat` makes the zip to give to someone. `CURRENT_USER` is the actor on every activity event: the signed-in email (`/api/v1/me`) for shared records, the Windows user from the agent (`/v1/whoami`) for records on a PC; the user menu only changes a display name.
- Only one task can be active (in progress, not paused); switching or pausing always captures a resume note (enforced in `tasksService`).
- Run `npm run build`, `npm run lint` and `npm run check:data` (fixture link integrity) before declaring a step done.
