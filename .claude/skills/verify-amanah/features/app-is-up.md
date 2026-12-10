# App is up

The app starts with no secrets and answers its health check.

## Sub-features

* `GET /health` returns 200 with `{"status": "ok"}`.

## How to get to it

Launch, then Doctor.

## Driving it with verify.py

```
uv run python .claude/skills/verify-amanah/verify.py launch
uv run python .claude/skills/verify-amanah/verify.py doctor <run-id>
uv run python .claude/skills/verify-amanah/verify.py get <run-id> health health
uv run python .claude/skills/verify-amanah/verify.py cleanup <run-id>
```

## Gotchas

* In Git Bash, write the path without its leading slash (`health`); Git Bash rewrites `/health` into a Windows file path.
