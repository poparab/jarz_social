"""``calendar.post_approve_all`` (API_CONTRACT 1.12): the founder's one Approve on a calendar card.

A post waits on two approvals: the piece's current version (the review) and the post itself. The calendar card shows one
button, so one action does both, in this order, and stops at the first that refuses:

1. the piece is In review: approve its current version (``approval.approve``: the machine gate and the founder check run
   as they do on the version screen; the version's posts are queued for their pre-post check);
2. the piece is Approved or later: run the post's own approval now (``scheduling.advance``: the pre-flight checks, then
   Checked, then Scheduled with the approval stamp). A failed check leaves the post a Draft and the answer says why.

A piece still being made is refused with a plain message; nothing here skips the gate, the pre-flight or the caption checks.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import approval, calendar_posting as posting, lifecycle, lifecycle_facts, post_state, scheduling
from jarz_social.services.studio.errors import StudioAlreadyDoneError, StudioNotPermittedError, StudioValidationError
from jarz_social.services.studio.gate import problem

_OPEN = ("Draft", "Checked")


def post_approve_all(post_id, base_modified=None) -> dict:
	roles = posting._roles()
	if not actors.is_founder(roles) and actors.approve_formats(roles) == ():
		raise StudioNotPermittedError("Only the Founder can approve.")
	row = posting._row(post_id)
	fmt = frappe.db.get_value("Studio Piece", row.get("studio_piece"), "format") if row.get("studio_piece") else None
	if not actors.can_approve(roles, fmt):
		raise StudioNotPermittedError("Only the Founder can approve this piece (the Marketing Lead approves statics).")
	posting._stale(row, base_modified)
	state = posting._state(row)
	if state == "Published":
		raise StudioAlreadyDoneError(current=posting._fresh(post_id), message="This post has already gone out.")
	if state == "Cancelled":
		posting._gate("cancelled", "This post will not go out. Bring it back first.")
	if state == "Publishing":
		posting._gate("publishing", "This post is being sent right now.")
	if state == "Failed":
		if row.get("studio_fail_kind") != "Missed":
			posting._gate("failed", "This post failed to go out. Use Retry, or pick a new time.")
		slot = posting.parse_dt(row.get("slot_time"))
		if not slot or slot <= posting.load_mod.cairo_now():
			posting._gate("missed", "This post missed its slot. Pick a new time first.")
		posting._save(post_id, {"last_error": None}, state="Draft")  # moved after the miss: a new plan, back to Draft
	if post_state.is_approved(row):
		raise StudioAlreadyDoneError(current=posting._fresh(post_id))
	if not row.get("slot_time"):
		raise StudioValidationError("Give the post a date and time first.", field="slot_time")

	piece_name = row.get("studio_piece")
	if piece_name:
		piece = lifecycle_facts.piece_dict(piece_name)
		if piece.get("archived") or piece.get("parked"):
			posting._gate("parked", "This piece is parked or archived. Unpark it first.")
		stage = piece.get("stage")
		if stage in post_state.MAKING_STAGES:
			posting._gate("being_made", f"This piece is still being made ({stage}). It can be approved once it is in review.")
		if stage == "In review":
			version = row.get("studio_version") or piece.get("current_version")
			if not version:
				posting._gate("no_version", "This piece has no version to approve yet.")
			approval.approve(version, lifecycle.make_actor())

	result = scheduling.advance(post_id)
	if result == scheduling.FAILED:
		fresh = frappe.db.get_value("Social Post", post_id, ["preflight_report"], as_dict=True) or {}
		stops = scheduling.problems_from_report(fresh.get("preflight_report")) or ["The pre-post checks did not pass."]
		raise posting.StudioGateError([problem("checks_failed", s) for s in stops], message=stops[0])
	if result == scheduling.WAITING:
		posting._gate("not_approved", "This piece is not approved yet, so the post cannot be scheduled.")
	return posting._fresh(post_id)
