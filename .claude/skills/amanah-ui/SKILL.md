---
name: "amanah-ui"
description: "Use before designing, building, restyling or reviewing any screen of Amanah: the web check page, the result card, give safely, the stats page or the WhatsApp replies. Covers research, components, the donor journey and proof in Chrome."
---

# Amanah UI

A donor arrives worried, often on a phone, with an appeal pasted from a group chat. The page has one job: give a clear answer fast and point to a safe way to give. Every choice below serves that.

## 1. Start from Daybreak

Amanah follows Daybreak, Rayyan's design system on claude.ai, in its `light` theme. The values Amanah uses live in `app/shared/web/static/tokens.css`, so read that file first and write no colour, size or font anywhere else. Pages are quiet paper. The one picture is the scene of a well behind the opening headline: the part of it around the well is the demo entry's picture, shape for shape, because the story shrinks one into the other. `mark` is only for the part of an appeal that differs. Headlines are the serif at weight 400, never bold or italic. Labels are sentence case, and no small label stands above a heading. Mono is only for addresses, figure captions and numbers.

## 2. Research before you draw

Before designing a screen, study at least three live references online and write what you take and what you leave in the PR body:

* flows that answer a worried person quickly, such as GOV.UK service patterns, bank fraud checkers and shipment trackers
* donation and checkout flows that remove steps
* the component sources in Daybreak's `Sources.md`

Take behavior, not looks. Never copy a brand's look, name or art.

Start from `references.md` in this folder. It holds the sites already studied, the numbers measured on them, what Amanah takes and leaves, and how to repeat the study with REA. Add to it when you study a new site.

## 3. Components

Use Daybreak components first. When one is missing, port it from a source in its `Sources.md`, rebuild its styling from `tokens.css`, and say in the PR so Rayyan can add it to Daybreak. Pick components that make the answer easier to read, not ones that decorate. Group with space and hairlines, not boxes in boxes, and use no glass, glows or gradient text. Keep one loud moment per screen: the scene on the opening, the verdict on a result.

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
