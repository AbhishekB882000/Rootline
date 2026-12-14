# Phase 8: Deploy, accept, roll out

**Covers:** turning on Cloudflare Access (A2-002, B2-004 step 3, D8), the release sign-off, `03_Fresh_Machine_Acceptance_Test.md` steps 1–14, rollback, and updating the review documents.
**Who:** mostly the project owner, plus one tester who is **not** the author. The coding agent does only 8.6 (document updates) and 8.7 (the release notes).

---

## 8.1 Before you start

- [ ] Phases 0–7 merged; CI green on `main`
- [ ] Every BLOCKER and MAJOR closed, or listed in `docs/implementation/WAIVERS.md` with a reason, the owner's name and a date
- [ ] The RMS key re-issue (Phase 0) is confirmed by the RMS owner, and the new certificate is installed through `%APPDATA%\Rootline\certs\` on the bench PCs that need it
- [ ] The tag `v1.0.0-rc.1` built successfully (Phase 7)

## 8.2 Put a login in front of the hosted portal (D8)

Do this **before** the production deploy is approved. Pick one option:

**Option A: protect the existing `*.workers.dev` URL**
1. Cloudflare dashboard → Workers & Pages → `rootline` → Settings → Domains & Routes → enable **Cloudflare Access** for the `workers.dev` route.
2. Zero Trust → Access → Applications → the application that was created → Policies: **Allow** → Include → *Emails ending in* `@<company domain>` (or a list of engineers' emails). Add a second rule for any contractors, by exact email.
3. Session duration: 24 h.

**Option B (better long-term): a custom domain**, e.g. `rootline.<company>.com`, attached to the Worker, with a self-hosted Access application on it, and the `workers.dev` route turned off.
If you choose B, change `hostedOrigin` in `agent/defaults.json` and the CSP in Phase 7 before tagging the release.

Check, in a private browser window:
- [ ] Opening the hosted URL asks for the Cloudflare Access login first
- [ ] An email outside the policy is refused
- [ ] `https://<hosted>/agent/latest.json` is also behind the login. That's expected: the agent's update check then fails quietly, and the portal's "Update needed" message (from `/v1/health`) remains the main update path. Note this in the README.

The Cloudflare menus change over time. If a step doesn't match, follow Cloudflare's current Access documentation for "Workers" and record what you did in the release notes.

## 8.3 Release candidate on one pilot PC

1. Draft GitHub Release `v1.0.0-rc.1`: download `Rootline_v1.0.0-rc.1.zip` and check its SHA256.
2. The tester runs **all of `03_Fresh_Machine_Acceptance_Test.md`** on a clean PC that meets its requirements table: non-admin account, path with a space, `&` and `é`, a USB stick as the data root, simulators only.
3. For step 14, approve the production deploy of the rc build in GitHub (environment `production`). This deploys to the hosted URL, which is now behind Access.
4. Each failure → a GitHub issue labelled `release-blocker` with the step number, a fix on a branch, a new `rc.N` tag, and **re-run the failed step plus steps 1, 2 and 5** (the smoke path).
5. Fill in the results table and commit it as `docs/review/03_Results_v1.0.0.md`, signed by the tester.

**Bench checks** (things the simulators can't prove; take them from every phase report's "Needs bench check" list): run each on real hardware once, on the pilot bench, and add the results to the same results file.

## 8.4 Final release

1. Change `VERSION` to `1.0.0`, finish `CHANGELOG.md`, merge, and tag `v1.0.0`.
2. CI builds; approve the production deploy; publish the GitHub Release (no longer a draft).
3. Smoke test from a second PC: log in to the hosted URL → Connect this PC → launch one tool → start and stop a session → the portal's "Recent sessions" shows it.

## 8.5 Rollout to engineers

Send each engineer this checklist. Put it in `docs/INSTALL.md` (the coding agent writes it in 8.6):

1. Install **Python 3.12** (python.org, tick "Add to PATH"). Node isn't needed; it's bundled.
2. Download `Rootline_v1.0.0.zip` from GitHub Releases. Unzip it anywhere you have write access (not `C:\Program Files`).
3. Double-click `Rootline.bat`. The agent window opens, then the local portal.
4. Choose your **data folder** when asked. Use a folder on a drive that stays connected; a network share works but is slower.
5. To use the hosted portal: open `<hosted URL>`, log in, click **Connect this PC**, type the 6-digit code from the agent window, and allow "local network access" if the browser asks.
6. If you used Rootline before: when the portal offers to copy the records saved in your browser, click **Copy** (or **Merge**). Do this in each browser or URL you used before (localhost and the hosted URL).
7. Old tool folders from earlier zips (`logs`, `Results`, `sessions`, …) are not moved automatically. Copy anything you need into your data folder, then delete the old unzipped copy.

Roll out to 2–3 engineers first, for one week. Then roll out to everyone.

## 8.6 Document updates (coding agent)

- `02_Correction_Plan.md`: tick every box; add a "Changed by implementation" note pointing to decisions D1–D3 (the agent is the API; `serve.mjs` is static only; records live on disk through the agent).
- `04_Local_Agent_Design.md`: §1 (stores records), §4 (the full v1 API from Phase 3), a new roles section, §5 (one release zip with portable Node).
- `03_Fresh_Machine_Acceptance_Test.md`: step 2 (bundled Node), step 9 (records come through the agent, so "port 5173 in use" refers to `serve.mjs`; the agent port check is step 14.7), and any wording changed by the real UI strings.
- `README.md`: architecture diagram (browser → agent → tools → data root), Install (link to `docs/INSTALL.md`), Roles, Data folder, Troubleshooting (agent not running; port busy; browser blocked; data folder unavailable; Safari unsupported).
- `docs/INSTALL.md` from 8.5. `docs/RUNBOOK.md` from 8.8.

## 8.7 Release notes

The coding agent writes `docs/releases/v1.0.0.md`: what changed for engineers (data folder, file names, last two sessions, Connect this PC, login), what they must do (8.5), known limitations (Safari; one role per Windows account; records are per PC until a shared database exists, R4), and the closed finding IDs.

## 8.8 Rollback

| What broke | Roll back by |
|---|---|
| Hosted portal | Cloudflare dashboard → `rootline` → Deployments → roll back to the previous version (or re-run `release.yml` for the previous tag). Local portals are not affected. |
| Agent or tools on a PC | Unzip the previous release zip next to the current one and run its `Rootline.bat`. Config, data root and records are in `%APPDATA%` and the data root, so they're not touched. |
| Portal records | The agent keeps `db.json.bak1`–`bak3` and 14 daily backups in `{dataRoot}\portal\`. An admin restores them from Settings (`/v1/db/restore`). |
| Schema change | Each `schemaVersion` bump must include an older-reader test (the old version ignores unknown keys). If a new version wrote something the old one can't read, restore `config.json.bak`. |

## 8.9 After release (first month)

- Weekly: collect `audit.log` from the pilot PCs. Look for `refused_origin`, `pair_fail` spikes and `data_root_recreated` (a sign that someone is deleting folders), and `db_conflict` rates.
- Plan the next release from the future-risk register: R4 (a shared team database, which also gives proper per-person login in place of per-Windows-account roles), R6 (local-first writing with sync to network shares), R1 (a "new tool" template and checklist built on `tools.json` + `rootline_common`).

## Done when

- [ ] The hosted URL requires login; only allowed emails get in
- [ ] `03` results signed by a non-author tester; all 14 steps pass; bench checks recorded
- [ ] `v1.0.0` tag, GitHub Release, and hosted deploy all at the same version
- [ ] Docs 02, 03, 04, README, INSTALL, RUNBOOK and the release notes are updated
- [ ] The pilot week passes with no `release-blocker` issues open
