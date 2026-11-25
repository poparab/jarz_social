"""Reference, ReferenceBrief, Competitor, CompetitorBrief, Note, Link, MadeItem, ShotLink (API_CONTRACT 2.8).

DB: Studio Reference, Studio Competitor and their child rows. DB names that differ from the wire: ``kind`` ->
``look``, the ``competitor`` link -> a ``competitor`` brief, the ``image`` link -> Media, ``competitor_name`` ->
``name``, ``competitor_status`` -> ``status``, ``competitor_key`` -> ``key``.
"""

from __future__ import annotations

import json

from jarz_social.services.studio import actor
from jarz_social.services.studio.wire._fmt import iso_date, iso_dt, text_or_none
from jarz_social.services.studio.wire.actions import actions_for, register

CLAUDE = "claude"

REFERENCE_FIELDS = [
	"name", "reference_id", "title", "brand", "competitor", "status", "src", "src_type", "media_type", "url",
	"source_date", "text", "why", "take", "remake", "market", "format_no", "hook_no", "aware", "persona",
	"situation", "layer", "kind", "feasibility", "feasibility_block", "feasibility_make", "image",
	"metrics_json", "locked", "added_by", "creation", "modified",
]  # fmt: skip
BRIEF_FIELDS = ["name", "reference_id", "title", "brand", "status", "media_type", "src_type", "image", "url", "remake"]
COMPETITOR_FIELDS = [
	"name", "competitor_key", "competitor_name", "competitor_group", "market", "tier", "ig_handle",
	"tiktok_handle", "site", "adlib_url", "summary", "followers", "live_ads", "outliers", "survivors", "image",
	"competitor_status", "removed_why", "modified",
]  # fmt: skip


@register("Reference")
def _reference_actions(roles, obj):
	"""Founder and Lead: everything. Creator: move it along and note it, never drop or link. Others: read only."""
	if actor.can_review(roles):
		return ["shortlist", "send_to_shoot", "drop", "note", "link", "edit", "set_feasibility"]
	if actor.CREATOR in set(roles or ()):
		return ["shortlist", "send_to_shoot", "note"]
	return []


@register("Competitor")
def _competitor_actions(roles, obj):
	"""Founder and Lead take a competitor off the list or bring it back; nobody else changes it."""
	if not actor.can_review(roles):
		return []
	return ["restore"] if (obj.get("competitor_status") or "Active") == "Removed" else ["remove"]


def _int_or_none(value):
	return int(value) if value else None


def metrics(raw) -> dict:
	"""``metrics_json`` as ``{name: float}``; anything unreadable is an empty map."""
	if not raw:
		return {}
	try:
		data = json.loads(raw) if isinstance(raw, str) else raw
	except ValueError:
		return {}
	if not isinstance(data, dict):
		return {}
	return {str(k): float(v) for k, v in data.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def note(row) -> dict:
	"""A Studio Note Row. A row with no author is Claude's."""
	key = row.get("author_key") or CLAUDE
	return {
		"author": {"key": key, "full_name": row.get("author_name") or ("Claude" if key == CLAUDE else key)},
		"at": iso_dt(row.get("at") or row.get("creation")),
		"text": row.get("text") or "",
	}


def link(row) -> dict:
	return {"label": text_or_none(row.get("label")), "url": row.get("url") or ""}


def shot_link(row) -> dict:
	return {
		"link_id": row.get("name"),
		"shot_id": text_or_none(row.get("shot")),
		"piece_id": text_or_none(row.get("piece")),
		"grade": text_or_none(row.get("grade")),
		"real": bool(row.get("real")),
	}


def made_item(row, version=None, asset=None) -> dict:
	"""A 'Made as' row; ``version`` / ``asset`` are the linked rows (for the title)."""
	return {
		"version_id": text_or_none(row.get("version")),
		"asset_id": text_or_none(row.get("asset")),
		"title": (version or asset or {}).get("title") or row.get("version") or row.get("asset") or "",
	}


def competitor_brief(row) -> dict:
	return {"key": row.get("competitor_key") or row.get("name"), "name": row.get("competitor_name") or ""}


def reference_brief(row, image=None) -> dict:
	"""``image`` is the Media object of the row's image (or None)."""
	return {
		"id": row.get("reference_id") or row.get("name"),
		"title": row.get("title") or "",
		"brand": text_or_none(row.get("brand")),
		"status": row.get("status") or "New",
		"media_type": text_or_none(row.get("media_type")),
		"src_type": text_or_none(row.get("src_type")),
		"image": image,
		"url": text_or_none(row.get("url")),
		"remake": text_or_none(row.get("remake")),
	}


def reference(row, image=None, competitor=None, links=(), made=(), notes=(), shot_links=(), roles=()) -> dict:
	"""``competitor`` is the linked competitor row; ``links``, ``notes`` and ``shot_links`` are child rows and
	``made`` is already a list of ``made_item``."""
	out = reference_brief(row, image)
	out.update(
		{
			"competitor": competitor_brief(competitor) if competitor else None,
			"src": text_or_none(row.get("src")),
			"source_date": iso_date(row.get("source_date")),
			"text": text_or_none(row.get("text")),
			"why": text_or_none(row.get("why")),
			"take": text_or_none(row.get("take")),
			"market": text_or_none(row.get("market")),
			"format_no": _int_or_none(row.get("format_no")),
			"hook_no": _int_or_none(row.get("hook_no")),
			"aware": _int_or_none(row.get("aware")),
			"persona": text_or_none(row.get("persona")),
			"situation": text_or_none(row.get("situation")),
			"layer": text_or_none(row.get("layer")),
			"look": text_or_none(row.get("kind")),
			"feasibility": text_or_none(row.get("feasibility")),
			"feasibility_block": text_or_none(row.get("feasibility_block")),
			"feasibility_make": text_or_none(row.get("feasibility_make")),
			"metrics": metrics(row.get("metrics_json")),
			"locked": bool(row.get("locked")),
			"added_by": text_or_none(row.get("added_by")),
			"links": [link(r) for r in links],
			"made": list(made),
			"notes": [note(r) for r in notes],
			"shot_links": [shot_link(r) for r in shot_links],
			"created": iso_dt(row.get("creation")),
			"modified": iso_dt(row.get("modified")),
			"actions": actions_for("Reference", roles, row),
		}
	)
	return out


def competitor(row, image=None, notes=(), references_count=0, roles=()) -> dict:
	return {
		"key": row.get("competitor_key") or row.get("name"),
		"name": row.get("competitor_name") or "",
		"competitor_group": row.get("competitor_group"),
		"market": text_or_none(row.get("market")),
		"tier": text_or_none(row.get("tier")),
		"ig_handle": text_or_none(row.get("ig_handle")),
		"tiktok_handle": text_or_none(row.get("tiktok_handle")),
		"site": text_or_none(row.get("site")),
		"adlib_url": text_or_none(row.get("adlib_url")),
		"summary": text_or_none(row.get("summary")),
		"followers": _int_or_none(row.get("followers")),
		"live_ads": _int_or_none(row.get("live_ads")),
		"outliers": _int_or_none(row.get("outliers")),
		"survivors": _int_or_none(row.get("survivors")),
		"image": image,
		"status": row.get("competitor_status") or "Active",
		"removed_why": text_or_none(row.get("removed_why")),
		"notes": [note(r) for r in notes],
		"references_count": int(references_count or 0),
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Competitor", roles, row),
	}
