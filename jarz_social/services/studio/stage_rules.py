"""The stage a piece's facts call for (DATA_MODEL 12.1): pure, no ``frappe``, so the importer's plan runs it without a site.

``lifecycle.derive_stage`` is this function; ``lifecycle.restage`` writes what it says.

A piece is Scheduled only while its plan is live: an Approved current version and a dated post of that version that
will go out (``gate.live_dated_post``: a hand-posted post with a slot that is not Cancelled, or a system-posted post
from Scheduled on). A dated post still in Draft, or Cancelled, leaves it Approved.
"""

from __future__ import annotations

from typing import Any, Mapping

from jarz_social.services.studio import gate

STAGES = gate.STAGES


def _idx(stage: str) -> int:
	return STAGES.index(stage)


def _step(piece: Mapping[str, Any], facts: Mapping[str, Any], cur: str) -> str:
	posts = facts.get("posts") or []
	ver = facts.get("version")
	vname = (ver or {}).get("name")
	i = _idx(cur)
	if any(p.get("status") == "Published" and p.get("has_72h") for p in posts):
		return "Read" if i < _idx("Read") else cur
	if any(p.get("status") == "Published" for p in posts):
		return "Posted" if i < _idx("Posted") else cur
	outcome = (ver or {}).get("review_outcome") or ""
	waived = bool(piece.get("legacy_gate_waived"))
	story_skip = piece.get("format") == "story" and piece.get("use") == "Stories only"  # approved by its own rule
	if cur == "To shoot":
		shots = [s for s in facts.get("shots") or () if not s.get("archived")]
		return "To edit" if shots and all(s.get("done") for s in shots) else cur
	if cur in ("Approved", "Scheduled"):
		if outcome == "Fix":
			return "To edit"
		if outcome == "Approved" or (not outcome and (waived or story_skip or not ver or facts.get("any_approved"))):
			return "Scheduled" if gate.live_dated_post(posts, vname if outcome == "Approved" else None) else "Approved"
		return "In review"  # the approval was cleared and no version is approved
	if cur in ("To edit", "In review"):
		if outcome == "Approved":
			return "Scheduled" if gate.live_dated_post(posts, vname) else "Approved"
		if outcome == "Fix":
			return "To edit"
		if cur == "To edit" and ver and not waived and not gate.gate_problems(piece, "In review", facts):
			return "In review"
	return cur


def derive_stage(piece: Mapping[str, Any], facts: Mapping[str, Any]) -> str:
	"""The stage the facts call for, from the piece's current stage. A parked or archived piece stays; Idea and
	Script are manual stages and stay. The system never moves a piece backwards except on a review outcome
	(Fix sends it to To edit; a cleared approval with no approved version sends it back to In review) and when
	an approved piece loses its dated post (Scheduled back to Approved)."""
	cur = piece.get("stage")
	if cur not in STAGES or piece.get("archived") or piece.get("parked") or cur in ("Idea", "Script"):
		return cur
	for _ in range(len(STAGES)):
		nxt = _step(piece, facts, cur)
		if nxt == cur:
			break
		cur = nxt
	return cur
