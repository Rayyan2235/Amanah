# Check an appeal

A donor pastes an appeal's text (and optionally its photos) and gets one result: verified match, copy with different payment details, registered charity, or no match found. The page (T3.2) runs the real pipeline (T3.1) through `LivePipeline` in `app/intake/web.py`. Without a database the card still shows, and the give button links straight to the give link.

## Sub-features

* Paste text only, photo only, or both.
* Result card, top to bottom: the status label, the headline, the give button with where it goes under it, then the wall with the addresses, the reasons, tips and the dated footer. A copy shows both addresses, This appeal pays to and The original pays to, with the differing characters marked, and both sides' photos or words after the reasons. A match shows the original alone. A charity and no match show none.
* A link to the result, `/result/<id>`, where the id is a random 16 character public id. It shows only when the result was saved, so not without a database. `/result/1`, `/result/abc` and any id nobody saved get the 404 page.
* Fail closed: a slow or broken check never gives a verified result.
* Wording never says scam, fraud or fake.

## How to get to it

Open the home page, paste the appeal into the text box on the first screen, optionally add photos, tap Check. A checking state shows, then the result card.

## Driving it in Chrome (amanah-ui section 5)

1. Launch, then use Claude in Chrome. A maximized Chrome window cannot shrink to 375, so open `/health` and replace its body with an iframe of the app: 390 by 812 for the phone view (a 15 px scrollbar leaves the page 375 wide) and 1280 by 800 for desktop. Scale it with `transform` so the whole frame shows. Check `contentDocument.documentElement.clientWidth` is 375.
2. The first screen: the headline "Before you give, check the appeal.", the textarea labelled "The appeal", the underlined "Add a screenshot", the green "Check this appeal" button and the three examples, beside a wall of tiles with one red tile. At 375 the wall comes under the form.
2a. The story, as you scroll: the wall stays and four steps pass beside it. The message lies on the wall, the wall comes closer to the red tile, the wall parts in two, and the red tile is gone. With less motion asked for, the same four states change at once. There is no switch, nothing is stored, and a second visit looks the same. With no script the words are all there and the wall stays as it is.
3. Each verdict:
   - The three example buttons: "a copy" gives Different payment details, "a verified appeal" gives Matches a verified fundraiser, and "an unknown appeal" gives No match found.
   - For give via the original, paste the demo water well story without its link.
   - Registered charity needs the live Charity Commission register. It timed out from a dev machine on 10 December 2026.
4. On each card, the order is the status label, the headline, the give button, then the wall with the addresses. The wall has one red tile for Different payment details, an empty place for No match found, and is whole for a match or a registered charity. The label, headline and give button show inside 812 px without scrolling (read the button's `getBoundingClientRect().bottom`). The button opens a new tab and says so to screen readers. `verify.py give <run-id>` checks the order in the HTML, so a browser is not needed for that part.
4a. Result links: with a database, "Link to this result" shows and opens `/result/<16 character id>`. Open `/result/1` and `/result/abc` and see the 404 page.
5. Errors: submit an empty box (422), and a file named `.png` that is not an image (415). The message shows under the textarea, tied to it by `aria-describedby`.
6. Checking state: wrap the frame's `XMLHttpRequest.prototype.send` in a 4 second delay from the console. Timeout: make it dispatch an `error` event instead. Both stand in for DevTools throttling and blocking, with no switch in the app.
7. On the tab itself (not the frame): read the console (no app errors or warnings) and the network panel (only `127.0.0.1` requests and the `data:` thumbnail). Tab through the page and the card, and read the accessibility tree for names.

Name screenshots `check-an-appeal-<nn>-<state>-<width>.png` and copy them from the session's `tool-results` folder into `.verify/<run-id>/`.

## Gotchas

* A hidden browser pane draws no frames, so a screenshot taken there during the change from form to card can come out blank. Count `requestAnimationFrame` calls first; if there are none, show the pane or use a Chrome that draws.
* The server deletes its temp copy of each photo after checking, so GET /result/{id} shows 'Your photo is not stored.' instead of the photo. A browser upload never touches the donor's file.
* The eval's sample registry is not the live registry; demo entries start with `demo-`.
* Without JavaScript the page posts the plain form: it works, with no checking state.
* The link check fetches the appeal's links from the server, so a demo link to example.org needs network on the server.
* `verify.py get` with a leading slash breaks in Git Bash, which rewrites `/` to a Windows path. Leave the slash out (`get <run> "" home`). It also cannot save binary bodies such as photos.
