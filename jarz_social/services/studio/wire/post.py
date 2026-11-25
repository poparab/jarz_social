"""PostBrief, PostSummary, Post (API_CONTRACT 2.5). DB: Social Post (existing DocType, Studio fields added:
``studio_piece``, ``studio_version``, ``studio_channel``, ``posting_mode``, ``studio_note`` ...)."""

from __future__ import annotations

from jarz_social.services.studio.wire._fmt import iso_dt, text_or_none
from jarz_social.services.studio.wire.actions import actions_for

POST_FIELDS = [
	"name", "title", "studio_piece", "studio_version", "studio_channel", "slot_time", "status", "posting_mode",
	"assignee", "assignee_team", "caption_ready", "moment", "moment_offset_days", "published_at", "ig_permalink",
	"fb_permalink", "caption", "post_how", "skip_reason", "studio_note", "posted_by", "posted_how", "last_error",
	"modified",
]  # fmt: skip


def permalink(row):
	return text_or_none(row.get("ig_permalink")) or text_or_none(row.get("fb_permalink"))


def post_brief(row) -> dict:
	"""``PostBrief`` from a Social Post row."""
	return {
		"id": row.get("name"),
		"channel": text_or_none(row.get("studio_channel")),
		"slot_time": iso_dt(row.get("slot_time")),
		"status": row.get("status"),
		"posting_mode": text_or_none(row.get("posting_mode")),
	}


def post_summary(row, *, piece, thumb, moment, blocker, people, roles=(), action_state=None) -> dict:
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
		"moment": moment,
		"posted_at": iso_dt(row.get("published_at")),
		"permalink": permalink(row),
		"waits_on": (blocker or {}).get("waits_on"),
		"level": (blocker or {}).get("level"),
		"modified": iso_dt(row.get("modified")),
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
			"last_error": text_or_none(row.get("last_error")),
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
