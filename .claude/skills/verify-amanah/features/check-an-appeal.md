# Check an appeal

A donor pastes an appeal's text (and optionally its photos) and gets one result: verified match, copy with different payment details, registered charity, or no match found. Not built yet (T3.1 pipeline, T3.2 page).

## Sub-features

* Paste text only, photo only, or both.
* Result card: the result, up to three reasons, the matched fundraiser when there is one.
* Fail closed: a slow or broken check never gives a verified result.
* Wording never says scam, fraud or fake.

## How to get to it

Open the home page, paste the appeal into the text box, optionally add photos, tap Check. A checking state shows, then the result card.

## Driving it with the browser pane

To write when T3.2 lands: the exact field and button names, and one example per result. Use the eval cases as inputs (`eval/test_set/cases.json`: a copy, a real appeal, an unknown one) and save a screenshot of the paste screen and of each result card.

## Gotchas

* The server deletes its temp copy of each photo after checking, so GET /result/{id} shows 'Your photo is not stored.' instead of the photo. A browser upload never touches the donor's file.
* The eval's sample registry is not the live registry; demo entries start with `demo-`.
