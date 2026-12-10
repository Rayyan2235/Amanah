---
name: verify-amanah
description: Use to verify Amanah, the donation appeal checker, works the way a donor uses it. Triggers include "verify", "prove it works", "check the feature", and any claim that a check, the result card or give safely is done. Starts the app, checks it is healthy, drives it, saves proof to .verify/<run-id>/ and stops only what it started.
---

# Verify Amanah

Amanah is a FastAPI app (`app/main.py`). A donor pastes or forwards an appeal and gets one result with a give safely link. Every step below uses `.claude/skills/verify-amanah/verify.py`, run from the repo root with `uv run python`.

Feature map: `features/README.md`. Use the feature names from there when you report.

## Launch

```
uv run python .claude/skills/verify-amanah/verify.py launch
```

Starts `uvicorn app.main:app` on a free port on 127.0.0.1, waits until `GET /health` answers 200 (at most 30 s) and prints the run id. The pid and port go to `.verify/<run-id>/server.json`, server output to `server.log`. No secrets are needed: every secret in `app/shared/config.py` is optional. Each run gets its own port, so two runs can go side by side.

If launch fails, read `.verify/<run-id>/server.log`, then run Cleanup.

## Doctor

```
uv run python .claude/skills/verify-amanah/verify.py doctor <run-id>
```

Read only. Prints `UP` and exits 0 when `/health` returns 200 with `{"status": "ok"}`; prints `DOWN` or `UNHEALTHY` and exits 1 otherwise.

## Drive

Over HTTP, the way a browser asks for a page:

```
uv run python .claude/skills/verify-amanah/verify.py get <run-id> health health
```

The arguments are the path (leave the leading slash out: Git Bash rewrites it to a Windows path) and the evidence name. The app serves `/health`, the paste page `/`, `/check`, `/result/{id}` and `/registry-images/...`.

Drive the web flow in a real browser at `http://127.0.0.1:<port>/` with the built-in browser pane, at 375 by 812 first, and save a screenshot of each screen. The steps are in `features/check-an-appeal.md`. Give safely (T3.3) is not built yet.

## Evidence

Everything for one run goes into `.verify/<run-id>/` (git ignores `.verify/`):

* `server.json`, `server.log`: what was started and what it printed.
* `<name>.json` from `get`: path, status, body and time.
* Screenshots from the browser, named after the feature and step (`check-an-appeal-1-paste.png`).

Use the doors a donor uses: the web page or the WhatsApp webhook. Never a test only route or a direct database write. When a feature has a side effect (a saved check result, a `give_taps` count), check it and save what you saw.

## Cleanup

```
uv run python .claude/skills/verify-amanah/verify.py cleanup <run-id>
```

Checks `/health` on the saved port first. If nothing answers, it says "not running" and kills nothing, so a reused pid is never hit. Otherwise it stops only the server whose pid is in this run's `server.json`, waits until its port stops answering, and leaves `.verify/<run-id>/` in place. Run it after every attempt, failed ones too.

## Explore

For random exploration of the web page against properties (every result has a give safely link, no result says scam, fraud or fake), use the `bombadil-ui-testing` skill once the page exists.

## Helpers

`verify.py`: launch, doctor, get and cleanup. Standard library only, so it runs before any feature exists.

## Not verified yet

* The Replit deployment and a phone browser: nothing deployed yet.
* The web flow, give safely and WhatsApp: not built yet (see the feature files).
