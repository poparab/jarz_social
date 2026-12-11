# Contract 1.14 (additive): restructure C backend, Drops 1 and 3 merged

Branch `studio/rc-backend` = `studio/rc-api` (Drop 1) + `studio/rc-lang` (Drop 3). `CONTRACT_VERSION` stays `1.14`. Every change is additive: a 1.13 client works unchanged. New response fields are written as optional keys (`name?: Type`) in `check_fixtures.py`, so a fixture from an older server stays valid. Needs `bench migrate` (new DocTypes and fields); the `patches/restructure_c/` migration is not in `patches.txt` and runs only on the release session's say.

Details live in the two source notes:
- Drop 3, language data: `docs/CONTRACT_NOTE_restructure_c_language.md`
- Drop 1, API: the commit messages of 21f350c and 9f922a5 (no separate note; the shapes are in the marked `v1.14` block of `check_fixtures.py`)

## New in 1.14

Drop 1 (review, library, Rate):
- Endpoints: `review.queue`, `review.item`, `pieces.library` (usage chips and `counts`), `versions.rate_defer` (new DocType `Studio Rate Defer`).
- Derived, never stored: `use_lane` (organic | paid | both), `waiting_for` (founder | creator) on pieces and versions, usage flags (`posted`, `scheduled`, `in_ads`, `ran_before`, `ready`, `not_used`) and `unused_since`.
- `inbox.to_rate` gains `batch`, `format`, `sort`, `rated_by_me`, `parked`, `deferred`; it parks creatives older than 60 days.
- `inbox.counts` gains `waiting_for_me` and `rate_open`; `today.get` gains `library_snapshot` and `pipeline_counts`; `session.me` gains `features` (Studio Settings `studio_restructure`).
- `calendar.range` leaves rounds and budget steps to F, L and V. Two new Studio rules.

Drop 3 (language):
- `Version.langs`, `lang`, `variant_group`, `siblings`; `versions.add` accepts `variant_group` and `lang`.
- `PostSummary` / `Post`: `lang` (ar | en | both), `caption_ar`, `caption_en`; `calendar.post_set` accepts them and rebuilds `caption`; old clients sending only `caption` are split server-side with the migration rule.
- Dry-run migration in `patches/restructure_c/`.

## Merge notes
`Version` carries both field sets (`waiting_for` and the language keys). `perf_outputs.json` was regenerated; both parents' keys are all present with unchanged values (additive only).

## Release additions (branch `studio/rc-release`, still contract 1.14, all optional)

Branch `studio/rc-release` = `studio/rc-backend` + `origin/main` (paid-review, posting-owner, jobs-api, share-publish). The contract is 1.14 with the jobs endpoints (`jobs.list`, `jobs.preview`, `jobs.apply`, `jobs.runs`) included. Apply to `systems/studio-rebuild/API_CONTRACT.md` in the marketing repo.

New request params (no response shape changes):
- `pieces.board` and `pieces.list`: `use` = `paid` (use includes paid: Feed + paid, Trial + paid, Paid only), `feed` (use includes feed or trial: Feed only, Feed + paid, Trial only, Trial + paid) or one exact use (case does not matter). It narrows the whole list, counts and columns included, not only the loaded cards. With `mode=paid` the two are intersected. Anything else is VALIDATION on `use`.
- `pieces.library`: `lang` = `ar`, `en` or `ar+en`, equal to the current version's `langs` (so `ar` does not include `ar+en`; a version with no file language matches none). The chip `counts` follow it, like every filter but `flag`. Anything else is VALIDATION on `lang`.
- `ideas.keep`: `use` (one of the six uses, case does not matter), checked against the idea's format (same rules as `pieces.create`), written on the new piece. Optional today. `services/studio/ideas.py` has the constant `KEEP_REQUIRES_USE = False`; set it to `True` in the release that ships the Review app (a missing `use` is then VALIDATION on `use`). A test pins both states.
- `calendar.post_set` and `service.post_set` already list `lang`, `caption_ar` and `caption_en` in their endpoint signatures and accept them (rc-lang); a test now pins that. The contract text must list them in the `post_set` request table.

Data job `restructure_c_language` (registry `services/studio/data_jobs.py`; the bench `run_language` route is no longer used):
- `apply_policy` `founder`: only the founder's login applies it; `max_items` 500 (the registry ceiling).
- Params: `step_a` (bool, default true: version langs and pairs), `step_b` (bool, default true: split captions), `batch` (int, default 400, cut to 1..500: the most records one run changes; run again for the rest, filled rows are skipped, `counts.more_to_run` says so).
- Preview `counts`: per step the numbers, `samples`, and for A `pairs_to_confirm_list` (and `group_samples`), for B `needs_a_human_split_list` (each list shows 50; the report file has all). `items` are the records it would change (`id`, `step`, ...). The full report is written to the site's `private/files` and named in `report_file`.
- Fills empty fields only, never writes `caption`, never touches `modified`.

`studio_restructure` (Studio Settings) defaults to `off` (DocType default; `session.me.features` treats a missing, blank or unknown value as off). Tests: `tests/studio/test_restructure_release.py`.
