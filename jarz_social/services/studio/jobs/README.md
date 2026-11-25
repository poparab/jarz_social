# Studio scheduled jobs

Fixed-rule background work of the Jarz Studio, as server jobs. They replace the loose scripts on the review server and
on the PC (SYSTEM_DESIGN 4). Cron lines are in `hooks.py` (scheduler section, Cairo time) and are checked against the
`JobSpec`s by `tests/studio/jobs/test_health_registry.py`.

Each job module has a pure `decide(...)` (facts in, actions out) and a thin `run(now=None)`. `base.run_job` wraps every
runner: it skips a job that notifies when the Studio is in Shadow mode, takes a cache lock so two workers never run the
same job, commits per item (`ctx.item`) so one bad row does not stop the rest, and writes the run (start, end, counts,
errors) to one Studio Signal row per job and day (section `signals`, src `jobs-health`, key `job:<name>`, resolved when
the run was fine). A job that fails tells the founder and lead once per streak (`job_failed`, route `/today`).
Nothing here posts anything publicly. `actuals_pull` is the one job that opens a network connection (Graph GET and the TikTok video list, read-only, only with a configured token). Where each outside row comes from, job or Claude's routine: `SOURCES.md`.

| Job | Cron | Runs in Shadow | Writes | Tells |
|---|---|---|---|---|
| `actuals_pull` | `*/15 * * * *` | yes: writes actuals, notifies nobody | Studio Actual (new posts, changed captions, links to posts already out) | nobody |
| `ads_match` | `30 6 * * *` | no | `Studio Ad.social_ad` and `meta_ad_id`; signals `jobs-ads-match` | nobody (signals) |
| `reminders` | `5 * * * *` | no | Notification Log | crew, founder, owners, assignees, lead |
| `delivery` | `*/10 * * * *` | no | Notification Log (digest), push through `transport` | the people on digest; held pushes go after quiet hours |
| `reads72` | `20 * * * *` | no | Post Results (72h), the Post Results controller calls `lifecycle.on_read_filed`; signals `jobs-reads72` | founder (`read_due`) when a read must be filed by hand |
| `scorecard_fill` | `40 6 * * *` | no | Studio Scorecard (+ system lines, website orders) | founder and lead when it is Ready |
| `repair` | `30 3 * * *` | yes: checks only, `restage` only in Live | piece stages (Live); signals `jobs-repair` | nobody (signals) |
| `reconcile` | `50 * * * *` | yes | signals `jobs-reconcile` | nobody (signals) |
| `used_check` | `15 5 * * *` | yes | signals `jobs-used` | nobody (signals) |
| `caption_check` | `45 7 * * *` | yes | signals `jobs-captions` | nobody (signals) |
| `job_health` | `*/30 * * * *` | yes (no alerts in Shadow) | job health signals | founder and lead when a job missed twice its interval |

Check jobs replace the day's rows of their own `src` on every run: a problem that is fixed resolves, it is never
deleted. All times are read in Cairo wall time (`base.wall`), whatever zone a value arrives in.

## Quiet hours and digest (`delivery.plan_delivery`)

`notify.notify` writes the in-app row at once. `delivery` decides the push: inside the person's quiet hours (they may
cross midnight) it is held until they end; a person with the digest on gets no singles, one `digest` notification at
`digest_time` (default 08:00) grouped by kind with counts and the list route; an event switched off in
`event_toggles_json` gets no push; `post_published` is in-app only (API_CONTRACT 1.10). The row always stays in the list.
The push itself goes through `transport.push`, which calls the dotted path in site config `studio_push_sender`
(`fn(user, payload) -> bool`, payload = the FCM data message). Until that is set, rows stay in-app only. Delivery state is
the `studio_delivered_at` field of the Notification Log row (the cache is a speed-up only); rows older than 30 hours are never pushed.

## Rules the jobs read

Every rule is a Studio Rule in `jarz_studio/seed/rules.json` (`rules.seed_rules()` adds missing keys on migrate and never
changes an existing value); a rule that is not in the table fails the job loudly. The same meaning has one key across
the app: the missing-post minutes are `drift_missing_min` (also Today), the late minutes `drift_late_min`, how far back
`drift_days`, the same piece or asset used again sooner than `check_repeat_days` (also check R6).

| Key | Value | Unit | Meaning |
|---|---|---|---|
| `read_72h_offset` | 3 | days | when the 72-hour read opens |
| `remind_version_hours` | 24 | hours | a version waits this long for the founder before the nudge; twice that and the lead is told too |
| `remind_decision_hours` | 24 | hours | an open decision waits this long before the founder is nudged |
| `remind_sent_back_days` | 2 | days | a piece sent back and untouched this long: its owner is nudged |
| `read_fetch_max_tries` | 6 | tries | failed 72h fetches before the job stops and hands the read to a person |
| `drift_missing_min` | 180 | minutes | minutes after its slot a planned post counts as did-not-go-out |
| `drift_late_min` | 120 | minutes | minutes from the slot a matched actual counts as late or early |
| `drift_days` | 7 | days | how far back reconcile, the drift and Today look |
| `check_repeat_days` | 14 | days | the same asset or piece used again sooner than this is flagged |
| `caption_days` | 7 | days | how far ahead the caption check looks |

## Old scripts

- `reconcile.py`: ported as the drift read above. The Graph pulls moved to `actuals_pull` (this job reads what it writes); picture hashing is dropped, matching is by id and caption.
- `used_check.py`: ported as signals; it no longer writes `used` marks into the Review Room.
- `caption_check.py`: the mechanical part ported; the voice gates and the sell judge stay with Claude.
- `cx_metrics.py`: dropped. Ad numbers are computed from Social Ad Daily when read (DATA_MODEL 10, "never stored on
  Studio Ad"), and the Meta sync is the one pull.
- `daily_run`, the posting jobs, Today advice: not in this package.

## Not covered by the stub tests (prove on staging)

Two workers racing for the lock on real Redis; real `Notification Log` and `Studio Scorecard` controllers; the real
`insights.pull_post` against Meta and the `reels_skip_rate` unit (the job assumes percent, hold = 100 - skip rate);
scheduler firing at the Cairo times above; quiet hours across the real clock change; `restage` over the real data.
