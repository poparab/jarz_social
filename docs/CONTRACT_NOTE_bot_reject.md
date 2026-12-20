# Contract (additive, proposed 1.20): the bot edits and rejects pieces

Branch `studio/bot-edit-reject`. Founder decision, 20 Dec 2026: Claude (the `studio-bot` login, role V) may edit piece data
and reject pieces through the Studio API, inside rules the server holds for it too. The vendored `check_fixtures.py`
keeps `CONTRACT_VERSION = "1.19"` and carries the change as the block `studio-bot-reject-api`; the marketing repo
copies that block into `systems/studio-rebuild/contract/check_fixtures.py`, bumps its `API_CONTRACT.md` to 1.20, copies
`fixtures/service.piece_reject.json` and re-runs `scripts/studio/regen_endpoints.py`.

## Edit: nothing new, use `service.piece_upsert` with `piece_id`

`service.piece_upsert(piece_id="PC-01195", fields={"ad_copy": "..."}, request_id=...)` already changes an existing
piece through the same `pieces_api.update` that `pieces.update` uses: the same field list (`UPDATABLE`), validation,
blocked title terms, Studio Requirement "never make it worse" rule and stale script verdict. It never sets a stage and
never changes the format. `pieces.update` stays F/L/C only (a bot call is `NOT_PERMITTED`, as before). Frappe's
version log records the change under the bot's login.

## Reject: `service.piece_reject` (new, V only, write, idempotent)

```
service.piece_reject(piece_id: str, reason: str, request_id: str) -> Piece
```

Same effect as `pieces.reject`: stage `Rejected`, posts that have not gone out are Cancelled with the reason, the piece's
source Library files go to Retired, the piece is hidden from lists. Nothing is deleted. Narrower than the people's call:

| Rule | Answer |
|---|---|
| `reason` blank | `VALIDATION` on `reason` |
| reason stored as | `Claude: <reason>` (not prefixed twice); `rejected_by` is the bot's login; the piece note gets `Rejected: Claude: <reason>` |
| piece at Scheduled, Posted or Read | `NOT_PERMITTED` ("Claude cannot reject a piece at ...: the founder or the lead decides that") |
| piece has a post Scheduled, Publishing or Published | `NOT_PERMITTED`, naming the posts |
| already Rejected | `ALREADY_DONE` |
| unknown or archived piece | `NOT_FOUND` |
| a person (F, L, C, S) calls it | `NOT_PERMITTED` (they use `pieces.reject`) |
| Shadow mode | `SHADOW_MODE` |

Un-rejecting is unchanged: `pieces.unreject`, the founder only, with a reason. The bot still cannot call
`pieces.reject`, `pieces.unreject` or `pieces.update`.

Not in this change: `review.item` for the bot (it is a personal read, PEOPLE only); a hard delete (the founder has not
asked for one; Rejected is the soft terminal stage).
