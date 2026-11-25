# Where every outside or machine-made row comes from

Audit of the Studio tables whose rows come from outside the Studio or from a machine rather than a person: who filled
them in the old system, who fills them in the new one, and whether that writer exists. Status after the fixes of this
branch (`studio/fix1`): **OK**, **NOT WIRED** (a writer is planned but nothing calls it), **NO WRITER** (nothing
writes it). A job is fixed-rule code in `services/studio/jobs`; "Claude's routine" writes through `service.<fn>` as
`studio-bot`.

## The suspicion, confirmed

The jobs branch dropped the Graph pulls of the old `reconcile` ("the calendar match flow writes what went out"), and
the publisher's `hand.match_hand_posts` takes the fetched media as an argument. Nothing scheduled fetched the accounts'
recent media and wrote `Studio Actual` (the only writer was the importer). So drift ("did not go out", "late"),
"unplanned posts" and the Today lines built on them never had data, and hand-post matching fetched Instagram itself,
once per tick, without recording what it saw. Fixed by `jobs/actuals_pull.py` (below).

## The table

| Table / data | What it holds | Old system | New system | Status |
|---|---|---|---|---|
| `Studio Actual` (Instagram, Facebook posts and stories) | what really went out | `scripts/today/reconcile.py` (Graph pulls, picture hashes) posted to `st/admin/actuals`, twice a day | `jobs/actuals_pull.run`, `*/15 * * * *`; upsert by `{platform}:{ext_id}`, link by id then caption to posts already out; Shadow: writes, notifies nobody | OK (was NO WRITER) |
| `Studio Actual` (TikTok videos) | the same | not pulled (TikTok rows came from the old posting job) | `actuals_pull.fetch_tiktok` (`/v2/video/list/`), posting host only; needs the `video.list` scope, **not proved against the real API** | OK if the scope is granted, else the error is counted and the others still land |
| `Studio Actual` match to a planned post | link, `Social Post` becomes Published | picture hash (`reconcile.match`), then a person | by id and caption (`actuals_pull.match_actuals`); a hand-posted static or carousel by `publish.hand` (now reading the pulled actuals, no second Graph call); anything else by a person (`calendar.actual_match`, `actual_ignore`). The old picture hashing is not ported. | OK |
| Drift, unplanned, late lines | derived from the above | `reconcile.py` signals | `jobs/reconcile.run` (hourly :50) and `calendar.drift`, `today.get` read `Studio Actual` | OK (now has data) |
| Hand-post detection | slot matched to the account post | `ig_feed.do_hand` | `publish.hand.hand_check` in the publisher tick; reads fresh `Studio Actual` rows, else fetches itself | OK |
| `Post Results` 24h / 3d / 7d | organic numbers | `scripts/today` and per-reel scripts | `services/insights.pull_due`, `*/30` | OK |
| `Post Results` 72h read | the 72-hour read | `ig_trial.py` read job | `jobs/reads72.run` (hourly :20); a person files the hold when the API has none (`results.read_set`); Claude through `service.read_file` | OK |
| `Social Ad`, `Social Ad Daily` | Meta ads and daily numbers | `meta_ads_pull.py`, `cx_metrics.py`, `daily_run.py` (three pulls) | `services/ads_insights.daily_sync`, 06:15, needs `ads_sync_enabled` | OK (a switch in Social Account Settings) |
| `Studio Ad.social_ad`, `meta_ad_id` (`ads.match`) | link from a plan ad to the Meta ad; every ad number reads through it | `st_ad` matched by name or Meta id (`studio.ad_known`) | `jobs/ads_match.run`, 06:30 after the sync: by `meta_ad_id`, else by unique name; ambiguous names go to Today (`jobs-ads-match`) | OK (was NOT WIRED: no code set the link) |
| `Studio Ad` plan (state, round, copy, `meta_ad_id`) | the plan side | `st_ad` by hand and by Claude | a person (`paid.*`), Claude through `service.ad_plan_set` | OK |
| Publish Log | every posting step, refusals, hand matches | four "already posted" files | `publish/*` and `services/publisher`, `services/tiktok` | OK |
| `Social Comment` | comments on posts | none | `services/comments.poll`, `*/15` | OK |
| Competitors and their numbers (`followers`, `live_ads`, `outliers`, `survivors`) | competitor list and stats | `competitor-daily/daily.py`, `adlib.py` on the PC | Claude's routine through `service.competitors_upsert` (accepts the stats) | OK |
| References (ads and posts to learn from) | reference library | `ref`, `refnote`, weekly intake | Claude's routine through `service.references_upsert`; people through `references.*` | OK |
| Creative readings | what a finished file shows | `st_shows` by `creative-reader` | `service.creative_reading_set` | OK |
| Judge verdicts | sell-judge result | `/api/admin/cx/items judge` | `service.verdict_add` | OK |
| Gate attestations | voice-gate and facts-gate passes | `/api/admin/st/gate/attest` | `service.gate_attest`; the machine gate runs server side (`gate.run`) | OK |
| Approved claims (registry mirror) | `Studio Claim` | `st_claim` seed | Claude's routine through `service.claims_sync` from the registry file | OK (Claude's routine; nothing flags a stale mirror) |
| Flavour live status, dates | `Studio Flavour` | `flavour` table | the founder in Settings (`settings.flavour_set`); a launch moment move rewrites the date | OK (a person) |
| Flavour prices | catalogue | hard-coded lists | read live from ERPNext when needed (`catalog.live_prices`), never stored | OK |
| Signals and advice lines for Today, job-made | `Studio Signal` | `today` rows, `checks.py`, `reconcile.py`, `used_check.py`, `caption_check.py` | `jobs/reconcile`, `used_check`, `caption_check`, `ads_match`, job health; slot checks are derived live in Today | OK |
| Signals, paid advice (test rounds, WIN / CBO steps, retire, extra cost, Mango stock) | sections `paid`, `budget`, `signals`, `ai` | `scripts/today/daily_run.py` (656 lines of fixed rules reading Meta and ERPNext), twice a day on the PC | none as a server job. Claude's routine can write the lines through `service.signals_write` (accepts all four sections) | **NO WRITER** as a job: too large for this change; see the report |
| Scorecard `orders` | website orders of the week | `erp_daily_pull.py` | `jobs/scorecard_fill` (`Sales Invoice`, `docstatus = 1`, `woo_order_id` set, by posting date) | OK (was NO WRITER) |
| Scorecard ad lines (spend, purchases, cost, CPM, frequency, new creatives, young spend share, hold, watch, pieces posted, weeks held) | system numbers | dashboard files | `jobs/scorecard_fill` from `Social Ad Daily`, `Post Results`, posts | OK |
| Scorecard `tagged_order_share`, `cost_per_tagged_order`, `cost_per_new_customer`, `whatsapp_first_reply_min`, the five gate Checks | measured numbers and gates | `lpv_check.py` (WooCommerce order attribution), `customer-data/match_orders.py` (chat sessions), by hand | `service.scorecard_set` (new, contract v1.1) for Claude's routine and Abdelrahman's measurement. A person cannot edit these fields (the controller refuses), so before this they had no writer at all. The job never overwrites them. | OK through the service; the measurement itself is not automated (needs WooCommerce order meta and the chat store, which this app cannot read) |
| Scorecard review, extra lines | notes, actions, hand lines | by hand | people (`results.scorecard_note`) | OK |
| Notification `scorecard_ready` | tell the founder and the lead | none | `jobs/scorecard_fill` | OK |

## Why some rows stay as they are

- **Paid advice (`daily_run`)** is the media buyer's rulebook (Saturday rounds, WIN steps, retire checks, the extra-cost
  read, stock checks). It needs the Meta ad-set structure and `Social Ad Daily` at ad-set level, plus the rule table.
  Porting it is its own package; until then the lines come from Claude's routine through `service.signals_write`.
- **New-customer and tagged shares** depend on WooCommerce order attribution meta and on matching chat sessions to first
  orders. The app has neither. The definition is not invented here: it is in `scripts/ads-dashboard/lpv_check.py` and
  `scripts/customer-data/match_orders.py`, and its result enters through `service.scorecard_set`.
- **Order definition caveat:** `orders` includes staff-entered chat orders that carry a WooCommerce order id (about half,
  per `erp_daily_pull.py`), the same as the old dashboard line.
