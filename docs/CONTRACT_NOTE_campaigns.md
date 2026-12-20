# Contract (additive, proposed 1.22): Campaigns

Spec: `systems/studio-rebuild/CAMPAIGNS_SPEC.md` (marketing repo). Branch `studio/campaigns`. The vendored
`check_fixtures.py` keeps `CONTRACT_VERSION = "1.19"` like the 1.20 and 1.21 notes and carries the change as the block
`studio-campaigns-api`; the marketing repo copies that block, adds a 1.22 section to `API_CONTRACT.md` and copies the
fixtures listed below.

## New group `campaigns`

| Call | Who | Args | Returns |
|---|---|---|---|
| `campaigns.list` | people, script user (read) | `state` (`active` default, `done`, `all`), `kind`, `q`, `cursor`, `limit` | `{items: [CampaignRow], next_cursor}`, newest `last_activity` first |
| `campaigns.get` | people, script user | `campaign_id` | `Campaign` |
| `campaigns.topics` | people, script user | | `{topics, kinds}` |
| `campaigns.create` | F, L, script user (write, idempotent) | `topic`, `kind`, `flavour?`, `launch?`, `owner?`, `drive_folder?`, `note?`, `month?`, `confirm_new?`, `request_id` | `Campaign`, or `{similar: [CampaignRow]}` (nothing made) when an open campaign has the same topic and kind and `confirm_new` is not set |
| `campaigns.update` | F, L, script user (write) | `campaign_id`, `fields` (flavour, launch, owner, drive_folder, note, shoots), `base_modified` | `Campaign` |
| `campaigns.close` | F, L (write, idempotent) | `campaign_id`, `mark_rest_not_used?`, `request_id` | `Campaign`; `ALREADY_DONE` when closed |
| `campaigns.reopen` | F (write, idempotent) | `campaign_id`, `request_id` | `Campaign`; `ALREADY_DONE` when open |

Shapes: `CampaignRow`, `Campaign` (= row + `note`, `shoots`, `rounds`, `pieces`), `CampaignPiece`, `CampaignTotals`, `CampaignShoot`,
`CampaignVersion`, `CampaignSell`, `CampaignList`, `CampaignTopics`, `CampaignSimilar`; enums `StudioCampaignKind`,
`StudioCampaignStatus` (the existing `CampaignKind` stays the Meta campaign kind).

Choices the spec left open:
- `flavour` is a `FlavourRef`, `owner` a `PersonRef`, `launch` a `MomentRef` (with `launch_date` next to it), `cover_thumb` a `Media`.
  Inputs are ids: `flavour` the flavour id, `owner` the person key, `launch` the moment id.
- `totals`: `pieces` counts the pieces in play (not rejected, not marked Not used); `not_used` is the pieces closed with
  `mark_rest_not_used` plus the Library's own Not used; `idea_groups` is the number of distinct `idea_group` values. A parked piece
  (another reason) stays in play but does not make the campaign `Making` or `In review`.
- `no_date` is false on a closed campaign.
- A flavour topic names its flavour when `flavour` is not sent. The topic list is every non-archived flavour (any status), the series, `Brand`, `One-offs`.
- `campaigns.close` with `mark_rest_not_used` parks (reason `Campaign closed: not used`, through the park path) every piece that is not
  Posted or Read, not Scheduled, not in ads, not rejected and not already parked. Scheduled is left alone because its post still goes out.

## Piece and version

- `PieceSummary` (and so `Piece`) gains optional keys `campaign`, `campaign_title`, `idea_group`, `hook_no`. The spec's `hook` (`h1`, `h2`, `h3`)
  is `hook_no` on the piece because `hook` has been the hook-type label since 1.15; `CampaignPiece.hook` carries the number.
- `VersionBrief` and `Version` gain optional `round` (the campaign's `current_round` when the version was made; null with no campaign).
- `pieces.create` takes `campaign`, `idea_group`, `hook_no`; `pieces.update` takes the same three in `fields` (`campaign` moves the piece: F and L, and the
  script user through `service.piece_upsert`, not creators; never blank; the campaign must be open). No campaign on a new piece means this month's `One-offs` campaign (made on first use);
  `ideas.keep` takes an optional `campaign`; `service.piece_upsert` takes the three keys; a variation stays in its parent's open campaign.
- Filter `campaign` on `pieces.list`, `pieces.library`, `review.queue`, `review.item` (the neighbours) and `inbox.to_approve`.

## Rules

- A piece with a campaign passes the In review gate with no dated post (`no_slot` is skipped; the calendar check R9 skips it too). Pieces
  without a campaign keep the rule. Scheduling keeps its own checks.
- Rounds: sending back a version whose `round` equals the campaign's `current_round` raises `current_round` by one, once per round.
- Today (founder and lead, block `advice`): one line per open campaign quiet for `campaign_quiet_days` (new rule, 30) days or more:
  "<title>: quiet for N days. Close it?", route `/library/campaign/<id>`, ref `Studio Campaign`.

## Fixtures to copy (`jarz_social/tests/studio/contract/fixtures/`)

New: `campaigns.list.json`, `campaigns.get.json`, `campaigns.topics.json`, `campaigns.create.json`, `campaigns.create.similar.json` (type
`CampaignSimilar`, registered in `VARIANT_TYPES`), `campaigns.update.json`, `campaigns.close.json`, `campaigns.reopen.json`.
Changed (optional keys added): `pieces.get.json`, `pieces.list.json`, `pieces.create.json`, `versions.get.json`.
