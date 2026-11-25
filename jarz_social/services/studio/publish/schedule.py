"""The scheduler tick: which due posts the system posts, which it must leave, and which slots were missed.

``posted_by_system`` and ``plan_tick`` are pure. The tick runs every 5 minutes (``publisher.run_due``): it never
posts by itself, it enqueues one job per post; ``publisher.publish_post`` re-checks everything.
"""

from __future__ import annotations

import json
from datetime import timedelta

import frappe

from jarz_social.services.studio.publish import config, resume, tell

SYSTEM_CHANNELS = ("Feed reel", "Trial reel", "Trial reel → feed", "TikTok")  # reels and TikTok videos
HAND_ONLY_CHANNELS = ("Feed static", "Feed carousel")  # the founder posts them in the app (C3)
SYSTEM_POSTERS = ("", "claude", "server")  # a post already posted by a person or the account is never auto-posted

NOT_SYSTEM, POST, MISS, LATER = "not_system", "post", "miss", "later"


def _g(row, key, default=None):
	if isinstance(row, dict):
		return row.get(key, default)
	return getattr(row, key, default)


def _dt(value):
	from frappe.utils import get_datetime

	return get_datetime(value)


def posted_by_system(row, first_asset_type=None) -> bool:
	"""True when the system posts this slot (C3: reels, story videos and TikTok videos).

	A post with no Studio channel is a pre-Studio post: the system posts it unless it is marked By hand.
	Statics and carousels are never posted by the system, whatever ``posting_mode`` says. A story is posted by
	the system only when it is By system and its first frame is a video (story photos go by hand).
	"""
	channel = _g(row, "studio_channel") or ""
	mode = _g(row, "posting_mode") or ""
	if (_g(row, "posted_by") or "") not in SYSTEM_POSTERS or (_g(row, "posted_how") or "") in ("hand", "matched"):
		return False
	if not channel:
		return mode != "By hand"
	if channel in HAND_ONLY_CHANNELS:
		return False
	if mode == "By hand":
		return False
	if channel == "Story":
		return mode == "By system" and str(first_asset_type or "").upper() == "VIDEO"
	return channel in SYSTEM_CHANNELS


def due_query(now) -> dict:
	"""``frappe.get_all`` arguments for the tick's due posts: only posts the system posts, so a stale hand-posted slot
	(it stays Scheduled until a person decides) never fills the limit and starves a real one. The same rule as
	``posted_by_system``, pushed into the query: Scheduled, slot due, not hand-only, not By hand, not already posted by a
	person or the account. A story still needs its first frame to be a video; ``plan_tick`` checks that."""
	return {
		"filters": {
			"status": "Scheduled",
			"slot_time": ("<=", now),
			"studio_channel": ("not in", list(HAND_ONLY_CHANNELS)),
			"posting_mode": ("!=", "By hand"),
			"posted_how": ("not in", ["hand", "matched"]),
		},
		"or_filters": [["posted_by", "is", "not set"], ["posted_by", "in", list(SYSTEM_POSTERS)]],
	}


def slot_state(slot_time, now, grace_h) -> str:
	"""``LATER`` before the slot, ``POST`` from the slot to ``grace_h`` after it (inclusive), ``MISS`` after."""
	if not slot_time:
		return POST  # a legacy row without a slot: the selection already required slot_time <= now
	slot = _dt(slot_time)
	now = _dt(now)
	if now < slot:
		return LATER
	if now <= slot + timedelta(hours=grace_h):
		return POST
	return MISS


def backoff_over(next_attempt_at, now) -> bool:
	return bool(next_attempt_at) and _dt(next_attempt_at) > _dt(now)


def plan_tick(due_rows, stuck, now, grace_h, studio_live=True, asset_types=None) -> dict:
	"""Decide the tick. ``due_rows``: Scheduled posts with ``slot_time <= now``. ``stuck``: names (or rows) of
	Publishing posts stuck past the limit. Returns ``{"post": [(name, approval_hash)], "miss": [names],
	"hand": [names]}``.

	* not posted by the system -> ``hand`` (handled by hand-post detection, never enqueued);
	* a Studio post while Studio is in Shadow mode -> left alone;
	* inside the grace window and past any backoff -> ``post``; past the window -> ``miss``;
	* a stuck Publishing post is resumed (it was claimed inside its window).
	"""
	asset_types = asset_types or {}
	out = {"post": [], "miss": [], "hand": []}
	for r in due_rows or ():
		name = _g(r, "name")
		if not posted_by_system(r, asset_types.get(name)):
			out["hand"].append(name)
			continue
		if (_g(r, "studio_channel") or _g(r, "studio_piece") or _g(r, "studio_version")) and not studio_live:
			continue
		state = slot_state(_g(r, "slot_time"), now, grace_h)
		if state == MISS:
			out["miss"].append(name)
		elif state == POST and not backoff_over(_g(r, "next_attempt_at"), now):
			out["post"].append((name, _g(r, "approval_hash")))
	for s in stuck or ():
		name = s if isinstance(s, str) else _g(s, "name")
		out["post"].append((name, None if isinstance(s, str) else _g(s, "approval_hash")))
	return out


# ------------------------------------------------------------------ glue


def first_asset_types(names) -> dict:
	"""``{post: media_type of its first asset}`` for the named posts."""
	names = list(names or [])
	if not names:
		return {}
	rows = frappe.get_all(
		"Post Asset",
		filters={"parent": ["in", names], "parenttype": "Social Post"},
		fields=["parent", "media_type", "idx"],
		order_by="idx asc",
		limit_page_length=0,
	)
	out: dict = {}
	for r in rows or ():
		out.setdefault(r.get("parent"), r.get("media_type"))
	return out


def studio_live() -> bool:
	try:
		from jarz_social.services.studio import settings

		return bool(settings.is_live())
	except Exception:
		return False


def plan_due(due_rows, stuck, now) -> dict:
	"""``plan_tick`` with the site read for it: grace from the rules, Studio mode, story first-frame types."""
	rows = list(due_rows or ())
	studio = any(_g(r, "studio_channel") or _g(r, "studio_piece") or _g(r, "studio_version") for r in rows)
	stories = [_g(r, "name") for r in rows if _g(r, "studio_channel") == "Story"]
	return plan_tick(
		rows,
		stuck,
		now,
		config.grace_hours(),
		studio_live=studio_live() if studio else True,
		asset_types=first_asset_types(stories),
	)


def mark_missed(name: str, grace_h=None) -> bool:
	"""A Scheduled post that could not go out inside its window is marked Missed: status Failed, ``last_error``
	starts with ``Missed:`` (the post state machine of 12.3 has no separate Missed state), a Publish Log row,
	and the founder and lead are told. Only a Scheduled post is touched; a person reschedules it. Idempotent."""
	grace_h = config.grace_hours() if grace_h is None else grace_h
	row = frappe.db.get_value("Social Post", name, ["status"], as_dict=True, for_update=True)
	if not row or row.get("status") != "Scheduled":
		frappe.db.rollback()
		return False
	text = f"Missed: the slot was more than {grace_h:g} h ago, so it was not posted. Move its slot to send it."
	frappe.db.set_value(
		"Social Post",
		name,
		{"status": "Failed", "workflow_state": "Failed", "last_error": text, "studio_fail_kind": "Missed", "publish_lock": ""},
	)
	frappe.db.commit()
	resume.write_log(name, "Alert", "missed", False, response=text, error_code="missed")
	tell.missed(name, float(grace_h))
	return True


def run_side_jobs(plan: dict, now, hand=None) -> dict:
	"""The part of the tick that is not an enqueue: mark missed slots, then hand-post detection. Each step is
	isolated: one failure never stops the others or the posting."""
	done = {"missed": [], "hand": None}
	for name in plan.get("miss") or ():
		try:
			if mark_missed(name):
				done["missed"].append(name)
		except Exception:
			_log("Studio publisher: mark missed failed")
	# hand-post detection looks at the planned slots itself (a Draft or Checked slot can be matched too)
	try:
		from jarz_social.services.studio.publish import hand as hand_mod

		done["hand"] = (hand or hand_mod.hand_check)(now)
	except Exception:
		_log("Studio publisher: hand-post check failed")
	return done


def _log(title):
	try:
		frappe.log_error(title=title, message=frappe.get_traceback())
	except Exception:
		pass


def refusal_payload(problems) -> str:
	return json.dumps(
		[{"code": p.get("code"), "message": p.get("message")} for p in problems or ()], ensure_ascii=False
	)
