"""Moment and MomentRef (API_CONTRACT 2.13). DB: Studio Moment + child ``approved_lines`` (rows with ``line``)."""

from __future__ import annotations

from jarz_social.services.studio.wire._fmt import hhmm, iso_date, iso_dt, text_or_none
from jarz_social.services.studio.wire.actions import actions_for


def moment_ref(row) -> dict:
	return {
		"id": row.get("name"),
		"title": row.get("title"),
		"kind": row.get("kind"),
		"effective_date": iso_date(row.get("effective_date")),
	}


def moment(row, parent=None, flavour=None, assignee=None, roles=()) -> dict:
	"""``parent`` is the parent's Studio Moment row, ``flavour`` a ``FlavourRef`` dict, ``assignee`` a ``PersonRef`` dict."""
	launch = row.get("kind") == "launch"
	offset = row.get("offset_days")
	return {
		"id": row.get("name"),
		"kind": row.get("kind"),
		"title": row.get("title"),
		"date": iso_date(row.get("date")),
		"end_date": iso_date(row.get("end_date")),
		"effective_date": iso_date(row.get("effective_date")),
		"parent": moment_ref(parent) if parent else None,
		"offset_days": int(offset) if parent and offset is not None else None,
		"flavour": flavour,
		"assignee": assignee,
		"note": text_or_none(row.get("note")),
		"reveal_time": hhmm(row.get("reveal_time")),
		"launch_stage": text_or_none(row.get("launch_stage")) if launch else None,
		"label": text_or_none(row.get("label")) if launch else None,
		"name_rule": bool(row.get("name_rule")) if launch else None,
		"approved_lines": [ln.get("line") for ln in (row.get("approved_lines") or ()) if ln.get("line")],
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Moment", roles, row),
	}
