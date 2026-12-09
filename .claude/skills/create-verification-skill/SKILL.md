---
name: "create-verification-skill"
description: "Use to set up a project verify skill so agents start the app, use it like a user and save proof of what works."
---

# Create a verification skill

Builds `.claude/skills/verify-<app>/`, a project skill that lets any agent start the app, use it the way a user would, and save proof. Adapted from Cursor's pstack `create-verification-skill`. In Cursor, use `.cursor/skills/` instead.

## 1. Read the repo, not the user

Answer these from the code before asking anything:

- **Surface**: what the user touches (web app, CLI or TUI, desktop, HTTP API, mobile, library).
- **Start**: the exact local start command, plus any env vars, services or seed data it needs.
- **Drive**: how an agent can operate it. Prefer harnesses the repo already has (Playwright, Chrome DevTools Protocol, an HTTP client, the CLI itself, a simulator).
- **Evidence**: what proof can be saved (screenshots, HTTP responses, DB rows, files written, logs).
- **Parallel**: whether two instances can run side by side (ports, DB, lock files).

Start the app now. If startup is broken, fix it first. A missing asset unrelated to the feature may be stubbed; mark it as verification scaffolding and remove it in cleanup.

Done when every bullet has an answer grounded in a file you read or a command you ran.

## 2. Write the skill

Create `.claude/skills/verify-<app>/SKILL.md` with frontmatter (name `verify-<app>`, a description naming the app plus the triggers "verify", "prove it works", "check the feature") and these sections, each using real commands from step 1:

- **Launch**: start the app and wait until it is ready (poll a URL, port or log line).
- **Doctor**: a read only health check that says whether the app is up and drivable.
- **Drive**: how to perform user actions with the harness.
- **Evidence**: how to save proof into `.verify/<run-id>/`. Go through the real user path and check side effects (the row was saved, the email was queued). Use the same doors a user uses: no test only shortcuts or backdoor endpoints.
- **Cleanup**: stop only the processes this run started, by PID. Leave `.verify/` intact.
- **Helpers**: small scripts the steps call, kept in the skill folder so every run reuses the same driver.

For a web or terminal UI, add an **Explore** section that points to the `bombadil-ui-testing` skill for random exploration against properties.

Add `.verify/` to `.gitignore`.

## 3. Seed the feature map

Create `.claude/skills/verify-<app>/features/README.md` as an index, plus one file for each of the top 3 to 5 features, named in the user's words. Each feature file has exactly these H2s:

- `## Sub-features`
- `## How to get to it` (clicks and screens, from the user's view)
- `## Driving it with <harness>`
- `## Gotchas`

The feature names become the shared vocabulary between agent and user. A journey describes what a user must be able to do; keep it at full strength even when it fails.

## 4. Prove the skill works

Run it end to end yourself: Launch, Doctor, drive one feature, save evidence, Cleanup. Then confirm the evidence files still exist after cleanup. Run Cleanup after every failed attempt too. Any step you could not run on the real target (CI, staging, a phone) gets marked "unverified" in the skill.

Done when one full run produced evidence that survived cleanup and you have shown the user the evidence paths.

## 5. Keep it alive

Tell the user: when a feature changes or a run hits a new snag, update that feature file's `Gotchas` or `Driving` section in the same change.