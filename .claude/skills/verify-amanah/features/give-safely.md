# Give safely

Every result ends with a give safely button that sends the donor to the original fundraiser, a charity's registered website, or a reviewed LaunchGood campaign. It never goes to a link from the appeal (E33).

## Sub-features

* The button names where it goes: "Give through the original", "Give on the official page", "Give on the charity's website" or "Give to a reviewed campaign". The host or campaign name is shown under it.
* It sits third on the card, after the status label and the headline and before the comparison.
* A copy result sends the donor to the original page, never to the copier's link.
* With a database, the button goes to `/give/<public id>`. That adds one to the result's `give_taps` and redirects to the give link saved with the result. Nothing in the request can choose where it goes.
* Without a database, the button links straight to the give link, and no tap is counted.
* `/give/1` (or any text that is not a 16 character public id) answers 404 and is never looked up.
* `/give/<id nobody saved>` answers 404 with a database. Without one, it redirects to the general fallback, LaunchGood's zakat page, so a donor always lands somewhere safe.

## How to get to it

Check an appeal, then tap the button under the headline.

## Driving it over HTTP

```
uv run python .claude/skills/verify-amanah/verify.py launch
uv run python .claude/skills/verify-amanah/verify.py give <run-id>
uv run python .claude/skills/verify-amanah/verify.py cleanup <run-id>
```

`give` posts the "a copy" example to `/check` the way the page's form does, and checks five things. It saves them to `give-safely.json`:

1. The card shows the label, headline, give button and comparison in that order. The button goes to `/give/<id>` or straight to an https page.
2. `/give/1` gets 404.
3. `/result/1` gets 404.
4. `/result/abc` gets 404.
5. A random id nobody saved gets exactly 404 when `DATABASE_URL` is set, and exactly the general fallback when it is not. Either answer in the wrong setup fails, so a database error cannot hide.

To see it, open the page in the browser pane at 375 by 812, tap "a copy", and save a screenshot of the card. Run `20261210-214314` holds `give-safely-01-copy-card-375.jpg`.

## Needs a database (unverified locally)

Nobody has a local Postgres (E36), and no run may point at a database that is not on this machine (E51). These are proven only by CI's `db` tests, or by a run with a local Postgres:

* The button linking to `/give/<public id>` instead of straight to the give link.
* A tap redirecting to the saved give link and adding exactly one to `give_taps`.
* "Link to this result" and `/result/<saved id>` showing the saved card again.

Read the `give_taps` count through the stats page once it lands, not from the database.

## Gotchas

* `launch` refuses to start when `DATABASE_URL` (from `.env` or the environment) names a database that is not on this machine, because a run would save real check results and count real taps (E51). To prove the tap count by hand, point it at a local Postgres.
* Demo entries link only to reserved example domains, so the copy example's button goes to `https://example.org/demo/surgery-fund`.
* The give button opens a new tab, so check its `href` rather than following it in the same tab.
