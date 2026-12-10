# Give safely

Every result ends with a give safely button that sends the donor to the original fundraiser, a charity's registered website, or a reviewed LaunchGood campaign. Never to a link from the appeal (E33). Not built yet (T3.3).

## Sub-features

* Button names where it goes (original page, charity site, reviewed campaign).
* Tap goes through `/give/{id}`, which redirects and adds one to `give_taps`.
* A copy result sends the donor to the original page, not the copier's link.

## How to get to it

Check an appeal, then tap the give safely button under the result.

## Driving it with the browser pane

To write when T3.3 lands: tap the button, record the final URL, and confirm the `give_taps` count went up by one (read it through the stats page, not the database).

## Gotchas

* Demo entries link only to reserved example domains or our own site.
* If the database is late, the button links straight to the URL and there is no count to check.
