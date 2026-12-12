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

Starts `uvicorn app.main:app` on a free port on 127.0.0.1, waits until `GET /health` answers 200 and prints the run id. Start up builds the pipeline's indexes, which takes 16 s or more, so it waits at most 180 s. It stops waiting at once if the server exits. The pid and port go to `.verify/<run-id>/server.json`, server output to `server.log`. No secrets are needed: every secret in `app/shared/config.py` is optional. Each run gets its own port, so two runs can go side by side.

If launch fails, read `.verify/<run-id>/server.log`, then run Cleanup.

For WhatsApp, launch this instead:

```
uv run python .claude/skills/verify-amanah/verify.py launch-whatsapp
```

It starts `whatsapp_app.py`: the app's own webhook, worker and pipeline, with settings made for the run, a fake Twilio and an in-memory job table. It allows up to 180 s, because the pipeline's indexes load at start up. Doctor and Cleanup work the same on it. See `features/forward-on-whatsapp.md`.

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

WhatsApp, the way Twilio posts a forwarded message:

```
uv run python .claude/skills/verify-amanah/verify.py whatsapp <run-id>
```

It runs six steps and saves `whatsapp-transcript.json`:
* a signed text appeal gets "Checking..." and then a card ending in a give link and a dated footer;
* the same message again gets an empty answer and no second job or card;
* four screenshots get the 3 image cap reply and no job;
* a screenshot that cannot be opened gets the "could not open" reply with a give link, and the job ends failed;
* a bad signature gets 403 and no job;
* no log line holds the sender's number.

The web flow, from the home page `/`. A first visit scrolls through the story of one appeal down to the form; after that the story is folded and the form comes first. The form is one sheet with the appeal box, "Add a screenshot" and "Check this appeal":
* Drive it in a real browser at 375 by 812 first and then 1280 by 800, and save a screenshot of each screen. Use Claude in Chrome, or the built-in browser pane with its mobile viewport. The steps are in `features/check-an-appeal.md`.
* The card reads, top to bottom: status label, headline, give button, then the comparison.
* Result links are `/result/<random 16 character id>`, and `/result/1` or `/result/abc` gets the 404 page.

Give safely over HTTP, with no browser:

```
uv run python .claude/skills/verify-amanah/verify.py give <run-id>
```

It checks the copy example's card order and give button, and that `/give/1`, `/result/1`, `/result/abc` and an unsaved random id never send a donor anywhere unsafe. It saves `give-safely.json`. The tap count needs a database; see `features/give-safely.md`.

The stats page over HTTP:

```
uv run python .claude/skills/verify-amanah/verify.py stats <run-id>
```

It checks that `/stats` answers 200 with the Stats nav link marked `aria-current`, is cached for 60 s and links back to the check. With no database it must say "Counts are not available right now." and "Checking still works."; with one it must show counts instead. It saves `stats.json`. See `features/see-the-counts.md`.

## Evidence

Everything for one run goes into `.verify/<run-id>/` (git ignores `.verify/`):

* `server.json`, `server.log`: what was started and what it printed.
* `<name>.json` from `get`: path, status, body and time.
* `give-safely.json` from `give`.
* `stats.json` from `stats`.
* From a WhatsApp run: `whatsapp-transcript.json`, `sent.jsonl` (what would have gone to Twilio) and `jobs.jsonl` (the jobs saved and finished).
* Screenshots from the browser, named after the feature and step (`check-an-appeal-1-paste.png`).

Use the doors a donor uses: the web page or the WhatsApp webhook. Never a test only route or a direct database write. When a feature has a side effect (a saved check result, a `give_taps` count), check it and save what you saw.

## Cleanup

```
uv run python .claude/skills/verify-amanah/verify.py cleanup <run-id>
```

Checks `/health` on the saved port first. If nothing answers, it says "not running" and kills nothing, so a reused pid is never hit. Otherwise it stops only the server whose pid is in this run's `server.json`, waits until its port stops answering, and leaves `.verify/<run-id>/` in place. Run it after every attempt, failed ones too.

## Explore

For random exploration of the web page against properties (every result has a give safely link, no result says scam, fraud or fake), use the `bombadil-ui-testing` skill.

## Helpers

* `verify.py`: launch, doctor, get, give, stats, cleanup, launch-whatsapp and whatsapp. It uses the standard library, plus the app's own settings and database rule for the launch guard.
* `whatsapp_app.py`: the local WhatsApp app that `launch-whatsapp` starts.

## Not verified yet

* The Replit deployment and a phone browser: nothing deployed yet.
* Give safely's tap count, the `/give/<id>` redirect to a saved link, and `/result/<saved id>`: these need a database, and nobody has a local Postgres (E36). CI's `db` tests cover them.
* `launch` and `launch-whatsapp` refuse to start (exit 2) when `DATABASE_URL`, from `.env` or the environment, names a database that is not on this machine. Otherwise a run would write real check results and count real taps. They use the same rule as the tests (E51, `app.shared.db.is_local_database`). Unset it, or point it at a local Postgres.
* WhatsApp on a real phone through Twilio's sandbox: needs Rayyan's sandbox (see `features/forward-on-whatsapp.md`).
