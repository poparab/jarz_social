# Compatibility route for the old Jarz Studio API (temporary)

On switch day the old server (`erp.orderjarz.com/review/api/`) is switched off. Scripts in the marketing repo still call
it (`st_api.py`, `refapi.py`, and a few direct callers). This route answers those calls from the new Studio, unchanged,
until the scripts are moved to the new `service.*` API. **Delete this folder, `api/compat.py` and the tests after that.**

* Entry point: `jarz_social.api.compat.dispatch` (whitelisted, `allow_guest`, token-checked).
* Logic: `services/studio/compat/` (no import from `jarz_social.api`; the layering test holds).
  `translate/` is pure (new DocType rows in, old JSON out; one module per kind); `reads.py`, `writes.py` hold one handler
  per old path; `table.py` is the path table; `run.py` is token, acting user, error shape.
* Tests: `jarz_social/tests/studio/compat/` (synthetic data only). Parity with the recorded old answers:
  `scripts/studio-rebuild/parity_compat.py` in the marketing repo (private data stays there).

## Switch on (web server and site config)

nginx, once:

```
location /review/api/ {
    rewrite ^/review/api/(.*)$ /api/method/jarz_social.api.compat.dispatch?path=$1&$args break;
    proxy_pass http://<frappe-backend>;   # keep the Host header of the site; method, body and headers are passed untouched
}
```

* The method (GET or POST), the JSON body (a dict, or a list for `admin/items`) and the `X-Review-Token` header go through
  unchanged; the route reads the raw body itself. The query string is appended by `$args`.
* The answer is the old JSON with no `message` wrapper and the old status code. An error is `{"error": "<sentence>"}`
  (what `st_api.py` printed as the error text).
* Site config (`site_config.json`): `studio_compat_token_sha256` = hex SHA-256 of the old admin token (the token itself is
  never stored; unset = the route refuses everything with 503). Generate it with
  `python -c "import hashlib,sys;print(hashlib.sha256(sys.stdin.read().strip().encode()).hexdigest())"` and paste the token
  on stdin.
* Studio Settings: `service_user` must name a user that holds the Studio Service role (the same user as `studio-bot` is fine).
  Every call runs as that user (`frappe.set_user`, restored afterwards), so every role rule of the new system applies, and
  Shadow mode refuses every write (423) while reads still answer. Nothing about the caller is read from the request.
* Failed tokens are counted per address (10 in 10 minutes, then 429).

## What is carried

Inventory of 25 Nov 2026: every old path and method that a script in the marketing repo really calls (st_api / refapi
callers and direct HTTP, found by reading each candidate script; server code, the old web apps, the test files and
`studio-rebuild` do not count). **64 paths: 18 reads, 25 writes, 21 admin.** The route answers all 64; some answer
"do this in the app".

| group | path | call sites | calling scripts | answer |
|---|---|---:|---|---|
| read | GET `cx/rules` | 3 | checks.py, rules.py | answered |
| read | GET `cx/state` | 10 | apply_certain.py, argon_remake_picks_2026_11.py, file_flow_refs.py, fix_shots.py, mango_shoot_2026_11_07.py, next48.py, read_creative.py, reconcile.py, used_check.py, write_live.py | answered, partly: items, events, shoots, shots, prep, flavours, rules; `metrics` and `trial` are empty |
| read | GET `prep` | 1 | seed_cx.py | answered |
| read | GET `ref` | 11 | adlib.py, argon_remake_picks_2026_11.py, cw.py, daily.py, file_egypt_ads.py, merge.py, ref_analysis.py, ref_intake.py, ref_tag.py | answered |
| read | GET `st/calendar` | 19 | apply.py, checks.py, dup.py, ig_feed.py, ig_story.py, ig_trial.py, next48.py, read_creative.py, scene.py, sun15_swap.py, swap_apply.py, trial_vs_paid.py, tt_publish.py | answered, partly: posts, tasks (todo), shoots, rounds, moments in the old shape; `paid` is empty |
| read | GET `st/checks` | 1 | next48.py | answered |
| read | GET `st/drift` | 1 | reconcile.py | answered |
| read | GET `st/gate` | 3 | ig_feed.py, ig_trial.py, tt_publish.py | answered |
| read | GET `st/launches` | 1 | next48.py | answered |
| read | GET `st/match-candidates` | 1 | reconcile.py | answered, partly: the day's slots; `candidates` is empty |
| read | GET `st/paid` | 2 | golden_set.py, trial_vs_paid.py | answered, partly: ads and rounds; queue is the queued ads, `ranking` is empty |
| read | GET `st/piece` | 6 | checks.py, finish.py, golden_set.py, ig_trial.py, studio_write.py, sun15_swap.py | answered |
| read | GET `st/pieces` | 1 | golden_set.py | answered |
| read | GET `st/posted-pieces` | 1 | used_check.py | answered |
| read | GET `st/posts` | 1 | caption_check.py | answered |
| read | GET `st/shows` | 3 | finish.py, next48.py, read_creative.py | answered |
| read | GET `state` | 3 | read_creative.py, reconcile.py, used_check.py | answered, partly: library items (versions and assets); votes and team are empty |
| read | GET `story` | 1 | story_inbox.py | answered |
| write | POST `cal/update` | 1 | move_mango_2026_11_08.py | do this in the app |
| write | POST `cx/event/archive` | 1 | apply_certain.py | do this in the app |
| write | POST `cx/event/update` | 1 | apply_certain.py | do this in the app |
| write | POST `cx/item/add` | 1 | argon_remake_picks_2026_11.py | answered |
| write | POST `cx/item/update` | 3 | apply_certain.py, argon_remake_picks_2026_11.py, mango_shoot_2026_11_07.py | answered |
| write | POST `cx/prep/add` | 2 | load_plan.py, mango_shoot_2026_11_07.py | answered |
| write | POST `cx/rule/add` | 2 | rules.py | answered |
| write | POST `cx/rule/archive` | 1 | rules.py | do this in the app |
| write | POST `cx/shoot/add` | 1 | mango_shoot_2026_11_07.py | answered |
| write | POST `cx/shoot/archive` | 1 | mango_shoot_2026_11_07.py | answered |
| write | POST `cx/shoot/update` | 1 | mango_shoot_2026_11_07.py | answered |
| write | POST `cx/shot/add` | 1 | mango_shoot_2026_11_07.py | answered |
| write | POST `cx/shot/update` | 4 | file_flow_refs.py, fix_shots.py, mango_shoot_2026_11_07.py, write_live.py | answered, partly: setup, text/what, ar, en, len_s, ord, brief; `note` and `done` are refused |
| write | POST `ref/add` | 1 | argon_remake_picks_2026_11.py | answered |
| write | POST `ref/update` | 6 | file_flow_refs.py, link_remakes.py, merge.py, write_live.py | answered, partly: intake-owned fields in `set`; status, notes and `made` are refused |
| write | POST `st/piece/add` | 1 | post_bx.py | answered |
| write | POST `st/piece/approve` | 1 | post_w.py | do this in the app |
| write | POST `st/piece/set` | 3 | finish.py, post_w.py, studio_write.py | answered, partly: all piece fields except stage, archive and park (refused); `flag`/`score` answer a warning |
| write | POST `st/piece/version` | 6 | finish.py, post_b2.py, post_bx.py, post_g.py, post_w.py, studio_write.py | answered, partly: answers OK when the file is already a version of that piece; anything else is refused (no upload by old id) |
| write | POST `st/post/set` | 12 | ig_feed.py, ig_trial.py, post_b2.py, post_g.py, post_w.py, sun15_swap.py, tt_publish.py | answered, partly: caption, note, post_how, owner, piece, channel, date and time; `status: posted/skipped` is refused |
| write | POST `st/read/set` | 2 | ig_trial.py | answered, partly: 72-hour read only; day-4/day-7 ad reads are refused |
| write | POST `st/task/media` | 8 | apply.py, ig_story.py, swap_apply.py | do this in the app |
| write | POST `st/task/set` | 7 | apply.py, ig_story.py, swap_apply.py | answered, partly: creating a todo only; editing, ticking, story and prep kinds are refused |
| write | POST `st/verdict/add` | 6 | finish.py, post_b2.py, post_bx.py, post_g.py, post_w.py, studio_write.py | answered |
| write | POST `story/update` | 1 | story_inbox.py | answered, partly: cat, flavour, note; `status` is refused |
| admin | GET `admin/calkeep` | 1 | post_cal_2026_11.py | answered |
| admin | GET `admin/cx/export` | 3 | caption_check.py, load_plan.py | answered |
| admin | POST `admin/cx/items` | 2 | load_plan.py, seed_cx.py | answered |
| admin | GET `admin/cx/launch-guard` | 1 | daily_run.py | answered |
| admin | POST `admin/cx/metrics` | 1 | cx_metrics.py | do this in the app |
| admin | POST `admin/cx/ref/feas` | 1 | ref_feas.py | answered |
| admin | POST `admin/cx/shoots` | 2 | load_plan.py, seed_cx.py | answered |
| admin | POST `admin/delete` | 1 | post_cal_2026_11.py | do this in the app |
| admin | GET `admin/export` | 20 | caption_check.py, close_old_versions.py, close_replaced.py, cx_metrics.py, export.py, keep_only_batch.py, link_remakes.py, move_mango_2026_11_08.py, pick_review.py, post_b2.py, post_batch.py, post_cal_2026_11.py, post_round.py, post_versions.py, post_w.py, ref_feas.py, retire_verdict.py, seed_cx.py, tidy.py | answered, partly: items and story; refs and people are empty |
| admin | POST `admin/items` | 2 | post_batch.py, post_cal_2026_11.py | answered, partly: answers `{ok, count}`. A file URL on the media CDN (`<cdn>/review/...`) is accepted (its Studio Media row is found by key or made); any other host is refused. A `piece_id` (or a group that is a version group) adds a version; no piece and no group (or a group equal to the item id) is a library item, a Studio Asset per file. Replayed for 10 minutes |
| admin | POST `admin/patch` | 14 | clean_patch.py, close_old_versions.py, close_replaced.py, keep_only_batch.py, move_mango_2026_11_08.py, post_b2.py, post_batch.py, post_origs.py, post_round.py, post_versions.py, post_w.py, retire_verdict.py, tidy.py, used_check.py | answered, partly: `hide`, `tags`, `xnote`, `note`, `theme`, `route`, `verdict`+`verdictWhy`+`sell`+`pct` and `shows`; any other field refuses the whole batch |
| admin | POST `admin/ref/delete` | 1 | link_remakes.py | do this in the app |
| admin | POST `admin/ref/note` | 1 | ref_analysis.py | do this in the app |
| admin | POST `admin/ref/upsert` | 12 | daily.py, file_egypt_ads.py, file_flow_refs.py, fill_images.py, link_remakes.py, merge.py, ref_intake.py, ref_tag.py, refapi.py, seed_post.py | answered |
| admin | POST `admin/st/build` | 1 | st_migrate.py | do this in the app |
| admin | POST `admin/st/gate/attest` | 1 | post_w.py | answered |
| admin | GET `admin/st/report` | 1 | st_migrate.py | answered, partly: answers 400: the migration is finished |
| admin | POST `admin/st/review/tick` | 1 | ig_feed.py | do this in the app |
| admin | POST `admin/status` | 8 | clean_patch.py, close_old_versions.py, close_replaced.py, keep_only_batch.py, post_batch.py, post_round.py, retire_verdict.py, tidy.py | answered, partly: `open` / `closed` set the rating window of a file (`rating_open` of its Version, or of its library Asset); nothing else |
| admin | POST `admin/today` | 5 | checks.py, daily_run.py, ig_feed.py, runner.py, trial_vs_paid.py | answered |
| admin | POST `st/admin/shows` | 2 | finish.py, read_creative.py | answered |

Old ids are the new `legacy_id`; a new object without one answers with its new name. Reads translate stored rows; what the
new system derives itself (machine gate, calendar checks, drift) is asked of the new services and reshaped.

### Not carried (no script calls them)

`vote`, `people`, `people/role`, `admin/people`, `admin/movevotes`, `story/upload`, `story/thumb`, `download/<id>`,
`save`, `download-set`, `today`, `today/tick`, `today/log`, `prep/add|update|seed`, `cal/hist`, `trial` (GET and POST),
`ref/comp`, `ref/comp/add|remove|restore`, every `st/*` path not in the
table (`st/today`, `st/changes`, `st/recent`, `st/meta`, `st/shoots`, `st/shoot`, `st/unconfirmed`, `st/claims`,
`st/review/stats`, `st/review/tier`, `st/frame/vote`, `st/piece/park`, `st/piece/send-back`, `st/actual/link`,
`st/moment/move`, `st/launch/set`, `st/shoot/set`, `st/shot/add|set`, `st/ref/link`, `st/ad/set`, `st/admin/captions`,
`st/admin/actuals`), `admin/st/switch`, `admin/st/review/pilot`, `cx/events`, `cx/flavours`, `cx/hist`, `cx/log`,
`cx/event/add`, `cx/flavour/*`, `cx/item/archive`, `cx/prep/update`, `cx/rule/update`, `cx/ref/*`, `cx/variant`,
`cx/approve`, `admin/cx/events|flavours|migrate`, `tiktok/*`. They answer the old 404. The old browser apps
(`scripts/team-review/content/*.js`, the Review Room page) are not scripts and are not served.

### Old behaviours that now answer "do this in the app" (HTTP 403, `{"error": "..."}`)

Approve (`st/piece/approve`), setting a stage by hand, archiving or parking a piece, marking a post posted or skipped,
day-4 and day-7 ad reads, editing or ticking a task, story and prep tasks and `st/task/media`, a reference's status, notes
and remakes, a shot note or tick, story status (used / skipped), the review and rating fields of `admin/patch`, deleting (`admin/delete`, `admin/ref/delete`), reference analysis notes
(`admin/ref/note`), metrics by hand, rebuilding from the old tables, the veto timer, calendar moves (`cal/update`), moments
and events (`cx/event/*`), archiving a rule value. Each message names the new way.

### Scripts the route cannot serve (move them by hand before switch day)

* `scripts/team-review/reference/refapi.py` `upload()` (used by `seed_post.py`, `fill_images.py`, `ref_intake.py`): ssh and 16
  parallel `scp` into the old server's `/home/ubuntu/review/media/<folder>/`. There is no such folder any more: upload
  through the media flow (`media.begin_upload` / `complete_upload`) and pass the `image_url` of the Studio Media row.
* `scripts/team-review/server/post_batch.py`, `scripts/team-review/content/shot_briefs/file_flow_refs.py`: scp into the old
  media folder, then `admin/items` / `admin/ref/upsert`. `admin/items` accepts the CloudFront / media-flow URLs (see below). The
  replace step of `post_batch.py` (`admin/status` closed, then `admin/patch` with `hide`, `tags`, `xnote`) works.
* `scripts/video-edit/founder_trial_v2/qc_pack.py`, `founder_trial_v3/qc_pack.py`: host, key and remote folder constants point
  at the old server.
* `scripts/jobs/runner.py` runs inside the `review-jobs` container on the old server; it must be re-hosted (its API calls
  are served here, its container is not).
* Plain GETs of `/review/media/...` and `/review/media/story/...` (`ig_trial.py`, `local_sheets.py`, `pick_review.py`,
  `link_remakes.py`, `build_page.py`, `build_plan.py`, `dup.py`): static files on the old server. The route does not serve
  them; point those readers at the CDN urls of the Studio Media rows.
* `scripts/tiktok/tt_publish.py` prints a `/review/api/tiktok/connect?s=<token>` link for a browser: not carried.

## `admin/items`: files by URL, library items

* A file entry (`a`, or `p` when there is no `a`) is found by its `s3_key` / `cdn_url`. When no row exists the URL must start
  with Studio Settings `media_cdn_base` + `/review/`; the key is then `review/...` and passes the importer's rules
  (`migrate/media_keys.py`): nothing empty, no `..` or `.` segment, no `//`, no query, fragment, space or backslash. The row is
  made once (kind from the entry's `k` or the extension, as the importer does; `w`, `h`, `l`, `t`, `p` carried; `storage`
  `s3`, `source` `upload`). `t` and `p` must be on the CDN too. Anything else answers 403 naming the item.
* The item's piece: `piece_id` / `piece`, else the piece of the version group `group`. No piece named and no group (or a group
  equal to the item's own id, which `post_batch.py` always sends) is a library item: one Studio Asset per file, its kind from
  `migrate.transform.versions.asset_kind` (`lib` kitchen / template / calendar, a `story` tag, else Old creative), title, tags,
  theme, note; its `legacy_id` is the item id (`<id>#1`, ... for more files). Posting it again changes nothing. A group that is
  not the item id and names no version stays a 400.
* The answer is the old one: `{"ok": true, "count": <items sent>}`.

## `admin/patch`

Accepted `set` keys, applied through `versions_api.set_meta` (the fields a locked version may still change, so a Version that
is locked, approved or posted can take them) or, for a library item, `assets_api.update`: `hide` (`hidden`), `tags` (replaces the
whole list, as the old patch did; the old export showed `tags` and `xtags` merged, and so does this one), `xnote` (`team_note`),
`note` (`rate_prompt`), `theme`, `route` (`ad_route`; `ads` is `ads + feed`, `library` and empty clear it). For a library item only
`hide`, `tags` and `theme`. Also `verdict`, `verdictWhy`, `sell`, `pct` and `shows` on a version. Every other key (status, review,
rating, stage, files, order, votes...) answers 403 naming the Studio app and nothing in the batch is applied. No role of the
service user was widened: nothing here can approve, send back, rate or move a piece.

## Rating windows

`admin/status` `{item, status: open|closed}` sets `rating_open` of the Version (a locked version may still change it) or of the
library Asset with that old id. Unknown item: 404 (the old server answered ok for any id). Hiding and withdrawing are not this call.

## Sound files (listen-back)

`media.begin_upload` accepts `audio/ogg`, `audio/opus` (`.opus`), `audio/wav`, `audio/x-wav`, `audio/vnd.wave`, `audio/mp4`,
`audio/x-m4a`, `audio/m4a` (`.m4a`), `audio/mpeg`, `audio/mp3`. Only a user with the Uploader or Service role, only with
purpose `asset` (what `qc_pack.py` sends), at most 25 MB. The Studio Media row has `kind = "audio"` (new option; the field that
marks it). That kind is refused for a library Asset (and its consent proof), a version (`A <kind> version takes video/image
files`), a reference image and so a post; so it never appears in the library, the rating feed or a post. It is a plain Media
row with a CDN url for the QC page to link. (Contract v1.1 adds the Service role to `media.begin_upload`, `complete_upload` and `abort_upload`; a person
role is refused audio by the service. The Uploader and the Service role are not counted against the 200-uploads-an-hour limit of
the people: it is about volume, and the scripts send hundreds of files in a run.)

## Retries (replay window)

A POST that would repeat harm on a retry is replayed: the same body (sorted JSON) to the same path with the same token
(hashed, never stored) inside 10 minutes answers the first answer and runs nothing. Only a success is kept; a failure runs again.
The store is the site cache (Redis), key `studio_compat_replay|<token hash>|<path>|<body hash>`.

* Replayed: `st/piece/add`, `cx/item/add`, `cx/shoot/add`, `cx/shot/add`, `cx/prep/add`, `st/verdict/add`, `st/read/set`,
  `admin/st/gate/attest`, `admin/items`.
* Not replayed, naturally idempotent (upsert or set by key; replaying would hide a later real change): `st/post/set`,
  `st/piece/set`, `st/piece/version`, `st/task/set` (dedupes by text), `ref/add` (id from the url), `ref/update`, `story/update`,
  `cx/item/update`, `cx/shoot/update`, `cx/shoot/archive`, `cx/shot/update`, `cx/rule/add` (a dated value is replaced),
  `st/admin/shows`, `admin/today`, `admin/ref/upsert`, `admin/cx/items`, `admin/cx/shoots`, `admin/cx/ref/feas`, `admin/patch`,
  `admin/status`. The refusals change nothing.

## Known gaps in what is answered

Shallow answers (listed in the table): `st/calendar.paid`, `st/paid` ranking, `st/match-candidates.candidates`, `cx/state`
metrics, `state` votes. The parity report lists, kind by kind, every field that differs from the recorded old answers
and why (derived on a live site, not migrated, or trimmed by the importer). Reads that call the new services (`st/gate`,
`st/checks`, `st/drift`, `admin/cx/launch-guard`) are covered by unit tests and need a staging read-through.
There is no `request_id` (the old API had none); retries are covered by the replay window below.
