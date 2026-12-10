# Check an appeal

A donor pastes an appeal's text (and optionally its photos) and gets one result: verified match, copy with different payment details, registered charity, or no match found. The page is built (T3.2). The pipeline behind it is T3.1: until it is on `app.state.pipeline`, a check answers 503 with "Checking is not switched on yet."

## Sub-features

* Paste text only, photo only, or both.
* Result card: the result, up to three reasons, the matched fundraiser when there is one.
* Fail closed: a slow or broken check never gives a verified result.
* Wording never says scam, fraud or fake.

## How to get to it

Open the home page, paste the appeal into the text box, optionally add photos, tap Check. A checking state shows, then the result card.

## Driving it with the browser pane

1. Launch, then open `http://127.0.0.1:<port>/` and set the viewport to 375 by 812 first.
2. Paste screen: the headline "Before you give, check the appeal.", the live count ("We compare it with 38 fundraisers"), the textarea labelled THE APPEAL, "Add a screenshot", and one dark pill "Check this appeal".
3. Inputs: the three example buttons under the pill ("a copy", "a verified appeal", "an unknown appeal"). They send `example=copy|verified|unknown` and use only the demo entries in `app/registry/data`. Never the eval cases (E46).
4. Each result card: the status label (Different payment details, Matches a verified fundraiser, No match found), one give pill that opens `/give/{id}` in a new tab, and "Link to this result". The copy card shows THIS APPEAL and VERIFIED ORIGINAL side by side with both PAYS TO lines.
5. Open "Link to this result" (`/result/{id}`): same headline, and "Your photo is not stored." in place of the photo.
6. At 360 wide, `document.documentElement.scrollWidth` equals the viewport width on the paste screen and on a card.
7. Tab through the paste screen: brand, How it works, textarea, file input, the pill, the three examples. Each shows the 2px accent ring.

Name screenshots `check-an-appeal-<n>-<step>-<width>.jpg`. The browser pane saves each screenshot under the session's `tool-results` folder; copy it into `.verify/<run-id>/`.

## Gotchas

* The server deletes its temp copy of each photo after checking, so GET /result/{id} shows 'Your photo is not stored.' instead of the photo. A browser upload never touches the donor's file.
* The eval's sample registry is not the live registry; demo entries start with `demo-`.
* Before T3.1, cards can only be shown with a stand-in pipeline set on `app.state.pipeline` in a launcher outside the repo. That proves the page, not the checks: say so in the report.
* The checking state needs `app/intake/static/htmx.min.js`. Without it the page posts the plain form, which works but shows no checking state.
* `verify.py get` with a leading slash breaks in Git Bash, which rewrites `/` to a Windows path. Leave the slash out (`get <run> "" home`). It also cannot save binary bodies such as photos.
