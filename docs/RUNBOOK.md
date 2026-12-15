# Rootline runbook

For the project owner and whoever looks after Rootline releases: how to roll back, and what to check each week.

## Rollback

| What broke | Roll back by |
|---|---|
| Hosted portal | Cloudflare dashboard → Workers & Pages → `rootline` → Deployments → roll back to the previous version. Or, in GitHub Actions, open the Release run of the previous tag and re-run its `deploy-hosted` job (it needs approval for the `production` environment; this works while that run's artifacts are kept, 90 days by default). Local portals are not affected. |
| Agent or tools on a PC | Unzip the previous release zip next to the current one and run its `Rootline.bat`. Settings (`%APPDATA%\Rootline`) and the data folder are outside the zip, so they are not touched. If the previous agent is older than the hosted portal's `MIN_AGENT_VERSION`, roll the hosted portal back too, or use the local portal from the old zip. |
| Portal records | The agent keeps `db.json.bak1`–`bak3` (the last three saves) and `backup-YYYY-MM-DD.json` (one a day, 14 kept) in `{dataRoot}\portal\`. When `db.json` can't be read, the portal shows a recovery dialog listing them, and an admin clicks **Restore** on one (it calls `POST /v1/db/restore`); the damaged file is kept as `db.json.corrupt-<time>`. To go back to an older copy while `db.json` is still readable, close the portals, rename `db.json` aside and copy the backup in its place as `db.json`. |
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

From the future-risk register in the review: R4 (a shared team database, which also gives proper per-person login in place of per-Windows-account roles), R6 (local-first writing with sync to network shares), R1 (a "new tool" template and checklist built on `tools.json` and `rootline_common`). The agent's own update check (reading `agent/latest.json`) is also still to do.
