"""The one status of a post that people read (API_CONTRACT 1.12): ``post_state``, derived from the post, its piece and the
clock. Pure, no ``frappe``: the loader, the Today lines and the tests call it with plain values.

The raw words Draft and Checked never reach a screen. A post is read in this order, the first that fits wins:

1. ``posted``       Published.
2. ``wont_post``    Cancelled.
3. ``sending``      Publishing.
4. ``missed``       its slot passed more than the grace window ago (``trial_grace_h``, the rule the publisher marks
                    ``Failed`` / Missed by) and it did not go out; also a post the publisher already marked Missed whose
                    slot has not been moved to the future since (one that was moved waits for Approve again).
5. ``failed``       the system tried and it failed, and the slot is not missed.
6. ``being_made``   the piece is at Idea, Script, To shoot or To edit (the stage word is carried).
7. ``needs_approval`` the piece is In review, or the piece is Approved or later but the post itself is not approved
                    (Draft or Checked, or its content changed after the approval: ``approval_hash`` is not ``content_hash``).
8. ``scheduled``    the post is approved, the piece is Approved or later (the slot is still to come, or only just passed).

A post with no piece reads from the post alone: approved is ``scheduled``, anything else ``needs_approval``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Mapping

from jarz_social.services.studio import post_rules

POSTED, WONT_POST, SENDING, MISSED, FAILED = "posted", "wont_post", "sending", "missed", "failed"
BEING_MADE, NEEDS_APPROVAL, SCHEDULED = "being_made", "needs_approval", "scheduled"
STATES = (POSTED, WONT_POST, SENDING, MISSED, FAILED, BEING_MADE, NEEDS_APPROVAL, SCHEDULED)

MAKING_STAGES = ("Idea", "Script", "To shoot", "To edit")
DEFAULT_GRACE_H = 3.0

# Where a post goes out (the wire label). Every feed post goes to Instagram and TikTok.
FEED, TRIAL, STORY, TIKTOK_ONLY = "Feed", "Trial reel", "Story", "TikTok only"
WHERE = (FEED, TRIAL, STORY, TIKTOK_ONLY)
_FEED_CHANNELS = ("Feed reel", "Feed static", "Feed carousel")
_TRIAL_CHANNELS = ("Trial reel", "Trial reel → feed")


def where_of(channel: str | None) -> str | None:
	"""The ``where`` label of a channel: Feed (Instagram and TikTok), Trial reel, Story or TikTok only; None for a post with no channel."""
	if channel in _FEED_CHANNELS:
		return FEED
	if channel in _TRIAL_CHANNELS:
		return TRIAL
	if channel == "Story":
		return STORY
	if channel == "TikTok":
		return TIKTOK_ONLY
	return None


def is_approved(post: Mapping[str, Any]) -> bool:
	"""The post itself is approved: Scheduled (or in flight), with the approval still matching its content."""
	if post.get("status") not in ("Scheduled", "Publishing"):
		return False
	return bool(post.get("approval_hash")) and post.get("approval_hash") == post.get("content_hash")


def _dt(value) -> datetime | None:
	if value is None or value == "":
		return None
	if isinstance(value, datetime):
		return value
	text = str(value).replace("T", " ")[:19]
	try:
		return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
	except ValueError:
		return None


def slot_missed(post: Mapping[str, Any], now: datetime, grace_h: float = DEFAULT_GRACE_H) -> bool:
	"""The slot passed more than ``grace_h`` hours ago (naive Cairo times) and the post did not go out."""
	if post.get("status") in ("Published", "Cancelled", "Publishing"):
		return False
	slot = _dt(post.get("slot_time"))
	if post.get("status") == "Failed" and post.get("studio_fail_kind") == "Missed":
		return not slot or slot <= now  # a slot moved to the future after the miss is a new plan, not a miss any more
	return bool(slot and slot + timedelta(hours=float(grace_h)) < now)


def derive(post: Mapping[str, Any], piece_stage: str | None, now: datetime, grace_h: float = DEFAULT_GRACE_H) -> dict:
	"""``{"state", "key", "params"}``: the state, the words key of its reason line and that line's parameters.

	``piece_stage`` is None for a post with no piece. ``post`` carries ``status``, ``slot_time``, ``approval_hash``,
	``content_hash`` and ``studio_fail_kind``; ``now`` is a naive Cairo datetime."""
	status = post.get("status") or post.get("workflow_state") or "Draft"
	post = {**post, "status": status}
	if status == "Published":
		return _out(POSTED)
	if status == "Cancelled":
		return _out(WONT_POST)
	if status == "Publishing":
		return _out(SENDING)
	if slot_missed(post, now, grace_h):
		return _out(MISSED)
	if status == "Failed" and post.get("studio_fail_kind") != "Missed":
		return _out(FAILED)
	if piece_stage in MAKING_STAGES:
		return _out(BEING_MADE, stage=piece_stage)
	if post_rules.needs_named_poster(
		post.get("studio_channel"), post.get("posting_mode"), post.get("assignee"), post.get("post_how"), post.get("studio_note")
	):
		return _out(NEEDS_APPROVAL, "pstate.needs_person")  # a By hand feed post nobody is named to post
	approved = is_approved(post)  # a Failed post is never approved: one missed and moved to a new slot waits for Approve again
	if piece_stage == "In review":
		return _out(NEEDS_APPROVAL, "pstate.needs_piece")
	if not approved:
		return _out(NEEDS_APPROVAL, "pstate.needs_post" if piece_stage else "pstate.needs_post_alone")
	return _out(SCHEDULED, "pstate.scheduled_by_hand" if post.get("posting_mode") == "By hand" else "pstate.scheduled")


def _out(state: str, key: str | None = None, **params) -> dict:
	return {"state": state, "key": key or f"pstate.{state}", "params": params}
