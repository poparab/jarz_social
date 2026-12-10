"""The stage a piece's facts call for (DATA_MODEL 12.1): pure, no ``frappe``, so the importer's plan runs it without a site.

``lifecycle.derive_stage`` is this function; ``lifecycle.restage`` writes what it says.

A piece is Scheduled only while its plan is live: an Approved current version and a dated post of that version that
will go out (``gate.live_dated_post``: an approved post, that is Scheduled, in flight or waiting for a retry). A dated post
still in Draft or Checked, or Cancelled, leaves it Approved (API_CONTRACT 1.12). ``facts["lenient_hand"]`` is the importer's
plan only: a hand post with a slot still counts in Draft there.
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
			return "Scheduled" if gate.live_dated_post(posts, vname if outcome == "Approved" else None, bool(facts.get("lenient_hand"))) else "Approved"
		return "In review"  # the approval was cleared and no version is approved
	if cur in ("To edit", "In review"):
		if outcome == "Approved":
			return "Scheduled" if gate.live_dated_post(posts, vname, bool(facts.get("lenient_hand"))) else "Approved"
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


FOLLOW_STAGES = ("Approved", "Scheduled", "Posted")


def follow_posts(stage: str | None, posts, version_name: str | None = None, outcome: str | None = None) -> str | None:
	"""The stage a piece at Approved, Scheduled or Posted follows from its posts alone (API_CONTRACT 1.12), or None when
	it stays. The one-time cleanup patch uses it; ``derive_stage`` is the same rule inside the full lifecycle.

	* any Published post: Approved or Scheduled become Posted (Posted and Read stay; a piece at Read never moves back);
	* Scheduled with no approved post that will go out, and none published: Approved;
	* Approved with an approved post that will go out, on an Approved current version: Scheduled;
	* Posted with no Published post at all: Scheduled or Approved by the same two rules.

	``posts``: dicts with ``status``, ``slot_time``, ``studio_version``, ``studio_fail_kind``; ``outcome`` is the review
	outcome of the piece's current version, ``version_name`` its name."""
	if stage not in FOLLOW_STAGES:
		return None
	if any(p.get("status") == "Published" for p in posts or ()):
		return "Posted" if stage in ("Approved", "Scheduled") else None
	approved = outcome == "Approved"
	live = gate.live_dated_post(posts, version_name if approved else None)
	if stage == "Scheduled":
		return None if live else "Approved"
	if stage == "Approved":
		return "Scheduled" if live and approved else None
	return "Scheduled" if live and approved else "Approved"  # Posted with nothing published
