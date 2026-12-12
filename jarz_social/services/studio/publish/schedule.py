"""The scheduler tick: which due posts the system posts, which it must leave, and which slots were missed.

``posted_by_system`` and ``plan_tick`` are pure. The tick runs every 5 minutes (``publisher.run_due``): it never
posts by itself, it enqueues one job per post; ``publisher.publish_post`` re-checks everything.
"""

from __future__ import annotations

import json
from datetime import timedelta

import frappe

from jarz_social.services.studio import post_rules
from jarz_social.services.studio.publish import config, resume, story_bake, tell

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


def posted_by_system(row, first_asset_type=None, story_blocked=False) -> bool:
	"""True when the system posts this slot (C3: reels, story videos and TikTok videos).

	A post with no Studio channel is a pre-Studio post: the system posts it unless it is marked By hand.
	Statics and carousels are never posted by the system, whatever ``posting_mode`` says. A story is posted by
	the system only when it is By system, its first frame is a video and it passed the story preflight (one 9:16 frame of
	60 s or less, the file not posted before; ``story_blocked`` True otherwise). A TikTok-channel post whose first file
	is a photo is never sent: TikTok photo drafts are not built, so a person posts it (``hand.tiktok_photo_reminders``).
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
		return mode == "By system" and str(first_asset_type or "").upper() == "VIDEO" and not story_blocked
	if channel == "TikTok" and first_asset_type and str(first_asset_type).upper() != "VIDEO":
		return False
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


def plan_tick(due_rows, stuck, now, grace_h, studio_live=True, asset_types=None, story_blocked=(), story_waiting=()) -> dict:
	"""Decide the tick. ``due_rows``: Scheduled posts with ``slot_time <= now``. ``stuck``: names (or rows) of
	Publishing posts stuck past the limit. Returns ``{"post": [(name, approval_hash)], "miss": [names],
	"hand": [names]}``.

	* not posted by the system -> ``hand`` (handled by hand-post detection, never enqueued);
	* a Studio post while Studio is in Shadow mode -> left alone;
	* inside the grace window and past any backoff -> ``post``; past the window -> ``miss``;
	* a stuck Publishing post is resumed (it was claimed inside its window);
	* a story whose clips are still being rendered (``story_waiting``) is not posted yet, and is missed when its window ends.
	"""
	asset_types = asset_types or {}
	out = {"post": [], "miss": [], "hand": []}
	waiting = set(story_waiting or ())
	for r in due_rows or ():
		name = _g(r, "name")
		if name in waiting:
			if slot_state(_g(r, "slot_time"), now, grace_h) == MISS:
				out["miss"].append(name)
			continue
		if not posted_by_system(r, asset_types.get(name), name in set(story_blocked or ())):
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


def story_problems(names) -> dict:
	"""``{story post: [reasons]}`` for the named Story posts the system may NOT post yet: at most
	``post_rules.STORY_AUTO_MAX_FRAMES`` frames, at least one video frame, every frame a postable clip (a 9:16 video of
	60 s or less with no typed line, or its rendered clip made from this file and this line), and none of the files
	posted as a story before (``post_rules.story_auto_problems``). A frame that is a photo or carries a typed line and has no
	current clip gives "Waiting for the bake" (``post_rules.is_bake_wait``): not a refusal, the ``story-bake`` job makes the
	clip. A video row with no size or length is probed (``media_probe``, ranged reads, no ffprobe needed); when the probe
	cannot read it the length stays unknown and the story goes by hand with that reason. Posts that pass are not in the
	answer."""
	names = list(names or [])
	if not names:
		return {}
	by_post = story_bake.post_rows(names)
	out = {}
	for name in names:
		specs = story_bake.frame_specs(name, rows=by_post.get(name, []))
		clips = story_bake.baked_rows(specs)
		assets = []
		for s in specs:
			a = _with_probe(dict(s["row"]))
			a["overlay_text"] = s["overlay_text"]
			a["bake_current"] = s["current"]
			clip = clips.get(s["row"].get("baked_media")) if s["current"] else None
			a["baked"] = (
				{"width": clip.get("width"), "height": clip.get("height"), "duration_s": clip.get("duration_s")} if clip else None
			)
			assets.append(a)
		posted = _posted_urls(name, [a.get("url") for a in assets])
		frames = [i for i, a in enumerate(assets, 1) if a.get("url") and a.get("url") in posted]
		reasons = post_rules.story_auto_problems(assets, frames)
		if reasons:
			out[name] = reasons
	return out


def split_story_problems(problems) -> tuple[dict, dict]:
	"""``(refused, waiting)`` from ``story_problems``: a story with any reason that is not "Waiting for the bake" is refused
	(goes by hand); a story with only waiting reasons waits for the renderer and stays Scheduled."""
	refused, waiting = {}, {}
	for name, reasons in (problems or {}).items():
		(waiting if all(post_rules.is_bake_wait(r) for r in reasons) else refused)[name] = reasons
	return refused, waiting


def split_story_problems(problems) -> tuple[dict, dict]:
	"""``(refused, waiting)`` from ``story_problems``: a story with any reason that is not "Waiting for the bake" is refused
	(goes by hand); a story with only waiting reasons waits for the renderer and stays Scheduled."""
	refused, waiting = {}, {}
	for name, reasons in (problems or {}).items():
		(waiting if all(post_rules.is_bake_wait(r) for r in reasons) else refused)[name] = reasons
	return refused, waiting


def _with_probe(asset: dict) -> dict:
	"""A video row missing its size or length gets them from a probe of the file (the preflight normally fills them at
	save; a legacy row may not have them). Never raises: a failed probe leaves the row as it was."""
	if str(asset.get("media_type") or "").upper() != "VIDEO" or not asset.get("url"):
		return asset
	if asset.get("width") and asset.get("height") and asset.get("duration_s"):
		return asset
	try:
		from jarz_social.services import media_probe

		info = media_probe.probe_video(asset["url"])
	except Exception:
		return asset
	if not info.get("ok"):
		return asset
	out = dict(asset)
	for key in ("width", "height", "duration_s"):
		if not out.get(key) and info.get(key):
			out[key] = info[key]
	return out


def _posted_urls(name, urls) -> set:
	"""The urls among ``urls`` that sit on ANOTHER post which is a Published or Publishing story."""
	urls = [u for u in urls if u]
	if not urls:
		return set()
	others = frappe.get_all(
		"Post Asset",
		filters={"url": ["in", urls], "parenttype": "Social Post", "parent": ["!=", name]},
		fields=["parent", "url"],
		limit_page_length=500,
	)
	if not others:
		return set()
	live = set(
		frappe.get_all(
			"Social Post",
			filters={
				"name": ["in", sorted({o.get("parent") for o in others})],
				"post_type": "Story",
				"status": ["in", ["Published", "Publishing"]],
			},
			pluck="name",
			limit_page_length=500,
		)
	)
	return {o.get("url") for o in others if o.get("parent") in live}


def route_story_to_hand(name, reasons) -> None:
	"""A story the system may not post goes by hand: posting_mode By hand (so the ready card, the reminder and the
	calendar lists treat it like a story photo), a Publish Log row with the reasons. Idempotent."""
	text = " ".join(reasons or ())[:900]
	if frappe.db.get_value("Social Post", name, "posting_mode") == "By hand":
		return
	frappe.db.set_value("Social Post", name, {"posting_mode": "By hand", "last_error": None})
	frappe.db.commit()
	resume.write_log(name, "Alert", "story_by_hand", False, response=text, error_code="story_preflight")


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
	stories = [_g(r, "name") for r in rows if _g(r, "studio_channel") == "Story" and (_g(r, "posting_mode") or "") != "By hand"]
	tiktok = [_g(r, "name") for r in rows if _g(r, "studio_channel") == "TikTok"]
	problems = story_problems(stories)
	blocked, waiting = split_story_problems(problems)
	for name, reasons in blocked.items():
		try:
			route_story_to_hand(name, reasons)
		except Exception:
			_log("Studio publisher: story to hand failed")
	types = first_asset_types(stories + tiktok)
	for name in stories:  # a story with a video frame is posted as clips (its photo frames are rendered): never judged by frame 1
		if name not in blocked:
			types[name] = "VIDEO"
	return plan_tick(
		rows,
		stuck,
		now,
		config.grace_hours(),
		studio_live=studio_live() if studio else True,
		asset_types=types,
		story_blocked=set(blocked),
		story_waiting=set(waiting),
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
	_restage_piece(name)
	return True


def _restage_piece(name: str) -> None:
	"""A missed post is no longer a live plan: a Scheduled piece with no other approved post goes back to Approved
	(API_CONTRACT 1.12). Never lets a failure here stop the tick."""
	try:
		from jarz_social.services.studio import lifecycle

		piece = frappe.db.get_value("Social Post", name, "studio_piece")
		if piece:
			lifecycle.restage(piece)
			frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		_log("Studio publisher: restage after missed failed")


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
