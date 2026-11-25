"""Idea (API_CONTRACT 2.4). DB: Studio Idea. ``source_reference`` is a ReferenceBrief built by ``wire.references``."""

from __future__ import annotations

from jarz_social.services.studio import actor
from jarz_social.services.studio.wire._fmt import iso_dt, text_or_none
from jarz_social.services.studio.wire.actions import actions_for, register


@register("Idea")
def _idea_actions(roles, obj):
	"""Open ideas only: the Founder keeps or drops; the Founder and Lead edit any, a person only their own."""
	if (obj.get("status") or "Open") != "Open":
		return []
	out = ["keep", "drop"] if actor.is_founder(roles) else []
	mine = obj.get("raised_by") and obj.get("raised_by") == obj.get("_me")
	if actor.can_review(roles) or mine:
		out.append("edit")
	return out


def idea(row, flavours=(), raised_by=None, source_reference=None, roles=(), me=None) -> dict:
	"""``raised_by`` is a PersonRef (None when Claude raised it); ``me`` the caller's person key."""
	return {
		"id": row.get("name"),
		"title": row.get("title") or "",
		"title_ar": text_or_none(row.get("title_ar")),
		"hook": text_or_none(row.get("hook")),
		"format": text_or_none(row.get("format")),
		"angle": text_or_none(row.get("angle")),
		"source": row.get("source") or "other",
		"source_reference": source_reference,
		"flavours": list(flavours),
		"raised_by": raised_by,
		"status": row.get("status") or "Open",
		"drop_reason": text_or_none(row.get("drop_reason")),
		"decided_at": iso_dt(row.get("decided_at")),
		"kept_piece_id": text_or_none(row.get("kept_piece")),
		"created": iso_dt(row.get("creation")),
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Idea", roles, {**dict(row), "_me": me}),
	}
