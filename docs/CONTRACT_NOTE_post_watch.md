# Contract (additive, proposed 1.21): post watch and the `post_blocked` event

Why: on 20 Dec 2026 the 20:00 feed reel SP-2026-00256 (piece PC-00017) did not post. It pointed at v3 while v4 to v6 had
been added on 12 Dec, so the publisher refused it ("A newer version of the piece exists"). The stop sign sat in its
`Post.checks` for 8 days and nobody was told: the old review-jobs `checks` job that flagged slots 48 h ahead was retired
on 28 Nov and the ERPNext Studio had nothing in its place.

The vendored `check_fixtures.py` keeps `CONTRACT_VERSION = "1.19"` (it holds no event enum); the marketing repo adds a
1.21 line to `systems/studio-rebuild/API_CONTRACT.md` and a row to its section 1.10 event table.

## New event: `studio_post_blocked`

| Event code | Who | When | `route` |
|---|---|---|---|
| `studio_post_blocked` | Founder, Lead (push) | A post `By system` due within `slot_lookahead_h` hours (48) has a stop sign in its `Post.checks`; at most once per post a day | `/calendar/post/<post_id>` |

- Title `Will not go out: <piece title>`; body `<channel>, due <day, time>. <the stop signs, as Post.checks words them>`.
- `doctype` `Social Post`, `docname` the post.
- `settings.my_notifications.events` lists it for the Founder and the Marketing Lead, so it can be switched off like any
  other event (`event_toggles_json`). Quiet hours and the digest apply as usual (`delivery` groups it under `/calendar`).
- Clients that do not know the code still open it: the route is a known route (`/calendar/post/<id>`), and the app
  routes by `route` first. No app change is needed.

## Today: one more signal source, no shape change

Job `post_watch` (hourly, `10 * * * *`) writes Studio Signals with `src` `jobs-post-watch`, key `post-watch:<post>`,
level `stop`, no owner, `ids_json` `{post, route, codes}`. They show as `warnings` lines on the Founder's and the Lead's
Today (existing `TodayLine` shape, `kind` `signal`, route `/calendar/post/<post_id>`, actions `open`, `resolve`). A post
whose stop signs are gone drops off at the next run.

The stop signs are not a new rule set: the job calls `calendar_api.post_checks`, the function behind `Post.checks`
(`approval.publishable`, the R1 to R10 rows about the post, a stopped pre-flight), and flags any `severity: block`.
The window is the existing Studio rule `slot_lookahead_h` (48 hours), not a number in code.

`calendar_api.post_checks` gains an optional `check_rows` (internal; no endpoint parameter changes).
