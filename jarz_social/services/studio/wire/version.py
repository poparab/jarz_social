"""Version, VersionBrief, VersionFile, StoryFrame, PieceRef (API_CONTRACT 2.3). DB: Studio Version with the child
tables ``media`` (Studio Version Media) and ``frames`` (Studio Version Frame).

Pure: the service looks everything up first (media rows, assets, ratings, comments) and passes it in.
"""

from __future__ import annotations

from jarz_social.services.studio import language
from jarz_social.services.studio.derived import tags_of, waiting_for
from jarz_social.services.studio.wire._fmt import iso_dt, text_or_none
from jarz_social.services.studio.wire.actions import actions_for

VERSION_FIELDS = [
	"name", "piece", "version_no", "title", "kind", "review_outcome", "review_reason", "reviewed_by", "reviewed_at",
	"legacy_reviewed_by", "locked", "rating_open", "hidden", "ad_route", "theme", "tags", "rate_prompt", "team_note",
	"batch", "batch_name", "legacy_group", "legacy_id", "rating_n", "rating_avg", "rating_sd", "ready_for_ads",
	"shelf", "is_current", "owner", "creation", "modified", "langs", "lang", "variant_group", "round",
]  # fmt: skip
MEDIA_ROW_FIELDS = ["parent", "media", "lang", "idx"]
FRAME_ROW_FIELDS = ["name", "parent", "asset", "status", "reason", "set_by", "set_at", "idx", "overlay_text", "overlay_small"]


def piece_ref(row) -> dict:
	"""``PieceRef`` from a Studio Piece row."""
	return {
		"id": row.get("name"),
		"title": row.get("title"),
		"format": row.get("format"),
		"stage": row.get("stage"),
	}


def version_files(media_rows, media_wire) -> list[dict]:
	"""``[VersionFile]``: ``media_rows`` are the child rows in order, ``media_wire`` maps a media name to its
	``Media`` object. A row whose media is gone is left out."""
	out = []
	for i, r in enumerate(sorted(media_rows, key=lambda r: r.get("idx") or 0), 1):
		m = media_wire.get(r.get("media"))
		if m is not None:
			out.append({"position": i, "lang": text_or_none(r.get("lang")), "media": m})
	return out


def asset_brief(row, media_wire) -> dict:
	"""``AssetBrief`` from a Studio Asset row."""
	return {
		"id": row.get("name"),
		"title": row.get("title"),
		"kind": row.get("kind"),
		"media": media_wire.get(row.get("media")),
	}


def story_frames(frame_rows, assets, media_wire, comment_counts, people) -> list[dict]:
	"""``[StoryFrame]``: ``assets`` maps an asset name to its row, ``comment_counts`` a frame row name to the number
	of comments about it."""
	out = []
	for i, r in enumerate(sorted(frame_rows, key=lambda r: r.get("idx") or 0), 1):
		asset = assets.get(r.get("asset"))
		if asset is None:
			continue
		out.append(
			{
				"position": i,
				"asset": asset_brief(asset, media_wire),
				"status": text_or_none(r.get("status")),
				"reason": text_or_none(r.get("reason")),
				"set_by": people.key(r.get("set_by")),
				"set_at": iso_dt(r.get("set_at")),
				"comments_count": int(comment_counts.get(r.get("name"), 0)),
				"overlay_text": text_or_none(r.get("overlay_text")),
				"overlay_small": text_or_none(r.get("overlay_small")),
				"bake_key": None,  # a post fills these two (story_bake.decorate_frames); a version has no clips
				"baked": None,
			}
		)
	return out


def _round(row):
	"""The campaign round the version was made in (contract 1.22), or None for a piece with no campaign."""
	value = row.get("round")
	return int(value) if value not in (None, "", 0) else None


def version_brief(row, awaiting_review: bool, thumb) -> dict:
	"""``VersionBrief``; ``thumb`` is the ``Media`` of the first file (or frame) or None."""
	return {
		"id": row.get("name"),
		"version_no": int(row.get("version_no") or 0),
		"kind": row.get("kind"),
		"review_outcome": text_or_none(row.get("review_outcome")),
		"awaiting_review": bool(awaiting_review),
		"is_current": bool(row.get("is_current")),
		"thumb": thumb,
		"round": _round(row),
	}


def version(
	row,
	*,
	piece: dict,
	files: list,
	frames: list,
	rating: dict,
	my_rating,
	comments_count: int,
	verdict,
	post,
	caption,
	people,
	awaiting_review: bool,
	roles=(),
	action_state=None,
	siblings=(),
) -> dict:
	"""The ``Version`` shape. ``piece``: ``PieceRef``; ``rating``: ``RatingStats``; ``my_rating``: ``Rating`` or None;
	``verdict``: the newest final ``Verdict``; ``post``: the ``PostBrief`` of the post that carries it;
	``action_state``: what ``actions`` needs about the piece and posts (see ``wire/actions.py``)."""
	reviewed_by = (
		people.user(row.get("reviewed_by"))
		if row.get("reviewed_by")
		else people.key(row.get("legacy_reviewed_by"))
	)
	state = dict(row)
	state.update(action_state or {})
	state["awaiting_review"] = bool(awaiting_review)
	return {
		"id": row.get("name"),
		"piece": piece,
		"version_no": int(row.get("version_no") or 0),
		"title": text_or_none(row.get("title")),
		"kind": row.get("kind"),
		"files": files,
		"frames": frames,
		"langs": text_or_none(row.get("langs")) or language.langs_of(f.get("lang") for f in files) or None,  # additive 1.14
		"lang": text_or_none(row.get("lang")),
		"variant_group": text_or_none(row.get("variant_group")),
		"round": _round(row),  # contract 1.22
		"siblings": list(siblings or ()),  # the other versions of the same variant group
		"is_current": bool(row.get("is_current")),
		"awaiting_review": bool(awaiting_review),
		"waiting_for": waiting_for(piece.get("stage"), row.get("review_outcome"), row.get("is_current"), piece.get("ad_decision")),
		"review_outcome": text_or_none(row.get("review_outcome")),
		"review_reason": text_or_none(row.get("review_reason")),
		"reviewed_by": reviewed_by,
		"reviewed_at": iso_dt(row.get("reviewed_at")),
		"created_by": people.user(row.get("owner")),
		"created": iso_dt(row.get("creation")),
		"modified": iso_dt(row.get("modified")),
		"locked": bool(row.get("locked")),
		"rating_open": bool(row.get("rating_open")),
		"hidden": bool(row.get("hidden")),
		"ready_for_ads": bool(row.get("ready_for_ads")),
		"ad_route": text_or_none(row.get("ad_route")),
		"theme": text_or_none(row.get("theme")),
		"tags": tags_of(row.get("tags")),
		"rate_prompt": text_or_none(row.get("rate_prompt")),
		"team_note": text_or_none(row.get("team_note")),
		"rating": rating,
		"my_rating": my_rating,
		"comments_count": int(comments_count or 0),
		"verdict": verdict,
		"post": post,
		"caption": text_or_none(caption),
		"actions": actions_for("Version", roles, state),
	}
