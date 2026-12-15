# Rootline runbook

For the project owner and whoever looks after Rootline releases: the shared records' login, how to roll back, and what to check each week.

## Shared records: the login (do this once)

The hosted portal keeps everyone's records online (a Durable Object of the `rootline` Worker, behind `/api/v1`). Until the Cloudflare Access login is set up, that API answers 503 `login_not_set_up` and the hosted portal is read-only for everyone: records are never open to anyone with the link.

1. **Turn on Access for the Worker.** Cloudflare dashboard → Workers & Pages → `rootline` → Settings → Domains & Routes → `workers.dev` → **Enable Cloudflare Access** (on a custom domain: Zero Trust → Access → Applications → Add → Self-hosted, for that hostname). If Zero Trust asks for a team name and plan, pick a team name and the Free plan (up to 50 users).
2. **Say who may sign in.** Edit the Access application's policy: Action **Allow**, Include → **Emails ending in** `@yourcompany.com` (or **Emails** for named people). Login method: **One-time PIN** works with any email; add your company's identity provider later if you have one.
3. **Copy two values.** The dialog that appears when you enable Access shows them: `TEAM_DOMAIN` (e.g. `https://myteam.cloudflareaccess.com`) and `POLICY_AUD` (a long hex string, the application's AUD tag). Later you find them in Zero Trust → Access → Applications → the application → Additional settings.
4. **Put them in `wrangler.jsonc`** (`vars.ACCESS_TEAM_DOMAIN` = the team domain, with or without `https://`; `vars.ACCESS_AUD` = the AUD tag; they are not secrets), commit, and deploy (a release tag, or `npx wrangler deploy` after a hosted build). The Worker checks every request's Access token against them: the signature, this application's audience and the expiry.
5. **Sign in first.** The first person to sign in becomes the records admin. Open the portal, then Settings → **People and roles** to name other admins and viewers; everyone else who can sign in is a tester.

To check: open `https://<portal>/api/v1/me` in a private window. Without signing in Access shows its login page; signed in, it shows your email and role.

People who used Rootline before the shared records: each opens the hosted portal on their bench PC, connects the agent (**Connect this PC**), and chooses **Copy records from this PC…** in the user menu. Records are merged by id, the newer one is kept, nothing is deleted. Records in a browser's storage from before 1.0 are offered for copying on first load, as before.

## Rollback

| What broke | Roll back by |
|---|---|
| Hosted portal | Cloudflare dashboard → Workers & Pages → `rootline` → Deployments → roll back to the previous version. It deploys from the Cloudflare Git build on each push to `main`, so also revert the bad commit on `main`, or the next push deploys it again. (With the repository variable `DEPLOY_FROM_RELEASE=true`, releases deploy instead: re-run the previous tag's `deploy-hosted` job.) Local portals are not affected. |
| Agent or tools on a PC | Unzip the previous release zip next to the current one and run its `Rootline.bat`. Settings (`%APPDATA%\Rootline`) and the data folder are outside the zip, so they are not touched. If the previous agent is older than the hosted portal's `MIN_AGENT_VERSION`, roll the hosted portal back too, or use the local portal from the old zip. |
| Shared records (hosted portal) | Settings → **Backups** lists `bak1`–`bak3` (the last three saves) and `backup-YYYY-MM-DD` (the first save of each day, 14 kept). An admin clicks **Restore**: the records go back to that save for everyone, and what was there becomes `bak1`, so a restore can itself be undone. Rolling the Worker back (above) does not change the records. |
| Records on a PC (local portal) | The agent keeps `db.json.bak1`–`bak3` (the last three saves) and `backup-YYYY-MM-DD.json` (one a day, 14 kept) in `{dataRoot}\portal\`. When `db.json` can't be read, the portal shows a recovery dialog listing them, and an admin clicks **Restore** on one (it calls `POST /v1/db/restore`); the damaged file is kept as `db.json.corrupt-<time>`. To go back to an older copy while `db.json` is still readable, close the portals, rename `db.json` aside and copy the backup in its place as `db.json`. |
| Settings after a schema change | Each `schemaVersion` bump must come with an older-reader test (the old version ignores keys it doesn't know). If a new version wrote something the old one can't read, restore `%APPDATA%\Rootline\config.json.bak`. |

After any rollback, write what happened and why in the release's GitHub issue, and add a `release-blocker` label until the fix is released.

## Weekly audit-log review (first month after a release)

Collect `audit.log` from each pilot PC. It is in the data folder (`{dataRoot}\audit.log`), or in `%LOCALAPPDATA%\Rootline\agent\audit.log` on a PC with no data folder set. Each line is one JSON event: `{ts, windowsUser, origin, action, toolId?, pid?, result, detail?}`.

Look for:

| `action` | What it means | Do this |
|---|---|---|
| `refused_origin` | A web page that isn't the hosted or local portal tried to call the agent. | One or two from a developer's browser are normal. Repeated ones from an unknown origin: find out which site, and report it as a security incident. |
| `pair_fail` | A wrong pairing code. Five in a row lock pairing for 10 minutes. | A spike on one PC means someone is guessing codes, or a user is struggling to pair. Ask the user first. |
| `data_root_recreated` | The data folder had been deleted and the agent made it again. | Someone or something is deleting the folder (a cleanup script, a mapped drive dropping). Find the cause; results written meanwhile may be missing. |
| `db_conflict` | Two portals saved records at the same time and one had to merge. | A few a week are normal when the local and hosted portals are both open. Many: tell users to keep one portal tab open per PC. |
| `role_denied` | Someone tried something their role doesn't allow. | Check `roles.json` on that PC lists the right admins. |

Also count `launch` lines with `result` other than `ok`: they are tools that failed to start.

## Planning the next release

From the future-risk register in the review: R4 is done for the hosted portal (shared records with a per-person Access login; the local portal still keeps records on its PC), R6 (local-first writing with sync to network shares), R1 (a "new tool" template and checklist built on `tools.json` and `rootline_common`). The agent's own update check (reading `agent/latest.json`) is also still to do.
