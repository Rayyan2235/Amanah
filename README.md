# Amanah

Amanah helps people check a donation appeal before they give. Appeals are shared widely in group chats, and some are copies of a real fundraiser with the payment details swapped. A donor pastes the message, a link or a screenshot into Amanah, on the web or on WhatsApp. Amanah compares it with a list of real fundraisers, says what matched and what did not, and always shows a safe place to give. It is built for donors who want to give quickly without being misled, and it never accuses anyone.

## How it works

**Reading the appeal.** Regex reads every appeal for links, payment details and amounts. When an LLM key (`LLM_API_KEY`) is set, Claude also copies facts from the text and the screenshot into a fixed shape. A link or payee the LLM gives is kept only when it is really written in the appeal. Without a key, regex reads every appeal on its own.

**Five checks.** Each runs inside a time budget, and a check that runs out counts as unfinished.

* **Image:** compares the appeal's photos with the fundraisers' photos. pHash catches exact and lightly edited copies. CLIP (a pinned, quantized `clip-vit-base-patch32` vision model, run with ONNX Runtime) compares what is in a photo, so it can catch some crops and heavier edits that pHash misses.
* **Story:** compares the appeal's text with each fundraiser's story, using weighted character 5-gram containment.
* **Payee:** checks whether the appeal sends money only where the matched fundraiser does. One different payee outweighs any number of matching ones, and a payee that cannot be read blocks a match.
* **Link:** checks where the appeal's links go, and flags lookalike domains and pages that are missing.
* **Charity:** looks up a charity number on the Charity Commission register for England and Wales. The number is read by regex, never by the LLM.

**The list.** The appeal is compared with 38 real fundraisers. Each was screened or listed by its platform or is tied to a registered charity. There are also 2 made up demo fundraisers for the examples. When an appeal finds no match but links to a campaign page on a known platform, that campaign joins a queue. A volunteer vetter reviews it in a console behind a shared token. An approved campaign matches without a restart.

**Verdicts.** The rules are plain code, with no LLM involved in the decision.

| Verdict | What the donor sees |
|---|---|
| `COPY_DIFFERENT_PAYEE` | Different payment details: the appeal matches a verified fundraiser, but its payment details or link go somewhere else. |
| `VERIFIED_MATCH` | Matches a verified fundraiser, with the same payment details or its own page. |
| `VERIFIED_MATCH_GIVE_VIA_ORIGINAL` | Matches a verified fundraiser, but the appeal has no payment details, so the donor gives through the original. |
| `REGISTERED_CHARITY` | Registered charity: the charity number is on the register, and every check finished. |
| `NO_MATCH` | No match found. This does not mean anything is wrong with the appeal. |

**It fails closed.** A positive verdict needs every check to finish. A check that fails or runs out never gives a VERIFIED verdict: the result is `NO_MATCH`. A copy needs only its own proof, a match plus a different payee or a lookalike link. Any unexpected error also becomes `NO_MATCH`.

**Give safely.** Every result has a give safely link. The link never comes from the appeal: it is the fundraiser's own page, the website the charity register lists, or a campaign from a hand picked list.

**Careful words.** Amanah never calls an appeal a scam, fraud or fake. A test checks every sentence a donor can see for those words.

**Privacy.** A screenshot is deleted right after its check. On WhatsApp, the phone number and the appeal text are kept only until the reply is sent. A shared result link uses a random id, never a number that can be counted. Each web address or phone number can run 20 checks a minute.

**The eval.** `eval/run_eval.py` runs 39 test appeals through the whole pipeline. It gets 39 of 39 right, on test set images whose files are present.

## Try it

* **On the web:** https://amanah-henna.vercel.app. Paste a message, a link or a screenshot. To see each kind of result, use the three examples on the home page: "a copy", "a verified appeal" and "an unknown appeal". They use the made up demo fundraisers.
* **On WhatsApp:** the live site has no Twilio number yet, so WhatsApp is off there. Once a Twilio sandbox points at `/whatsapp`, send the appeal as a message or a screenshot, and the result comes back as a reply. Until then, use the web page: it runs the same checks.
* **Counts:** `/stats` shows how many appeals have been checked and how they came out. It shows counts only.

## Run it locally

You need [uv](https://docs.astral.sh/uv/) and Python 3.12.

1. Install the dependencies:

   ```
   uv sync
   ```

2. Fetch the pinned CLIP model. It is 89 MB and git ignores it. The script downloads it from Hugging Face at a pinned revision and keeps it only if its SHA-256 matches. If you already have `models/clip/` from another checkout, copy that folder in first: the script then checks the file and downloads nothing.

   ```
   uv run python -m scripts.fetch_clip_model
   ```

   Without the model, the image check runs pHash only and logs that once.

3. Make the settings file, then paste your keys into `.env`. The comments in it say where each one comes from. Git ignores the file.

   ```
   uv run python -m scripts.setup_env
   ```

   Every key is optional, and the app starts without them. Without an LLM key, regex reads every appeal. Without `DATABASE_URL`, results are not saved, so a check has no share link. The app makes its own tables the first time it starts with a database.

4. Try every key for real. This prints one line for each part: `WORKS`, `OFF` with the settings to add, or `FAILS`. It never shows a key.

   ```
   uv run python -m scripts.check_setup
   ```

5. Start the app, then open http://127.0.0.1:8000. The `--loop` part is what lets Windows save results, because the Postgres driver cannot use the loop Windows starts with.

   ```
   uv run uvicorn app.main:app --port 8000 --no-access-log --loop asyncio:SelectorEventLoop
   ```

6. Run the gate before calling a change done. The pre-commit hook and CI run the same command. It is:

   ```
   uv run bash -c "ruff check --ignore-noqa . && ruff format --check . && lint-imports && pyright && pytest -q && python eval/run_eval.py"
   ```

   Tests that need Postgres are marked `db` and left out of the default run (`-m 'not db'` in pyproject.toml). CI runs them against its own Postgres with `pytest -m db`. To run them yourself, point `DATABASE_URL` at a local Postgres.

## Put it on Replit

`.replit` holds the run, build and deploy settings, so only the keys are missing.

1. Import this GitHub repo into Replit.
2. Add a PostgreSQL database. Replit sets `DATABASE_URL` itself, and the app makes its tables when it starts.
3. Open Secrets and add the values from your `.env`, except `DATABASE_URL` and `PUBLIC_BASE_URL`, which Replit supplies. Replit's "Edit as .env" replaces every secret already there, so keep the ones Replit made.
4. Press Run, then run `uv run python -m scripts.check_setup` in the Shell. Check one appeal, because Replit makes the live database only when this one holds data.
5. Publish. The settings choose a Reserved VM, which never sleeps.
6. For WhatsApp, set "When a message comes in" in Twilio's sandbox settings to `https://<your address>/whatsapp`.

If WhatsApp replies that it is off, or a shared link shows another address, set `PUBLIC_BASE_URL` to the live address and publish again. Twilio signs the exact address, so the two must match.

## What's next

* **A second vetter approval.** The vetter console uses one shared token, so there is no second identity to approve with. Giving each vetter their own token would allow a second approval and a record of who approved.
* **Photos on approved entries.** A campaign a vetter approves matches by its story, link and payment details, but not yet by photo.
* **CLIP on the real fundraisers' photos.** All 38 real fundraisers have a CLIP vector, but we have not yet shown that it catches altered copies of their photos: in our one check, a copy cropped to 80% of each side scored 0.941, under the 0.95 that CLIP needs. The eval's 39 of 39 runs on test set images, so it does not measure these vectors.

## Tools and credits

Built with FastAPI, Jinja2 and htmx, Pillow and ImageHash, ONNX Runtime with a CLIP model, RapidFuzz, tldextract, the Anthropic API, Twilio for WhatsApp, and Postgres with psycopg. Checked with uv, Ruff, Pyright, import-linter and pytest. The pictures were made for Amanah.

Made by Rayyan Syed.
