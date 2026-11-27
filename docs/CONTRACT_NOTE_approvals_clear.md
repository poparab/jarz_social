# Contract note: approvals list (branch studio/approvals-clear)

Additive only. Apply to `systems/studio-rebuild/API_CONTRACT.md` and `contract/check_fixtures.py` in the Jarz marketing repo (the vendored copy in `jarz_social/tests/studio/contract/` already has it).

## `inbox.to_approve`: new parameter

| Parameter | Type | Required | Meaning |
|---|---|---|---|
| `scope` | `str` |  | `waiting` (default, oldest wait first) or `approved` (approved and still to go out: slots from 24 h ago to 7 days ahead, earliest slot first; `waiting_since` is then the approval time). Anything else: `VALIDATION` on `scope`. |

Founder only, as before. `approved` pages with the same `after` cursor (sort key is the earliest slot).

## `ApproveCard`: three new fields

| Field | Type | Null | Notes |
|---|---|---|---|
| `needs_hard_yes` | `bool` | yes | launch or price-or-box post: the founder gives the hard yes |
| `hard_yes_reason` | `str` | yes | `launch` or `price_or_box` |
| `ran_as_trial` | `bool` | yes | the piece already has a published trial reel (and this card is not that trial post) |

The server always sends all three; `needs_hard_yes` and `ran_as_trial` are typed `bool?` only so an app built from this contract still reads an older server's answer (a missing field reads as false).

`price_or_box` is a reading of the caption and titles (a price in EGP / جنيه, "box" / بوكس, or one of the six live bundle names). It errs toward showing the badge. `launch` is `Studio Piece.launch` being set.

## Undo approval

No new endpoint: `versions.clear_review` already clears an approval (offered until a post of the version is published). The 15-minute rule is applied in the app; the server does not enforce it.
