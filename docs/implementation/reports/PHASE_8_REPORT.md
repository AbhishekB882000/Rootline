# Phase 8 report

Branch: `fix/phase-8-docs`, stacked on `fix/phase-7-ci` (`bf80b0c`). Nothing is pushed, no tag exists, and nothing was done on GitHub or Cloudflare.

Phase 8 is mostly the owner's. The coding agent's part is 8.6 (document updates) and 8.7 (release notes), and both are done. Everything else in Phase 8 needs the owner's GitHub and Cloudflare accounts, a clean PC, a second tester or bench hardware. It is listed below as owner actions, in order.

| Commit | What |
|---|---|
| `33f9459` | docs: review docs match the implementation; README, INSTALL, RUNBOOK, v1.0.0 notes [B2-004, A2-002] |
| (this) | docs: Phase 8 report |

## What was done (8.6, 8.7)

| File | Change |
|---|---|
| `docs/review/02_Correction_Plan.md` | A "Changed by implementation" note explains decisions D1–D3: the agent is the only local API, `serve.mjs` serves `dist/` only, and records live on disk through the agent. 50 boxes are ticked, each with the phase that did it. Five stay open, each saying why (see Known gaps). |
| `docs/review/03_Fresh_Machine_Acceptance_Test.md` | Step 1 now checks the SHA256 against `SHA256SUMS.txt` and runs `scripts/check_release_content.py --zip`. Step 2 expects the bundled Node with no npm. Step 9 updates: the port-5173 message is now `serve.mjs`'s ("Port 5173 is used by <process> (pid N)"), records come through the agent (its port is checked at 14.7), and the recovery dialog lists the backups. Step 12.3 now checks `POST /v1/tools/bluetooth/launch` without a token (401 `not_paired`) and that `/api/tools/launch` is gone. Step 14 uses the exact strings ("Rootline agent not running on this PC. Start 'Rootline Agent'…", "Connected to <PC> · agent vX.Y.Z") and the real audit-log location. |
| `docs/review/04_Local_Agent_Design.md` | §5: one CI-built zip with portable Node, no separate agent zip and no SEA. `testAutomationDir` defaults to `..\Test_Automation`. `latest.json` is published, but the agent's update check is not built. §4 gains `POST /v1/sessions/:id/open`, the one route the table was missing (checked against the route list in `agent/agent.mjs`). §1, §4 and §4a (roles) already matched the code, from Phase 3. |
| `README.md` | Adds an architecture diagram (browser → agent → tools → data folder), requirements (Node bundled, Safari unsupported), Install, Run it (agent, hosted pairing), Roles, Data folder, a Troubleshooting table and Releases. Fixed `Test_Automation<TAB>ools.json`, a stray tab. The generated tool table is untouched. |
| `docs/INSTALL.md` | The 8.5 seven-step checklist for engineers, plus "Check it works" and "Updating". |
| `docs/RUNBOOK.md` | The 8.8 rollback table and the 8.9 weekly `audit.log` review: what each of `refused_origin`, `pair_fail`, `data_root_recreated`, `db_conflict` and `role_denied` means, and what to do. |
| `docs/releases/v1.0.0.md` | 8.7: what changes for engineers, what they must do, known limitations, and the closed finding IDs by phase (from `CHANGELOG.md`). |

`docs/review/*` and the working copies in the gitignored `Review/Review/` are identical.

## Corrections made while checking the docs against the code

- The 8.8 rollback text says an admin restores records "from Settings". In the code, Restore exists only in the recovery dialog, shown when `db.json` can't be read (`StoreDialogs.tsx`). The RUNBOOK says that and describes the manual way to go back while `db.json` is still readable.
- 8.8 says to "re-run `release.yml`" for the previous tag. The workflow has no manual trigger, so the RUNBOOK says to re-run the old run's `deploy-hosted` job instead. That works while the run's artifacts are kept (the GitHub default is 90 days).
- The README doesn't suggest changing the agent's port: the portal always calls `127.0.0.1:47800` (`src/config.ts`).

## Verify results (on this PC)

- `npm run check:readme`: up to date. `npm run lint`: pass.
- Every UI string quoted in 03, the README, INSTALL and the release notes was taken from the source: `serve.mjs`, `StoreDialogs.tsx`, `agentState.ts`, `PersistentBanners.tsx`, `RecentSessions.tsx`.
- Every audit action named in the RUNBOOK is written by the agent (`agent/lib/audit.mjs` and its callers).
- No local user paths or usernames in the changed files. The only drive letters are generic examples, like `D:\RootlineData`.

## Owner actions, in order

**Before the release candidate (8.1)**

1. Merge phases 0–8 to `main` in order, and make sure CI is green there.
2. Write `docs/implementation/WAIVERS.md`. List any BLOCKER or MAJOR not closed, with a reason, your name and a date. As far as this work knows, none is open; the open NITs don't need a waiver.
3. Get the RMS owner to confirm the client key was re-issued (B5-001), and install the new certificate under `%APPDATA%\Rootline\certs\` on the bench PCs that use RMS.
4. Set `hostedOrigin` in `agent/defaults.json` to the hosted portal's https origin. Until then it is `null`, and only the local portal can connect to the agent.

**GitHub and Cloudflare settings (from the Phase 7 report)**

5. Branch protection on `main`, with the required checks named in `CONTRIBUTING.md`.
6. Create the `production` environment with a required reviewer. Add the Cloudflare secrets (`CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`) to it.
7. Add `GITLEAKS_LICENSE` if the repository belongs to an organisation.
8. Turn off Cloudflare's own Git auto-deploys, so the only deploy is the approved one from `release.yml`.

**8.2 Login on the hosted portal**

9. Put Cloudflare Access in front of the `rootline` Worker, with a company-email policy and a 24 h session. Then check that a login is asked for and an outside email is refused. `agent/latest.json` will also be behind the login; the README already says so.

**8.3 Release candidate**

10. Tag `v1.0.0-rc.1` (`VERSION` and `CHANGELOG.md` already say `1.0.0-rc.1`). The draft GitHub Release appears; approve the production deploy.
11. A tester who is not the author runs all of `03_Fresh_Machine_Acceptance_Test.md` on a clean PC. Commit the signed results as `docs/review/03_Results_v1.0.0.md`. Each failure gets a `release-blocker` issue, a fix, and a new `rc.N`.
12. Do the bench checks in the "Needs bench check" sections of the Phase 0–6 reports: RMS power-plan restore after a kill, settings migration on a real PC, real Phase 2 session folders in the agent, the portal's look in a real browser, and the bench network checks from Phase 5. Record each result.

**8.4 Final release**

13. Change `VERSION` to `1.0.0`. Rename the CHANGELOG heading to `## [1.0.0] - <date>`. Set the date in `docs/releases/v1.0.0.md` if you want one. Then merge and tag `v1.0.0`, approve the deploy, publish the release, and do the smoke test from a second PC.

**8.5 and 8.9 Rollout**

14. Send `docs/INSTALL.md` to two or three engineers for a pilot week, then to everyone.
15. Run the weekly `audit.log` review in `docs/RUNBOOK.md` for the first month.

## Known gaps

The open boxes in 02, and why each is open:

- **B5-001 (the RMS owner's report):** owner action 3.
- **B2-004 step 3 and A2-002 (the hosted login):** owner action 9.
- **The 03 run:** owner action 11.
- **NITs:** only those listed in the Phase 6 report were done.
- **R4 and R10 design documents:** next release.

The agent's daily update check of `latest.json` is not built. "Update needed" in the portal is the update path, and the release notes say so.

## Done when (8.6 and 8.7 only)

- [x] Docs 02, 03, 04, the README, INSTALL, RUNBOOK and the release notes are updated.
- [ ] The rest of Phase 8's "Done when": owner actions above.
