# Contract note: label job and runs payload (branch studio/label-job), contract 1.16

Additive only. Apply to `systems/studio-rebuild/API_CONTRACT.md` in the Jarz marketing repo (the vendored `check_fixtures.py` and the `jobs.*` fixtures already carry it).

## Changelog row (section 7 and "Changes in v1.16")

1.16, 2026-12-12: new registered data job `label_angle_hook` (founder apply, cap 200, param `rows`); `JobParam.type` gains `list`; `JobRun` gains `expired?` (true on a preview past `valid_until`); `jobs.runs` gains the optional filter `run_id`; the `pieces.update` `fields` description now lists `angle` and `hook` (accepted since 1.15). Why: the founder picked a label job (Abdelrahman, 12 Dec 2026) so angle and hook labels are set by a previewed, logged apply from his login, and an app can apply a preview run from the run's own params.

## `pieces.update` `fields` (replace the 3.5 row)

any of title, title_ar, use, series, persona, situation, layer, level, flavour_ids, no_flavour, launch_id, route, lane, batch, due_date, own_text, ad_copy, note, why, **angle, hook** (blank, or one of the fixed lists `paid_cycle.ANGLES` and `HOOK_TYPES`; else `VALIDATION` on `fields`), script (object: length, opening, screen_ar, screen_en, block, holds, notes, lines)

## `label_angle_hook`

Params: `rows` (list, required): `{piece_id, angle?, hook?, evidence?}`. A label a row leaves out is kept; blank is an error. Policy `founder`, cap 200 (the number of rows that change).
Preview `items`: `{id, piece_id, title, angle_was, hook_was, angle, hook, evidence}`. `counts`: `rows`, `changed`, `unchanged` (skipped), `errors`, `error_rows` (`[{piece_id, error}]`, first 100). Errors: value outside the list, unknown or archived piece, Rejected piece, a piece named twice (the first row counts), a row with no label. Error rows are never written.
Apply repeats the check and writes each row through `pieces_api.update` (Version log under the caller's login). Items of the apply run are the rows written.

## What an app needs to apply a preview

`jobs.runs(job?, mode="Preview", run_id?)` returns per run: `run_id`, `job`, `params` (send as they are), `item_count`, `items` (cut at the cap, `truncated`), `valid_until`, `expired`, `apply_policy`, `max_items`. Then `jobs.apply(job, params, preview_run_id=run_id)`.
