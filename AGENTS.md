# Amanah

## Gate command

Run this before calling anything done. The pre commit hook runs the same command.

```
uv run bash -c "ruff check . && ruff format --check . && lint-imports && pyright && pytest -q && python eval/run_eval.py"
```

Never weaken a rule. A disabled lint rule, a skipped test, a `# type: ignore` or a loosened threshold means the task is not done.

## Folder map

One feature per folder. Stay inside the folder of the feature you are changing.

```
app/
  main.py        FastAPI app, routes wired here only
  pipeline.py    extract, checks with time budgets, verdict
  intake/        web.py, whatsapp.py, ratelimit.py
  extract/       schema.py, llm.py, regex.py
  checks/        image.py, story.py, payee.py, link.py, charity.py, signals.py
  verdict/       rules.py, templates.py
  give/          router.py
  registry/      models.py, seed.py, vetter.py, data/*.json
  jobs/          worker.py
  stats/         routes.py
  shared/        config.py, db.py, http.py, logging.py
eval/            test_set/, run_eval.py
tests/
```
