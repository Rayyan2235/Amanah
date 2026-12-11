# Forward on WhatsApp

A donor forwards an appeal to Amanah's WhatsApp number. They get "Checking this appeal now" at once, then the result card as a second message with a give safely link.

## Sub-features

* A text forward gets "Checking this appeal now. Your answer follows in a few seconds." and then the card. The card ends with a give link to an https page and a dated footer.
* A Twilio retry with the same MessageSid gets an empty answer, and no second job or card.
* A screenshot that cannot be opened gets "We could not open that screenshot..." with "Give safely:" and a link, and the job ends failed (E30).
* A forward with more than 3 screenshots gets "Add up to 3 screenshots at a time." and no job is saved.
* A request without a valid Twilio signature gets 403 and no job is saved.
* No log line holds the sender's phone number. Jobs keep only a salted hash of it.
* Readable screenshot forwards: the worker downloads each image from Twilio. The fake Twilio serves no media, so only the unreadable path is covered locally.

## How to get to it

Forward the appeal to the Amanah number in WhatsApp and wait for the reply.

## Driving it with an HTTP client

```
uv run python .claude/skills/verify-amanah/verify.py launch-whatsapp
uv run python .claude/skills/verify-amanah/verify.py whatsapp <run-id>
uv run python .claude/skills/verify-amanah/verify.py cleanup <run-id>
```

`launch-whatsapp` starts `whatsapp_app.py`, which serves the app's own `/whatsapp` route, worker and pipeline. Only the outside services are swapped:

* Settings are made for the run, with a random auth token, salt and account sid, and a `database_url` on a `.invalid` host that never resolves. The `.env` cannot point the run at a real database.
* Saved jobs go to an in-memory table and to `jobs.jsonl`.
* Messages the worker sends go to `sent.jsonl`, not to Twilio.

`whatsapp` posts forms signed the way Twilio signs them, which the app checks with Twilio's own `RequestValidator`. It runs six steps and writes `whatsapp-transcript.json`: the text appeal's first reply and card, the same message again, the 3 screenshot cap, an unreadable screenshot, the bad signature, and the log scan for the number. It prints PASS or FAIL for each step and exits 1 if any step fails.

Proof in `.verify/<run-id>/`:
* `whatsapp-transcript.json`: each step, its replies and whether it passed.
* `sent.jsonl`: what would have gone to Twilio.
* `jobs.jsonl`: the jobs saved and finished.
* `server.log`: the app's own log, which the last step scans.

## Needs Rayyan's Twilio sandbox (unverified)

A real phone run is the only full proof of delivery. Join the Twilio WhatsApp sandbox and point its webhook at the deployed `/whatsapp`. Then forward a text appeal, a screenshot and four screenshots from a real phone, and save screenshots of each reply. This needs Rayyan's sandbox and phone, so it stays unverified until he runs it.

## Gotchas

* The signature covers the exact URL Twilio called, so `public_base_url` must match the address posted to. The local run sets it to `http://127.0.0.1:<port>`.
* `verify.py` signs with HMAC-SHA1 by hand, because only `app/intake/whatsapp.py` may import `twilio`. If the first step fails with 403, check the signature first.
* The local run proves the webhook, the job, the worker and the card text. It does not prove Postgres, which CI's `db` tests cover, or Twilio's delivery, which needs the sandbox.
