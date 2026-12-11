# Contract note: Paid only pieces in review (branch studio/paid-review)

Additive only. Apply to `systems/studio-rebuild/API_CONTRACT.md` and `contract/check_fixtures.py` in the Jarz marketing repo (the vendored copy in `jarz_social/tests/studio/contract/` already has it). Minor version bump if the contract keeps one.

## `ApproveCard`: two new fields

| Field | Type | Null | Notes |
|---|---|---|---|
| `for_ads` | `bool` | yes | the piece's use is Paid only: no organic post, so no posting day |
| `group_label` | `str` | yes | the heading to group the card under when `for_ads` ("For ads (no date)" / "للإعلانات (من غير تاريخ)", by the caller's language); null otherwise |

The server always sends both; a missing field reads as false / null. The card's `posts` is `[]` for these.

## Behaviour

* Gate: a Paid only piece needs no dated post to enter In review (no `no_slot`); every other use still does. It now moves To edit to In review by itself when the rest of the gate passes. Approve never needed a post.
* `mode=organic` (`pieces.list`, `pieces.board`, `pieces.this_week`, `pieces.ready`): Paid only pieces are left out except at To edit and In review.
* `q` on `pieces.list` / `pieces.board` also matches the piece id (`PC-01160`, `01160`, `1160`).
