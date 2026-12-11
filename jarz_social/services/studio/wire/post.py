"""PostBrief, PostSummary, Post (API_CONTRACT 2.5). DB: Social Post (existing DocType, Studio fields added:
``studio_piece``, ``studio_version``, ``studio_channel``, ``posting_mode``, ``studio_note`` ...)."""

from __future__ import annotations

from jarz_social.services.studio.wire._fmt import iso_dt, text_or_none
from jarz_social.services.studio import actor, post_rules, post_state, stored_lines, words
from jarz_social.services.studio.wire.actions import actions_for, register

POST_FIELDS = [
	"name", "title", "studio_piece", "studio_version", "studio_channel", "slot_time", "status", "posting_mode",
	"assignee", "assignee_team", "caption_ready", "moment", "moment_offset_days", "published_at", "ig_permalink",
	"fb_permalink", "caption", "post_how", "skip_reason", "studio_note", "posted_by", "posted_how", "last_error",
	"modified", "preflight_ok", "preflight_report",
	"post_to_instagram", "post_to_facebook", "post_to_tiktok", "tiktok_status", "tiktok_publish_id", "fb_post_id",
	"approval_hash", "content_hash", "studio_fail_kind", "lang", "caption_ar", "caption_en",
]  # fmt: skip


def permalink(row):
	return text_or_none(row.get("ig_permalink")) or text_or_none(row.get("fb_permalink"))


def state_fields(row, piece_stage, now, grace_h=post_state.DEFAULT_GRACE_H) -> dict:
	"""Additive (1.12): the one status people read and where the post goes. ``post_state`` (``PostState``), ``post_reason``
	(a line), ``post_stage`` (the piece stage when the post is being made, else null), ``where`` (``PostWhere``, null for a
	post with no channel). The raw Draft and Checked words stay behind this."""
	d = post_state.derive(row, piece_stage, now, grace_h)
	params = {k: words.term("stage", v) for k, v in d["params"].items()}
	return {
		"post_state": d["state"],
		"post_reason": words.line(d["key"], **params),
		"post_stage": d["params"].get("stage"),
		"where": post_state.where_of(row.get("studio_channel")),
	}


def post_brief(row, state) -> dict:
	"""``PostBrief`` from a Social Post row. ``state``: the ``state_fields`` answer."""
	return {
		"id": row.get("name"),
		"channel": text_or_none(row.get("studio_channel")),
		"slot_time": iso_dt(row.get("slot_time")),
		"status": row.get("status"),
		"posting_mode": text_or_none(row.get("posting_mode")),
		**platform_fields(row),
		**state,
	}


def platform_fields(row) -> dict:
	"""Additive: the platforms one post goes to, and each one's state (``posted`` | ``by hand`` | ``failed`` | ``planned``).
	A post with no platform flags (an old row) answers an empty list."""
	return {"platforms": post_rules.platforms(row), "platform_status": post_rules.platform_status(row)}


def post_summary(row, *, piece, thumb, moment, blocker, people, state, roles=(), action_state=None) -> dict:
	"""``PostSummary``. ``piece``: ``PieceRef`` or None; ``thumb``: ``Media`` or None; ``moment``: ``MomentRef`` or
	None; ``blocker``: ``derived.post_blocker`` answer or None."""
	return {
		"id": row.get("name"),
		"title": text_or_none(row.get("title")) or (piece or {}).get("title") or row.get("name"),
		"piece": piece,
		"version_id": text_or_none(row.get("studio_version")),
		"channel": text_or_none(row.get("studio_channel")),
		"slot_time": iso_dt(row.get("slot_time")),
		"status": row.get("status"),
		"posting_mode": text_or_none(row.get("posting_mode")),
		"assignee": people.key(row.get("assignee")),
		"assignee_team": text_or_none(row.get("assignee_team")),
		"thumb": thumb,
		"caption_ready": bool(row.get("caption_ready")),
		"lang": row.get("lang") or "both",  # additive 1.14
		"caption_ar": text_or_none(row.get("caption_ar")),
		"caption_en": text_or_none(row.get("caption_en")),
		"moment": moment,
		"posted_at": iso_dt(row.get("published_at")),
		"permalink": permalink(row),
		"waits_on": (blocker or {}).get("waits_on"),
		"level": (blocker or {}).get("level"),
		"modified": iso_dt(row.get("modified")),
		**platform_fields(row),
		**state,
	}


def post(
	row,
	*,
	summary: dict,
	files,
	frames,
	version_brief,
	checks,
	caption_problems,
	reads,
	roles=(),
	action_state=None,
) -> dict:
	"""The full ``Post``: the summary plus caption, posting instructions, files or frames, the version it carries,
	the consistency checks, the caption problems and the reads."""
	state = dict(row)
	state.update(action_state or {})
	out = dict(summary)
	out.update(
		{
			"caption": text_or_none(row.get("caption")),
			"post_how": text_or_none(row.get("post_how")),
			"skip_reason": text_or_none(row.get("skip_reason")),
			"note": text_or_none(row.get("studio_note")),
			"moment_offset_days": None
			if row.get("moment_offset_days") in (None, "") or not row.get("moment")
			else int(row.get("moment_offset_days")),
			"posted_by": text_or_none(row.get("posted_by")),
			"posted_how": text_or_none(row.get("posted_how")),
			"last_error": stored_lines.recognise(text_or_none(row.get("last_error"))),
			"files": files,
			"frames": frames,
			"version": version_brief,
			"checks": checks,
			"caption_problems": caption_problems,
			"reads": reads,
			"actions": actions_for("Post", roles, state),
		}
	)
	return out


# ---- Read (API_CONTRACT 2.10): one read window of a post ------------------------------------------------------

READ_FIELDS = [
	"name", "social_post", "age_bucket", "pulled_at", "reach", "views", "shares", "saves", "likes", "comments_count",
	"avg_watch_time_ms", "total_watch_time_ms", "skip_rate", "shares_per_reach", "fb_reach", "fb_views", "hold3_pct",
	"sends", "reel_len_s", "entered_by", "source",
]  # fmt: skip
# What a person may add when the API could not give it.
READ_PERSON_FIELDS = ("hold3_pct", "avg_watch_s", "sends")


def _int(v):
	return None if v in (None, "") else int(v)


def _float(v):
	return None if v in (None, "") else float(v)


def _secs(ms):
	return None if ms in (None, "") else round(float(ms) / 1000.0, 3)


def read(post_row, result_row, opens_on: str, due: bool, bucket: str = "72h") -> dict:
	"""A ``Read``: ``result_row`` is the Post Results row of the window, or None while it is not filed."""
	r = result_row or {}
	out = {
		"post_id": post_row.get("name"),
		"piece_id": post_row.get("studio_piece") or "",
		"bucket": bucket,
		"opens_on": opens_on,
		"due": bool(due and not result_row),
		"filed": bool(result_row),
		"reach": _int(r.get("reach")),
		"views": _int(r.get("views")),
		"shares": _int(r.get("shares")),
		"saves": _int(r.get("saves")),
		"likes": _int(r.get("likes")),
		"comments_count": _int(r.get("comments_count")),
		"avg_watch_s": _secs(r.get("avg_watch_time_ms")),
		"total_watch_s": _secs(r.get("total_watch_time_ms")),
		"skip_rate": _float(r.get("skip_rate")),
		"shares_per_reach": _float(r.get("shares_per_reach")),
		"fb_reach": _int(r.get("fb_reach")),
		"fb_views": _int(r.get("fb_views")),
		"hold3_pct": _float(r.get("hold3_pct")),
		"sends": _int(r.get("sends")),
		"reel_len_s": _float(r.get("reel_len_s")),
		"source": text_or_none(r.get("source")),
		"entered_by": text_or_none(r.get("entered_by")),
		"pulled_at": iso_dt(r.get("pulled_at")),
	}
	out["missing"] = [f for f in READ_PERSON_FIELDS if result_row and out.get(f) is None]
	return out


# ---- Calendar: actuals, drift, checks, the hand-poster's list (API_CONTRACT 2.5) --------------------------------

ACTUAL_FIELDS = ["name", "platform", "kind", "ext_id", "permalink", "posted_at", "caption", "thumb_url", "post", "match", "synced_at", "score"]


def actual(row) -> dict:
	"""``Actual`` from a Studio Actual row (``id`` is the document name, ``{platform}:{ext_id}``)."""
	return {
		"id": row.get("name"),
		"platform": row.get("platform"),
		"kind": row.get("kind"),
		"ext_id": str(row.get("ext_id") or ""),
		"permalink": text_or_none(row.get("permalink")),
		"posted_at": iso_dt(row.get("posted_at")),
		"caption": text_or_none(row.get("caption")),
		"thumb_url": text_or_none(row.get("thumb_url")),
		"post_id": text_or_none(row.get("post")),
		"match": row.get("match") or "",
	}


def drift_item(post_summary: dict, actual_wire: dict | None = None, minutes_late: int | None = None) -> dict:
	"""``DriftItem``."""
	return {"post": post_summary, "actual": actual_wire, "minutes_late": minutes_late}


def check_item(row) -> dict:
	"""``CheckItem`` from a ``calendar_checks`` row."""
	return {"code": row["code"], "severity": row["level"], "message": row["message"]}


def check_row(row) -> dict:
	"""``CheckRow`` from a ``calendar_checks`` row."""
	return {
		"code": row["code"],
		"severity": row["level"],
		"message": row["message"],
		"post_id": row.get("post") or None,
		"piece_id": row.get("piece") or None,
		"date": row.get("date") or None,
		"time": row.get("time") or None,
		"channel": row.get("channel") or None,
		"title": row.get("title") or None,
	}


def checks(at: str, rows) -> dict:
	"""``Checks``."""
	items = [check_row(r) for r in rows]
	return {
		"at": at,
		"block": sum(1 for r in items if r["severity"] == "block"),
		"warn": sum(1 for r in items if r["severity"] == "warn"),
		"items": items,
	}


def post_result(post: dict, warnings) -> dict:
	"""``PostResult``."""
	return {"post": post, "warnings": list(warnings)}


@register("ReadyPost")
def _ready_post_actions(roles, obj):
	"""Marking posted and 'won't post' for the people who post by hand (Founder, Lead; the Story Lead for stories)."""
	story = (obj.get("studio_channel") or obj.get("channel")) == "Story"
	lead = actor.can_review(roles)
	story_lead = actor.STORY_LEAD in roles and story
	if not (lead or story_lead):
		return []
	return ["mark_posted", "wont_post"] + (["frame_set"] if story else [])


def ready_post(summary: dict, files, frames, row, due_in_min: int, roles=(), action_state=None) -> dict:
	"""``ReadyPost``: the summary, what to save and paste, and when it is due."""
	state = dict(row)
	state.update(action_state or {})
	return {
		"post": summary,
		"files": files,
		"frames": frames,
		"caption": text_or_none(row.get("caption")),
		"post_how": text_or_none(row.get("post_how")),
		"due_in_min": int(due_in_min),
		"route": f"/calendar/post/{row.get('name')}",
		"actions": actions_for("ReadyPost", roles, state),
	}
