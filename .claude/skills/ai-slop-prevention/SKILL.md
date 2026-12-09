---
name: "ai-slop-prevention"
description: "Use when writing or changing code with an AI agent, when the same correction comes up twice, or when auditing a codebase for slop, stale patterns, comments or stray md files."
---

# AI slop prevention

Slop is code that works today but teaches the next agent the wrong thing. The cure is to make the wrong move impossible, not to ask nicely. Trust flows from the top of this pyramid down:

1. Codebase shape and lint rules (cheapest, most reliable)
2. Runtime checks: drive the app and capture proof
3. Written rules and skills, only for judgment calls
4. Human review (most expensive)

Push every fix as high up the pyramid as it will go.

## While making a change

1. **Find the current pattern.** Look in the feature's folder for how this is done today. Copy the newest pattern that passes lint. If two patterns compete, ask which one is current before copying either.
2. **Stay in one feature folder.** Keep the change inside the folder of the feature you are working on. If it needs edits in other features, stop and say which ones and why before making them.
3. **Respect boundaries.** Import only what the lint and boundary config allow. When a ban blocks you, use the approved wrapper its error message names.
4. **Let the code explain itself.** Use clear names and small functions in place of comments. Write a comment only for a non obvious reason that no rule can encode, in one line.
5. **Run the checks.** Run the repo's lint, typecheck and tests (find the commands in `package.json`, `pyproject.toml`, `Makefile` or CI config). Make the code pass the rule. Keep every rule, test and assertion as strong as you found it: a disable comment, a skipped test or a loosened assertion counts as not done.
6. **Prove behavior.** If the repo has a `verify-<app>` skill, use it to drive the feature like a user and capture evidence. Otherwise state plainly what you did not verify.
7. **Report.** State what changed, which checks ran, the evidence, and anything unverified.

Done means: checks green with no rules weakened, the change sits in one feature folder (or the user approved more), and behavior is proven or the gap is named.

## When the user corrects you

A correction that could happen again is a missing rule. Fix the code, then propose the highest layer that would have prevented it:

- a lint rule whose message says what to do instead and why
- an API change that makes the wrong call impossible (for example, a wrapper that is the only allowed import)
- a boundary rule that blocks the import

Propose it, and add it once the user agrees. A one time fix stays a one time fix: it lives in the code and the commit message.

## Documentation discipline

Create or edit markdown files (READMEs, notes, rules, `CLAUDE.md`, `AGENTS.md`) only when the user asks. Put durable guidance in lint messages, types and tests, where it is checked on every run. When you think a doc is needed, say so in your reply and let the user decide.

## Lint rule recipes

Every lint message answers two things: what to use instead, and why.

TypeScript or JavaScript, in `eslint.config.js`:

```js
export default [{
  files: ["src/features/**"],
  rules: {
    "no-restricted-imports": ["error", {
      paths: [{ name: "axios", message: "Use src/lib/http instead. It adds retries, timeouts and auth." }],
      patterns: [{ group: ["**/server/**"], message: "UI code cannot import server code. Call the API client instead." }]
    }]
  }
}];
```

Python, banned imports with Ruff in `pyproject.toml`:

```toml
[tool.ruff.lint]
extend-select = ["TID251"]

[tool.ruff.lint.flake8-tidy-imports.banned-api]
"requests".msg = "Use app.http.client instead. It adds retries and timeouts."
```

Python, layer boundaries with import-linter in `.importlinter` (run with `lint-imports`):

```ini
[importlinter]
root_package = app

[importlinter:contract:ui-no-db]
name = UI does not import the database layer
type = forbidden
source_modules = app.ui
forbidden_modules = app.db
```

## Auditing a codebase for slop

When asked to audit, look for these and report each with file paths:

- **Competing patterns**: two or more ways of doing the same thing. Name the one to keep.
- **Dead examples**: old code agents might copy. Propose deleting or migrating it.
- **Repeated review fixes**: the same correction in git log or PR comments. Each is a lint rule candidate.
- **Stale comments**: comments that disagree with the code. Propose deletion or a lint rule.
- **Doc sediment**: markdown that restates code or config, or turned a one time fix into a permanent rule.
- **Missing boundaries**: imports that cross layers or features.

Rank findings by how often an agent will hit them. Fix in this order: lint rules for the top recurring mistakes, then delete dead examples, then add a `verify-<app>` skill.