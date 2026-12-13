---
name: "amanah-ui"
description: "Use before designing, building, restyling or reviewing any screen of Amanah: the web check page, the result card, give safely, the stats page or the WhatsApp replies. Covers research, components, the donor journey and proof in Chrome."
---

# Amanah UI

A donor arrives worried, often on a phone, with an appeal pasted from a group chat. The page has one job: give a clear answer fast and point to a safe way to give. Every choice below serves that.

## 1. Start from Tiles

Rayyan chose the look called Tiles on December 13, 2026. Its values live in `app/shared/web/static/tokens.css`, so read that file first and write no colour, size or font anywhere else. Pages are warm paper with Geist for every word: headlines at weight 600, set tight. Geist Mono is only for addresses. Green is the only button colour. `mark`, the red, is only for the part of an appeal that differs, so a form error is ink.

The one picture is a wall of glazed tiles (`wall.html`), and it always means something. One red tile: one thing differs. A whole wall: everything matches. An empty place: we do not have this piece. Never use the wall as decoration, and never red where nothing differs. No picture shows a person, drawn or photographed: that is Rayyan's rule.

## 2. Research before you draw

Before designing a screen, study at least three live references online and write what you take and what you leave in the PR body:

* flows that answer a worried person quickly, such as GOV.UK service patterns, bank fraud checkers and shipment trackers
* donation and checkout flows that remove steps
* open component libraries

Take behavior, not looks. Never copy a brand's look, name or art.

Start from `references.md` in this folder. It holds the sites already studied, the numbers measured on them, what Amanah takes and leaves, and how to repeat the study with REA. Add to it when you study a new site.

## 3. Components

Use what `app.css` already has first. When a component is missing, port it from a known source, rebuild its styling from `tokens.css`, and say so in the PR. Pick components that make the answer easier to read, not ones that decorate. Group with space and hairlines, not boxes in boxes, and use no glass, glows or gradient text. Keep one loud moment per screen: the wall on the opening, the verdict on a result.

## 4. The donor journey, without friction

* One input on the first screen. It takes pasted text, a link or a photo. No sign up, no choices before the check.
* Show progress while checks run, with the time budget, and keep the input visible.
* On a 375 by 812 phone screen, the verdict headline and the give safely action both show without scrolling, with no sticky bar. Reasons and tips follow below. The action opens the official page.
* Every verdict sentence (label, headline, reasons, tips, give label and footer) comes from `app/verdict/templates.py` (E42). Page text and intake errors live in the intake templates. Both pass the same banned word test: never scam, fraud or fake.
* Errors and timeouts say what happened and what to do next.
* Build phone first at 375 pixels wide, then check 1280. Every action works by keyboard and screen reader, with visible focus and text contrast of at least 4.5 to 1.
* Never invent stats, testimonials, partner logos or verified by text.
* Serve every asset from the app, fonts included (self hosted woff2). A donor's browser calls no other host (E48).

## 5. Prove it in Chrome

Run `verify-amanah`, then open the page in Chrome with DevTools (Claude in Chrome):

1. Drive the journey with a sample appeal for each verdict, a timeout and an error. Make the timeout by blocking or throttling the check request in DevTools, not with a debug switch in the app.
2. Take screenshots at 375 and 1280 pixels wide.
3. Read the console: no errors or warnings from the app.
4. Read the network panel: only the app's own requests, all expected codes, nothing from third party CDNs.
5. Check focus order with the keyboard and the accessibility tree for names on every control.

Save the screenshots under `.verify/<run-id>/` and list them in the PR. A screen that was not opened in Chrome is not done. For WhatsApp replies, save a transcript of each reply instead.
