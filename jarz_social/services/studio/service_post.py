"""Posts and reads written by ``studio-bot`` (API_CONTRACT 3.18): ``post_set`` and ``read_file``.

``post_set`` is the calendar group's ``post_set`` (``calendar_posting.post_set(..., bot=True)``): one service
function, one set of rules and checks (R1 to R10). It differs only in who may call it and that a bot-made post is
never approved by that act: the post stays a Draft. A slot is found by ``post_id`` or, when none is given, by its
natural key (piece, channel, slot time); a repeat of the same call finds the same post.

``read_file`` files the 72-hour read of a post through the same service the results group uses
(``results.read_set``), then marks it as filed by the API. The Post Results controller tells the lifecycle.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import rejected
from jarz_social.services.studio import calendar_posting as posting
from jarz_social.services.studio import post_rules, results
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import StudioNotFoundError, StudioValidationError
from jarz_social.services.studio.service_common import choice, need, text

POST, PIECE, VERSION = "Social Post", "Studio Piece", "Studio Version"
CHANNELS = tuple(post_rules.CHANNEL_MAP)
POSTING_MODES = ("By system", "By hand")
TEAMS = ("creators", "claude")


# ---- post_set --------------------------------------------------------------------------------


def _find_post(post_id, piece, channel, slot) -> str | None:
	"""The post by id, else by its natural key (piece, channel, slot time), so a repeat finds the same post."""
	if not blank(post_id):
		return post_id
	if not (piece and channel and slot):
		return None
	rows = frappe.get_all(
		POST,
		filters={"studio_piece": piece, "studio_channel": channel, "slot_time": slot, "status": ["!=", "Cancelled"]},
		fields=["name"],
		limit_page_length=1,
	)
	return rows[0]["name"] if rows else None


def _version_piece(version_id) -> str:
	rows = frappe.get_all(VERSION, filters={"name": version_id}, fields=["piece"], limit_page_length=1)
	if not rows:
		raise StudioValidationError("This version does not exist.", field="version_id")
	return rows[0]["piece"]


def post_set(
	post_id, piece_id, version_id, channel, slot_time, caption, posting_mode, post_how, assignee, assignee_team, note,
	base_modified, lang=None, caption_ar=None, caption_en=None,
) -> dict:  # fmt: skip
	channel = choice(channel, CHANNELS, "channel")
	posting_mode = choice(posting_mode, POSTING_MODES, "posting_mode")
	team = choice(assignee_team, TEAMS, "assignee_team")
	version = text(version_id)
	piece = text(piece_id)
	if version:
		of = _version_piece(version)
		if piece and piece != of:
			raise StudioValidationError("This version does not belong to this piece.", field="version_id")
		piece = of
	if piece and not frappe.db.exists(PIECE, piece):
		raise StudioNotFoundError()
	rejected.refuse_if_rejected(piece)
	sent = {
		"piece_id": piece, "version_id": version, "channel": channel, "slot_time": slot_time, "posting_mode": posting_mode,
		"caption": text(caption), "post_how": text(post_how), "assignee": text(assignee), "assignee_team": team,
		"note": text(note), "lang": text(lang), "caption_ar": text(caption_ar), "caption_en": text(caption_en),
	}  # fmt: skip
	given = {k: v for k, v in sent.items() if not blank(v)}  # a bot leaves a field alone by not sending it
	found = _find_post(post_id, piece, channel, slot_time)
	if found is None:
		for field in ("piece_id", "channel", "slot_time"):
			need(given.get(field), field)
	return posting.post_set(found, given, base_modified, bot=True)


READ_KEYS = (
	"hold3_pct", "views", "reach", "sends", "shares", "likes", "comments_count", "saves", "avg_watch_s", "reel_len_s",
)  # fmt: skip


def read_file(post_id, bucket, sent: dict) -> dict:
	"""File the 72-hour read the system pulled. An already filed read answers ``ALREADY_DONE`` with the filed one."""
	post_id = need(post_id, "post_id")
	out = results.read_set(post_id, bucket, {k: v for k, v in sent.items() if k in READ_KEYS and v is not None})
	row = results.read_rows([post_id]).get(post_id)
	if row:
		frappe.db.set_value(
			"Post Results", row["name"], {"source": "api", "entered_by": "claude"}, update_modified=False
		)
	out["source"], out["entered_by"] = "api", "claude"
	return out
