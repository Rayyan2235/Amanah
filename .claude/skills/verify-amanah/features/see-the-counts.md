# See the counts

A public page at `/stats` that says how many appeals Amanah has checked and how they came out. It holds counts only: never the appeal, the photo or who sent it.

## Sub-features

* A "Stats" link in the top nav of every page. On `/stats` it carries `aria-current="page"`; on other pages it does not.
* With counts: a headline with the number of appeals checked and how many matched a verified fundraiser but pointed somewhere else to give, then a Counts list: checks run, each result, give safely taps on the web, and checks on the web and on WhatsApp. A dated "As of" line sits above it.
* With no checks yet: "No appeals checked yet."
* With no database, or when the count query fails: "Counts are not available right now." and "Checking still works."
* A "Check an appeal" button back to the home page.
* The page is cached for 60 s (`Cache-Control: public, max-age=60`), and the counts query runs at most once a minute.

## How to get to it

Tap "Stats" in the top nav, or open `/stats`.

## Driving it over HTTP

```
uv run python .claude/skills/verify-amanah/verify.py launch
uv run python .claude/skills/verify-amanah/verify.py stats <run-id>
uv run python .claude/skills/verify-amanah/verify.py cleanup <run-id>
```

`stats` checks five things and saves them to `stats.json`:

1. `/stats` answers 200, and its Stats nav link is marked `aria-current="page"`.
2. `/stats` is cached for 60 s.
3. With no `DATABASE_URL`, the page says "Counts are not available right now." and "Checking still works." With one, it must show counts or "No appeals checked yet." The wrong state in either setup fails, so a database error cannot pass.
4. The page links back to the check.
5. The home page links to `/stats` without marking it current.

To see it, open `/stats` in the browser pane at 375 by 812 and save a screenshot. Run `20261210-225155` holds `see-the-counts-01-unavailable-375.jpg`, with no console errors.

## Needs a database (unverified locally)

Nobody has a local Postgres (E36), and the launcher refuses a database that is not on this machine (E51). So a local run proves only the unavailable state and the nav link. These are proven by CI's `db` tests, or by a run with a local Postgres:

* The counts themselves, the "As of" line and the "Counts start" date.
* "No appeals checked yet." on an empty table.
* Demo fundraisers and the example buttons being left out of the counts.
* A give safely tap adding one to "Give safely taps on the web".

## Gotchas

* The cache holds a reading for a minute, so a check you just ran may not show yet. Wait 60 s, or restart the app.
* The page says "Stats" in the nav but its title is "Amanah: counts".
