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
