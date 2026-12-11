# Publishing: the one safe place that posts

`services/publisher.py` talks to Meta. This package decides whether, when and who. Nothing else in the app posts.

## Who posts what (SYSTEM_DESIGN C3)

| Kind | Posted by | Detail |
|---|---|---|
| Feed reel, Trial reel, Trial reel to feed, TikTok | the system | `posting_mode = By system` |
| Story with one video frame | the system | only when `By system` and the first frame is a video |
| Feed static, Feed carousel | the founder, by hand | never auto-posted, whatever `posting_mode` says |
| Story photos | the story lead, by hand | never auto-posted |
| A post with no Studio channel (before the Studio) | the system | unless `By hand` |

A post whose `posted_by` is a person or the account, or whose `posted_how` is `hand` or `matched`, is never auto-posted.

## The order of checks

The scheduler tick (`publisher.run_due`, every 5 minutes, never faster) and the job (`publisher.publish_post`) run these in order. The first four are repeated by the job, so a job that was started by hand or by an old tick is checked too.

1. **Kill switch** (`Social Account Settings.publishing_enabled`). Off: the tick and the job do nothing.
2. **Host guard.** The site's public host (site config `host_name`, e.g. `erp.orderjarz.com`; never `frappe.local.site`, which is `frontend` on every server) must equal site config `studio_publish_host`, both normalised (scheme, port, path, case ignored). Tick: no job, no log row. Job: refused and logged, the post is left as it is.
3. **Selection (tick only).** Due `Scheduled` posts that the system posts; hand kinds go to hand-post detection. A Studio post is left alone while Studio is in Shadow mode.
4. **Late slot (tick only).** From the slot to `trial_grace_h` hours after it (inclusive) the post is enqueued. Later it is marked Missed.
5. **Row lock and status.** Only `Scheduled`, or `Publishing` stuck longer than 15 minutes, goes on.
6. **Pre-post gate** (`checks.check_post`): `approval.publishable(post, facts)` on facts read fresh from the site, with the content hash recomputed from the post (the stored hash is not trusted).
7. **Resume decision** for a stalled `Publishing` post (`resume.decide`): never posts again when it may already be live.
8. **The claim:** status `Publishing`, `publish_lock` set, `attempts` raised, committed.
9. **The gate again**, immediately before the network, after the claim.
10. **Network.** The call that makes a post public is preceded by a committed `<step>_started` row in Publish Log.

One job per post and approval: job id `social-publish-<post>-<first 12 of approval_hash>`, `deduplicate=True`. A re-approved post is a new job; a double enqueue is the same job.

## Refusal reason codes

Every refusal writes a Publish Log row (channel `Alert`, step `refused`, `ok = 0`, `error_code` = first code, `response` = all codes and messages).

| Code | Meaning | The post is |
|---|---|---|
| `kill_switch_off` | publishing is stopped | left as it is |
| `host_not_configured` | `studio_publish_host` is not set | left as it is |
| `wrong_host` | this site is not the posting site (staging, a restored copy, a dev bench) | left as it is |
| `shadow_mode` | Studio is in Shadow mode | left as it is |
| `check_failed` | the pre-post check could not read the site | left as it is |
| `not_scheduled` | the post is not Scheduled or Publishing | Failed |
| `parked` | the piece is parked or archived | Failed |
| `no_version` | the post has no version to send | Failed |
| `not_current` | a newer version of the piece exists | Failed |
| `not_approved` | the version's review outcome is not Approved (approval withdrawn or never given) | Failed |
| `changed_after_approval` | no approval hash, or the content no longer matches it | Failed |
| `gate_*` | the machine gate (`gate.gate_check`) fails now | Failed |

Failed posts carry the messages in `last_error`, an alert goes out, and the founder and lead are notified (`post_failed`). Other Publish Log steps this package writes: `publish_started` (before the public call), `missed`, `resume_refused`, `matched`.

## Exactly once

* The row is locked, then claimed (status `Publishing`, committed) before any network call. A second worker finds it claimed and stops.
* Ids are stored the moment Meta returns them (container, media, Facebook id). A retry resumes from the saved step.
* A stalled `Publishing` post is decided by `resume.decide` from the stored ids and Publish Log: `fresh` (nothing was sent), `resume`, `recover` (the id is taken from the logged answer), or `needs_person` (the public call was started and its answer never logged: Failed, alert, a person checks the account).

## Failure and retry

A transient error returns the post to `Scheduled` with `next_attempt_at` set by backoff; a permanent error or the attempt cap fails it. Policy comes from the rules table: `post_max_attempts`, `post_retry_base_min` (first wait, doubling), `post_retry_cap_min`. A retry whose backoff ends after the grace window becomes a Missed slot.

## Missed

Past the grace window a `Scheduled` post is not posted. It is set to `Failed` with `last_error` starting `Missed:`, a Publish Log row `missed`, and the founder and lead are notified. The post state machine has no separate Missed state. A person moves the slot (which sends the post back to Draft and through approval again); pressing Retry with the same slot is missed again.

## Hand-posted kinds (`hand.py`)

A By hand feed post (static, carousel, or a Feed reel that shares a trial reel to followers: `post_how` or the note says "share to followers") needs a named person (`assignee`) before it is Checked or Scheduled. Its poster gets `ready_to_post` 30 minutes before the slot (the assignee, else the lead), and the lead and the assignee get `waited_too_long` 45 minutes after it (`post_rules.HAND_FEED_*_MIN`). Stories, below, keep their timing. At slot time the poster gets `ready_to_post` (the assignee, else the founder for statics and carousels, the story lead for story photos). Two hours later the founder and lead get `waited_too_long`; reminders stop 24 hours after the slot. `hand.match_hand_posts(posts, account_media, now)` pairs each planned static or carousel slot with an account image or carousel posted from 2 hours before the slot with the same caption (hashtags dropped, first 120 characters, lower case), each media once; the slot becomes `Published`, `posted_by = instagram`, `posted_how = matched`. It takes the fetched media as an argument. `hand_check` reads the Studio Actual rows the `actuals_pull` job wrote when its last good fetch is under 30 minutes old (`media_from_actuals`) and fetches Instagram itself only otherwise.

## Comment actions (reply, hide, unhide)

A reply, hide or unhide writes to the real account, so it passes the same locks as a post, in `checks.guard_comment_action`: kill switch, host guard (`studio_publish_host`) and Shadow mode (a Shadow site sends nothing, comments included). There is no approval or version check: a comment is not a post. The same functions decide (`checks.environment_problems` plus `shadow_mode`), and it fails closed (`check_failed` when the site cannot be read).

The guard is called in `services/comments._write`, the only function in the app that sends a comment action to Meta (both `api/comments.reply` and `api/comments.hide` end there), before the Facebook page token is fetched. A refusal makes no network call, leaves the comment unchanged, writes one Publish Log row (channel `Alert`, step `refused`, `ok = 0`, `error_code` = first code, `response` = the action, the comment and all codes) and raises `StudioGateError` (`GATE_FAILED`, 422, the codes in `problems`): the error shape every Studio refusal already has. There is no TikTok comment write and no comment delete in the app.

## Site config keys

| Key | Use |
|---|---|
| `studio_publish_host` | the one host allowed to post. Unset means no site posts. |
| `studio_publish_graph_base` | optional Graph API root (for example a stub URL on staging). Unset means Meta. |

## Rule keys (Studio rules, `get_rule`; a missing rule uses the old value)

`trial_grace_h` (3, in the seed), `post_max_attempts` (5), `post_retry_base_min` (2), `post_retry_cap_min` (60), `hand_match_before_h` (2), `hand_late_remind_h` (2), `hand_remind_until_h` (24).

## TikTok publish (Accounts API)

`services/tiktok.py` passes the same locks as a comment action, in `checks.guard_publish_action`: kill switch, host guard (`studio_publish_host`) and Shadow mode, before anything else, and again inside `_post_publish`, the only function that sends the publish request. A post with `tiktok_publish_id` is never sent twice. Connecting TikTok and renewing its token are allowed while dark, but the renewal runs only on the posting host. Tests: `tests/test_tiktok_connect.py` (`TestPublishLayers`).
