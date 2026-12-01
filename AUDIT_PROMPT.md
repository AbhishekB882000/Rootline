# Pre-Deployment Audit: Instructions for Claude Code

You are acting as a senior software architect, security engineer, QA lead and DevOps engineer. This project currently runs on localhost. I want to make it available to many users over the internet. Before I do that, audit it thoroughly and write up every issue that could cause trouble during deployment or after the app goes live.

This is a **read-only audit**. Do not fix anything yet.

---

## Ground rules (these override everything below)

1. **Do not modify, delete, rename or move any existing file.** The only thing you may create is the folder `pre-deployment-audit/` and the files inside it.
2. **Do not use git to change anything.** No commits, branch switches, stashes, resets or pushes. Read-only git commands are allowed (`git log`, `git status`, `git diff`, `git ls-files`).
3. **Commands you may run:** read-only inspection commands, and also the existing test suite, linters, type checkers, build commands and dependency scanners (for example `npm audit`, `pip-audit`, `npm outdated`), but only if they don't write to the database, hit external services or change lock files. **Ask me before** installing packages, running anything that changes `package-lock.json`, `yarn.lock`, `poetry.lock` or similar, starting servers, or running anything against a database.
4. **Never run** migrations, seed scripts, database resets, `rm` or deploy commands, or anything else that touches production or real data.
5. **Secrets:** you may open `.env` and config files to check how secrets are handled, but you must never copy a secret value into a report or into chat. Write the variable name and its location, then `[REDACTED]`. A report may give a short safe hint about a value, such as "looks like a live Stripe key (sk_live_…)".
6. **Never invent results.** If you didn't run something, say so. If you couldn't verify something, label it as unverified. If information is missing (for example the hosting target or the expected user count), record it under "Open questions" instead of assuming an answer.
7. **Keep the current architecture** unless there is a clear technical reason to change it. Don't recommend complexity the project doesn't need. For example, don't suggest Kubernetes for an app that a single server can run.

---

## How to work

- **Explore before judging.** Read the whole project first. Don't assume a framework or stack. Look at hidden files, manifests, lock files, `.env.example`, Dockerfiles, CI configs, deployment configs, migrations and test folders. If the codebase is large, use subagents to cover different areas in parallel.
- **Write each report to disk as soon as its phase is done.** Don't hold everything until the end. Keep `pre-deployment-audit/00-progress.md` updated with the phases completed, what's next, and any open questions. If your context gets compacted or the session is interrupted, read that file to resume.
- **Give every finding a stable ID** by area: `ARCH-`, `CODE-`, `SEC-`, `DB-`, `PERF-`, `DEP-`, `TEST-`, `MON-`. Number them `001`, `002` and so on. The risk register and the final action plan must refer back to these IDs and must not re-describe the issues.
- **Give every finding an evidence level:**
  - **Confirmed:** you saw it in the code or config, or reproduced it with a safe command. Cite `path/to/file.ext:line`.
  - **Likely:** strong signs in the code, but it depends on runtime or configuration you couldn't check.
  - **Unverified risk:** a general concern for this kind of stack that the code neither confirms nor rules out.
- **Use these severity levels:**
  - **Critical:** exploitable or causes data loss or corruption. This blocks deployment.
  - **High:** likely to cause an outage, a security incident or broken core features soon after launch.
  - **Medium:** degrades reliability, performance or maintainability.
  - **Low:** hygiene and best practice.

---

## Phases and deliverables

### Phase 1: Discovery → `01-project-architecture.md`

Cover:
- Languages and versions, frontend and backend frameworks, the build tooling, and how the app runs locally today (the exact commands and ports).
- The directory structure and what each module is responsible for. Include a short diagram (Mermaid is fine) showing how the frontend, backend, database, external services and background jobs talk to each other.
- The database: technology, schema, relationships and migrations.
- Every API endpoint, as a table with these columns: method, path, handler location, authentication required (yes/no), authorization check (yes/no), input validation (yes/no), rate limited (yes/no).
- Authentication and authorization mechanisms.
- Environment variables, as a table with these columns: name, where it's used, whether it's in `.env.example`, and whether it's a secret. Don't include values.
- Third-party services and integrations; file storage and uploads; background jobs and schedulers; logging and error handling.
- Unused files, duplicated code, unused dependencies, hardcoded configuration and architectural weaknesses.

### Phase 2: Code review → `02-code-review.md`

Review for:
- Logic bugs and runtime errors.
- Unhandled exceptions and unhandled promise rejections.
- Resource leaks and memory leaks.
- Race conditions and concurrency problems.
- Missing input validation and missing edge cases.
- State management bugs.
- Mismatches between the frontend and the backend (field names, types, status codes, error shapes).
- Inefficient algorithms and N+1 query patterns.
- Duplicated code and maintainability as the project grows.

For each finding, include: ID, file:line, function or component, the issue, why it matters, impact, recommended fix (described, not applied), severity and evidence level.

### Phase 3: Security audit → `03-security-audit.md`

Check for:
- SQL and NoSQL injection.
- XSS and CSRF.
- Broken authentication and weak session handling (cookie flags, token expiry, logout and invalidation).
- Weak password policy and password storage (check the hashing algorithm and cost).
- Broken authorization and privilege escalation.
- **IDOR.** Walk through every endpoint that takes a resource ID and state whether user A can read, change or delete user B's data.
- Exposed secrets, both in the current files and in git history (`git log -p -S` on likely key patterns, read-only).
- CORS configuration and security headers.
- File upload and download safety, and path traversal.
- SSRF and unsafe handling of URLs.
- Rate limiting and brute-force protection.
- Debug mode, debug routes, stack traces or dev tools exposed in production.
- Verbose error messages.
- Known-vulnerable dependencies (from the scanner output, if you could run it).

End the report with a table of endpoints that need fixes in authentication, authorization, validation or rate limiting.

### Phase 4: Database and data integrity → `04-database-audit.md`

Cover:
- Connection management and pooling.
- How credentials are handled.
- Schema design, primary and foreign keys, constraints and indexes, checked against the queries the code actually runs.
- Transactions, and multi-step writes that aren't wrapped in a transaction.
- Concurrent writes and lost updates.
- Duplicate and null data.
- Whether migrations are reliable and reversible.
- Backup and restore (note it if this doesn't exist).
- Database user permissions.
- Retention and deletion policy.

State explicitly how data could become corrupted or lost.

### Phase 5: Performance and scalability → `05-performance-scalability.md`

Analyze the hot paths, query efficiency, payload sizes, frontend bundle and loading, memory and CPU-heavy operations, file upload handling, background work, caching opportunities, and limits on connections and sessions (for example in-memory sessions that break when you run more than one instance).

Then reason through **5, 25, 50, 100 and 500 concurrent users**. For each level, give the first likely bottleneck, what is likely to fail, and the infrastructure or code change needed. **Label all of this as an estimate from code analysis.** No load testing has been done, so don't claim any level is supported.

### Phase 6: Deployment readiness → `06-deployment-readiness.md`

Cover:
- The production build and the differences between dev and prod settings.
- Environment variable management.
- Frontend and backend hosting requirements.
- DNS, HTTPS and SSL, reverse proxy and web server.
- Database hosting.
- Static assets and file storage.
- The API base URL configuration and CORS settings for the production domain.
- Ports and firewall.
- Startup, graceful shutdown and process management.
- Docker (if present).
- CI/CD.
- Production logging.
- Health check endpoints.
- How migrations run during deployment.
- Rollback.

**List every hardcoded `localhost`, `127.0.0.1`, IP address, port, dev URL and machine-specific path** with file:line. Recommend a deployment architecture that fits the actual stack, without tying it to a particular cloud provider.

### Phase 7: Risk register → `07-risk-register.md`

Use one table with these columns: Risk ID, Description, Category, Probability (H/M/L), Impact (H/M/L), Severity, Preventive action, Priority (P0–P3), Related finding IDs.

Group the risks into four sections:
- **A. During deployment:** build failures, missing dependencies or env vars, database connection and migration failures, port and permission issues, DNS and SSL.
- **B. Immediately after launch:** startup crashes, broken login or sessions, CORS errors, missing assets, broken client-side routes, wrong permissions.
- **C. Normal operation:** crashes, memory leaks, database overload, slow responses, concurrency conflicts, corruption, unauthorized access, data loss, third-party outages, disk full, expired certificates, traffic spikes.
- **D. Long term:** scaling limits, database growth, backup failures, technical debt, deprecated dependencies, gaps in monitoring, recovery difficulty.

### Phase 8: Testing → `08-testing-strategy.md`

Report the current state of testing: which tests exist, whether they ran (only if allowed under ground rule 3), the actual pass/fail output, and coverage if you can measure it.

Then list the gaps across these types: unit, integration, API, end-to-end, authentication, authorization (including IDOR tests), security, database, regression, cross-browser (if there's a frontend), performance, load, stress and failure recovery.

For each critical workflow, write test scenarios covering the positive path, negative cases, boundary values and malicious or unexpected input. Mark the workflows that **must pass before production approval**.

### Phase 9: Monitoring and recovery → `09-monitoring-recovery.md`

Describe what exists today, and what's missing, for: centralized logs, error tracking, server, database and API monitoring, uptime checks, CPU, memory and disk alerts, failed-login and security event logging, backup schedule and verification, disaster recovery, and rollback.

Recommend tools and alerts sized to this project.

### Phase 10: Final assessment → `10-production-readiness-summary.md`

- **Classify the project** as one of: NOT READY FOR PRODUCTION / READY AFTER CRITICAL FIXES / READY AFTER RECOMMENDED IMPROVEMENTS / PRODUCTION READY. Give your reasoning.
- **Give a score out of 100** using this fixed weighting. Show the points awarded in each category and why.
  - Security: 25
  - Data integrity and database: 15
  - Code quality and correctness: 15
  - Deployment and configuration: 15
  - Testing: 10
  - Performance and scalability: 10
  - Monitoring and recovery: 10
- **Any open Critical finding caps the classification** at "READY AFTER CRITICAL FIXES" at best.
- **Write a prioritized action plan** as a table with these columns: Priority (P0–P3), Finding IDs, Issue, Required action, Expected outcome, Effort (S/M/L), Status (all "Pending").
  - P0: must fix before deployment.
  - P1: needed to deploy safely.
  - P2: performance and reliability.
  - P3: maintainability.
- **Write a phased remediation plan**, separating what's mandatory before launch from what can wait.
- **Close with "Open questions for the owner"**, listing everything you couldn't determine.

---

## When finished

Reply in chat with:
1. The classification and the score.
2. The deployment blockers (P0), one line each, with their IDs.
3. The recommended fix order.
4. What must be done before launch and what can wait.
5. The open questions you need me to answer.

Then **stop**. Don't modify any source code until I explicitly approve it. Deployment needs a separate explicit approval.
