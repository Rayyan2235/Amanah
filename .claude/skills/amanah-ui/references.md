# Reference study for Amanah's screens

Studied on Dec 10, 2026. Read this before designing or restyling a screen, then add your own references for the screen in hand (SKILL.md, section 2). Every item here is a behavior to rebuild from Kiln tokens. Nothing here is a look, a brand or an asset to copy.

## How the sites were studied

* The list came from three places Rayyan gave: the Awwwards UI design gallery, Spell UI's "10 websites with great UI" article, and the awesome-claude-design collection. More sites were added for Amanah's own job: tools that take one input and give an answer, and pages that take a donation.
* Each public home page was opened in a separate, empty Chrome profile. REA (`rea-agents`, the `inspect-web-page` and `capture-web-screenshot` commands) recorded the page structure, the scripts and a screenshot.
* REA does not report computed styles or motion. A small script read those from the same tab: type sizes, button and field shapes, the most used transition times and easings, loaded fonts, and the count of reduced motion rules.
* One site (Every.org) answered the empty browser with a bot check. It was left out. Never try to get past a bot check.

## What the numbers say

| Site | Headline | Buttons and fields | Motion |
|---|---|---|---|
| Linear | 44px, weight 590 | Pills, 32 to 40px tall | 150ms on most elements, 160ms `cubic-bezier(0.25, 0.46, 0.45, 0.94)`, 69 reduced motion rules |
| Notion | 80px, weight 500 | Pills, 44px tall. Cards: 12px radius, 1px border, no shadow | 200ms, 31 reduced motion rules |
| Stripe | 48px, weight 300 | 4px radius, 48px tall | 300ms `cubic-bezier(0.25, 1, 0.5, 1)` |
| Wise | 88px, weight 800 | Pills, 48px tall. Cards: 10px radius, 1px border, no shadow | 150ms ease-in-out, 27 reduced motion rules |
| Claude | Serif, 56px, weight 400 | 8px radius | 37 reduced motion rules |
| Yendo | Serif, 64px, weight 700, over a photo | One white pill, 43px tall | 200 to 300ms |
| Mercury | 108px, weight 500 | Field and button joined in one pill, 46px tall | 300ms `cubic-bezier(0, 0, 0.2, 1)` |
| Have I Been Pwned | Wordmark | Field (59px tall) joined to its button | 200ms, 16 reduced motion rules |
| VirusTotal | Wordmark | Three tabs over one field | Almost none |
| GiveDirectly | 40px, weight 700 | 4px radius, 40px tall | 200ms |
| GOV.UK (check MOT history) | 48px, bold | One green Start button | None at all, 14 reduced motion rules |
| Resend | Serif display, 96px, weight 400 | 4px radius | 150 to 200ms `cubic-bezier(0.4, 0, 0.2, 1)` |
| Family | 68px, weight 500 | 6px radius | 200ms, `cubic-bezier(0.19, 1, 0.22, 1)` |

Also opened: GoCardless, GiveWell, charity: water, Spell UI, Monument (Awwwards site of the day on Dec 10) and LaunchGood campaign pages.

Two things follow from the numbers:

* Kiln's `--dur-quick` (180ms) and `--ease-out` sit inside the range every one of these sites uses for hover and state changes (150 to 300ms). Add no new durations or easings.
* The sites that people trust with money or safety (Wise, GOV.UK, Have I Been Pwned, Linear, Claude) all carry many reduced motion rules. Every motion Amanah adds needs one.

## Take

Each row names the source, the behavior, and where it goes in Amanah.

### The check page

1. **The tool is the hero.** Wise puts a working calculator in the first screen. GiveDirectly puts the amount form there. Have I Been Pwned, Mercury and VirusTotal put the field there, and VirusTotal's whole tool fits one screen. For Amanah: the headline and the appeal field both show in the first screen at 375 by 812 and at 1280 by 695. The star backdrop is a short strip above them, never a tall block that pushes the field down.
2. **One composer for every kind of input.** VirusTotal offers File, URL and Search as tabs. Amanah's rule is one input with no choice before the check, so take the idea and drop the tabs: one sheet holds the text area, an "Add a screenshot" button inside the sheet, and the submit pill. A screenshot can also be dropped on the sheet or pasted from the clipboard. Each added screenshot shows as a small thumbnail with a remove button and its file name as the accessible name. The browser's own file control is hidden but still works by keyboard.
3. **Field and action in one frame.** Have I Been Pwned and Mercury join the field to its button, so the eye reads them as one act. For Amanah: the submit pill sits inside the composer sheet, bottom right on wide screens and full width on phones.
4. **One reassurance line under the button.** Yendo sets "Checking your offer does not impact your credit score" right under its button. Amanah's line is already true and specific: no sign in, and the screenshot is deleted right after the check. Keep it directly under the pill, and add nothing to it.
5. **A short list with one bold fact per line.** Yendo's hero list and Wise's result rows each put one bold figure in a plain sentence. For "How it works": each row leads with one real fact in bold, such as the 30 second limit, the count of fundraisers we compare against, and no sign in. Use only numbers the app can prove.
6. **Examples as chips.** Notion uses small pills for choices. Show "Try an example" as three Kiln Tags that submit, not as links inside a sentence.

### While the check runs

7. **Real elapsed time.** The wait is up to 30 seconds. Show a mono counter of seconds passed beside the limit, with the moving bar that exists now. It is a real number, which Kiln prefers to decoration.
8. **Say what is being compared, not which step finished.** List the four things being compared (photos, story, payment details, links) as plain rows. The server answers once, so the page must never tick a row as done. A made up step is an invented fact.
9. **Hold the layout.** Linear settles content in 150ms and never jumps. Keep the composer visible and reserve the card's space, so the answer does not push the page around. Swap the card in with the browser's view transition where it exists, and with no motion where it does not or when reduced motion is on.

### The result card

10. **Color only for meaning.** Linear keeps structure gray and spends color on status. On the card, only the band, the status tag and the "Different" dot carry color, and each also has words and an icon.
11. **The answer, then the action, in the first screen.** Have I Been Pwned shows its answer right under the field on the same page. On a phone the order is: status label, headline, give safely pill, then the comparison, then the reasons. The headline is the one loud moment, in the display face.
12. **Comparison as rows with the difference marked.** Wise's result is rows of a label and one bold value. On phones, show the payee comparison as two rows ("This appeal pays to", "The verified fundraiser pays to") before any photos. When both payees are the same kind (two web addresses, or two masked bank accounts), mark the characters that differ in bold with an `accent-fill` background, beside the "Different" tag, so a swapped digit is visible at a glance and never by color alone. When the kinds differ (a bank account against a web address), show the "Different" tag only. Never show more of a payee than the card already shows (E44). The marked spans are built on the server and tested.
13. **The button says what happens.** GiveDirectly's button names the result of pressing it. The give pill already names the destination. Keep the host in mono under it.
14. **Details on request.** Notion shows the core first and lets people go deeper. Put "How we checked" in a native `details` element under the reasons. It needs no script.
15. **Send the answer back to the group.** Appeals arrive from group chats. Next to "Link to this result", add a copy button that confirms in words ("Copied"), and a "Share on WhatsApp" link that opens WhatsApp with the result link. The share text comes from the templates, names no verdict, fundraiser or payee, and passes the banned word test. It is a plain link, so no outside script loads (E48). Build this only after result links use a random public id (E58): a link that can be guessed must never be made easy to pass around.

### Motion

16. **One entrance.** The card's view transition (item 9) is the only entrance. Do not reveal the verdict headline word by word: Kiln keeps WordReveal for display lines under 14 words, the verdict headlines run longer, and a safety message must never be held back.
17. **Hover and press.** Keep the pill's gap and chip nudge at `--dur-quick`. Give the thumbnails, tags and the copy button the same timing.

## Leave

* Dark canvases with glows and gradient meshes (Mercury, Stripe, Resend, Have I Been Pwned). Kiln is paper first, with no glow and no gradient.
* WebGL and video heroes (Monument runs five canvases, Family nine videos). They cost load time on a phone and add nothing to an answer.
* Ratings, download counts and press logos (Yendo). Amanah has none, and never invents one.
* Photos of people in need (GiveDirectly, charity: water). Amanah has no such photos of its own, and an appeal checker should not borrow anyone's face.
* Mascots and confetti (Family). A worried donor needs calm.
* Cookie banners. Amanah sets no tracking cookie, so it needs none.
* Sticky bars, carousels, tilt cards and smooth scroll libraries.
* Any script from another host. The page runs htmx and one small `static/app.js` of our own, and it still works with scripts turned off.
* A step by step progress that the server cannot back.

## Order of work

* **In T3.2 (PR #30), because they are already review findings:** items 1, 2 (the styled screenshot button only), 3 and 11.
* **In the design pass (T5.2), after the shell moves to `app/shared/web` (E54):** items 2 (drop and paste), 5 to 9, and 12 to 17. Item 15 waits for random result ids (E58).

Each item ships with its proof in Chrome at 375 and 1280 (SKILL.md, section 5).

## Repeating the study

1. Start a separate browser profile with a debugging port on 127.0.0.1 only. Never attach to a signed in browser.
2. Run `npx -y rea-agents list-browser-targets`, then `inspect-web-page` and `capture-web-screenshot` on the tab, from a folder outside the repo.
3. Read the computed styles from the same tab.
4. Close the browser you started. Write what you take and what you leave in the PR.
