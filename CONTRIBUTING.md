# Contributing to Rootline

## Developer setup

Install the pre-commit secret scan once per clone. It runs gitleaks on every commit and stops one that contains a key, a certificate or a password [B5-001]:

```bat
pip install pre-commit
pre-commit install
```

Run it on the whole tree at any time with `pre-commit run --all-files`.

## Rules

- Never commit keys, certificates, per-PC settings (`*_settings.json`) or tool output (`logs/`, `Results/`, `sessions/`, `reports/`). `.gitignore` blocks them; don't force-add them.
- Certificates live only under `%APPDATA%\Rootline\certs\`.
- Commit messages use Conventional Commits and end with the review finding IDs, e.g. `fix(evac): sanitise CSMS upload path [B5-002]`.
- The implementation plan is in `docs/implementation/`; the review it answers is in `docs/review/`.
