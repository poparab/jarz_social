# Contract (additive, proposed 1.23): Review is open, Approve stays guarded

Founder decision, 21 Dec 2026, option B. Branch `studio/review-open`. The vendored `check_fixtures.py` keeps
`CONTRACT_VERSION = "1.19"` like the 1.20 to 1.22 notes and carries the change as the block `studio-review-open`; the
marketing repo copies that block, adds a 1.23 section to `API_CONTRACT.md` and copies the fixtures listed below.

## The rule

- **Entering In review needs a version.** A piece (manual move, or the system's move when a version is added) enters In review
  with no sell verdict and no machine-gate pass. Still refused: no version (`no_version`); a piece with no campaign, not parked,
  not Paid only and with no dated post (`no_slot`, unchanged). The earlier stages (Script, To shoot, To edit) are unchanged.
  The problem codes `final_verdict_needed` and, for this move, `sell_needed` and the `gate_*` codes are no longer raised.
- **Approve is guarded as before.** `versions.approve` refuses unless the version is the current one, still undecided, the piece
  is In review, and the machine gate passes now, which includes a final, not stale sell verdict that is a RUN **on that exact
  version** (a verdict for an older version never counts; a final DROP is refused for every use). New: when no such verdict
  exists (none, stale, a script verdict, or one for another version) the problem is `waiting_for_judge`, EN "Waiting for the sell
  judge", AR «مستني تقييم الـ sell judge», in place of the old `gate_sell` line. A verdict that exists and is not a RUN
  (FIX, DROP) keeps `gate_sell` with "Latest verdict: ...".

## Wire (all optional keys)

New shape `ApproveProblem {code: str, line: str}`; `line` is in the caller's language.

| Where | Keys added |
|---|---|
| `review.item` (`ReviewItem`) | `approve_problems: [ApproveProblem]`, `judged: bool` |
| `review.queue` rows of the approve queue (`ReviewRow`) | `approve_problems`, `judged` (absent on decisions, ideas and rate rows) |
| `inbox.to_approve` cards (`ApproveCard`) | `approve_problems`, `judged` |

- `approve_problems` is computed by the function Approve uses (`approval.approve_problems`); empty list = Approve is allowed now.
  Codes: `waiting_for_judge`, `gate_sell`, other `gate_<key>`, `not_in_review`, `not_current`, `archived`, `parked`.
  For an older (not current) version only `not_current` (and the state problems) come back.
- `judged` is true when a final, not stale verdict exists for the current version (any outcome); false for an older version.

## Fixtures to copy (`jarz_social/tests/studio/contract/fixtures/`)

Changed: `review.item.json`, `review.queue.json`, `inbox.to_approve.json`. Also refreshed: `jarz_social/tests/studio/perf_outputs.json`
(the answers of `inbox.to_approve` gain the two keys; query counts unchanged).
