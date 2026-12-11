# Contract note: Studio data jobs API (branch studio/jobs-api)

Additive only; a new group `jobs`, written against contract 1.13 (main). `studio/rc-backend` is at 1.14: when the two merge, keep both blocks (the jobs block in `check_fixtures.py` sits between `# ==== BEGIN studio-jobs-api` and `# ==== END studio-jobs-api ====` right after `ENDPOINTS`, so it moves as one piece; take the highest `CONTRACT_VERSION`). Apply to `systems/studio-rebuild/API_CONTRACT.md` and `contract/check_fixtures.py` in the Jarz marketing repo (the vendored copy in `jarz_social/tests/studio/contract/` already has the block and the four fixtures `jobs.*.json`).

## Why

Abdelrahman, 11 Dec 2026: every change Claude makes to Studio data passes the API, so the rules bind Claude too. One-off data fixes (re-stage, backfill, migration) no longer run as `bench execute` / `remote_exec` scripts. They are registered jobs: a preview first, a logged apply. Code work (features, rules, screens) still goes through git, staging and an approved release.

## Endpoints

| Endpoint | Method | Who | Result |
|---|---|---|---|
| `jobs.list` | GET | F L V | `[Job]` |
| `jobs.preview` | POST, `request_id` | F L V | `JobRun` (mode `Preview`) |
| `jobs.apply` | POST, `request_id` | F V (V only for `bot_after_preview` jobs) | `JobRun` (mode `Apply`) |
| `jobs.runs` | GET | F L V | `Page<JobRun>`; filters `job`, `mode`, `limit`, `after` |

`jobs.runs` follows the contract's rule that V may call every non-personal read, so V is on it too. Preview and apply are writes: refused in Shadow mode (`SHADOW_MODE`). The contract rule "V never calls a person's write" has two named exceptions now: `jobs.preview` and `jobs.apply`.

Parameters: `jobs.preview(job, params, request_id)`, `jobs.apply(job, params, preview_run_id, request_id)`, `jobs.runs(job?, mode?, limit?, after?)`. `params` is an object (or JSON string) the job's schema accepts.

## Rules of apply

1. `preview_run_id` is needed: a finished preview (`mode` Preview, `status` Done) of the same job, with the same params, made within the last 2 hours by anyone (`valid_until` on the preview says when). Otherwise `VALIDATION` (`preview_run_id` or `params`), `NOT_FOUND` for an unknown id.
2. `apply_policy`: `bot_after_preview` lets V apply after a matching preview; `founder` lets only the founder role apply (`NOT_PERMITTED` for V). F may always apply.
3. The dry run is repeated inside the apply. If it finds any item the preview did not list, the apply is refused (`VALIDATION` on `preview_run_id`, "Preview again"). Fewer items is fine.
4. A job that finds more than its `max_items` can be previewed (items cut at `max_items`, `truncated: true`) but is never applied (`VALIDATION` on `params`).
5. A job that raises leaves a `Failed` row (apply rows link their preview) and the error goes out as `SERVER_ERROR`; what the job wrote is rolled back by the job's own transaction.

## Shapes (`check_fixtures.py`)

`Job`: `key`, `title`, `description` (worded in the caller's language), `apply_policy` (`bot_after_preview` | `founder`), `max_items`, `params` (`[JobParam]`: `name`, `type` str/int/float/bool/date, `required`, `default?`, `choices?`).

`JobRun`: `run_id`, `job`, `job_title`, `mode` (`Preview` | `Apply`), `status` (`Done` | `Failed`), `by`, `at`, `params`, `counts`, `item_count`, `items` (`[{id, ...}]`, cut at `max_items`), `truncated`, `apply_policy`, `max_items`, `preview_run?`, `valid_until?` (previews only), `report_file?`, `error?`.

New enums: `JobPolicy`, `JobMode`, `JobStatus`.

## Registered jobs

| Key | Policy | Cap | What it does |
|---|---|---|---|
| `paid_only_restage` | `bot_after_preview` | 200 | `services/studio/paid_only_restage.run`: Paid only pieces at To edit whose gates pass move to In review |

A job is added in code (`services/studio/data_jobs.py`, `register(key, fn, apply_policy, max_items, params)`), with `job.<key>.title` / `job.<key>.desc` lines in `words/en.py` and `words/ar.py`; that goes through a release like any code.

## Data

New DocType `Studio Job Run` (module Jarz Studio, autoname `JOB-.#####`): log of every preview and apply, read-only in Desk (System Manager, Founder, Marketing Lead may read; nobody writes by hand). Needs `bench migrate`.

## Naming

The registry is `services/studio/data_jobs.py` (not `jobs.py`: `services/studio/jobs/` is already the package of scheduled jobs).
