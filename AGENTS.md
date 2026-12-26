# Amanah

## Gate command

Run this before calling anything done. The pre commit hook runs the same command.

```
uv run bash -c "ruff check --ignore-noqa . && ruff format --check . && lint-imports && pyright && pytest -q && python eval/run_eval.py"
```

The gate needs the pinned CLIP model in `models/clip/`, which git ignores. A new worktree has none, so copy that folder from a worktree that has it, then run `uv run python -m scripts.fetch_clip_model`: it checks the file's SHA-256 and downloads nothing when it matches. With no copy to hand, the same command downloads the 89 MB file, so ask first.

Never weaken a rule. A disabled lint rule, a skipped test, a `# type: ignore` or a loosened threshold means the task is not done. The gate enforces this: `# noqa` is ignored, `# type: ignore` is ignored, and a skipped or xfail test fails.

## Rules and what enforces them

When a correction could happen again, add the check that enforces it and a row here.

| Rule | Enforced by |
|---|---|
| Never weaken a rule | The gate ignores `# noqa` and `# type: ignore`; `tests/conftest.py` fails skipped and xfail tests |
| Use the approved wrapper for HTTP, the database, the LLM, Twilio and settings | Ruff TID251 in `pyproject.toml`, whose message names the wrapper |
| Higher layers import lower ones, never the other way | import-linter contracts in `.importlinter` |
| Lint every edit at once | `.claude/hooks/lint_changed.py`, run after each edit by `.claude/settings.json` |
| Never say scam, fraud or fake | `tests/verdict/test_banned_words.py` |
| Made up domains and emails are reserved ones | `tests/test_example_handles.py` |
| Tests open only a database on this machine | `tests/test_local_database_only.py` |
| A crash behind the safe result is a wrong answer | `eval/run_eval.py` labels it `crashed` and fails |
| No table the app never reads | `tests/shared/test_schema_tables_used.py` |
| Write the reason, not an id for notes outside the repo | `tests/test_no_vault_pointers.py` |

## Skills

Follow `.claude/skills/ai-slop-prevention` on every change. `.claude/skills/create-verification-skill` builds `verify-amanah`.

Follow `.claude/skills/amanah-ui` before designing or changing any screen or reply a donor sees. It covers research, components, a journey without friction and proof in Chrome DevTools.

## Shared contracts

Every feature codes against these. Change one only with the orchestrator's OK, in its own small PR.

* `app/extract/schema.py`: `Extracted`, `Payee`
* `app/checks/signals.py`: `Signal`, `Outcome`, `CheckName`
* `app/registry/models.py`: `RegistryEntry` (also the format of `data/*.json`)
* `app/verdict/codes.py`: `VerdictCode`

## Branches

One branch per task, named after it (`t1-6-shared`). Open a PR to `main`; CI runs the gate. Commits carry no co-author or attribution lines.

## Folder map

One feature per folder. Stay inside the folder of the feature you are changing.

```
app/
  main.py        FastAPI app, routes wired here only
  pipeline.py    extract, checks with time budgets, verdict
  intake/        web.py, whatsapp.py, ratelimit.py
  extract/       schema.py, llm.py, regex.py
  checks/        image.py, story.py, payee.py, link.py, charity.py, signals.py
  verdict/       codes.py, rules.py, templates.py
  give/          router.py
  registry/      models.py, loader.py, vetter.py, data/*.json
  jobs/          worker.py
  stats/         routes.py
  shared/        config.py, db.py, http.py, logging.py, web/ (base.html, static)
eval/            test_set/, run_eval.py
tests/
```
