"""Decision, DecisionOption, DecisionBrief, Report, ReportBrief (API_CONTRACT 2.11).

DB: Studio Decision (+ child Studio Decision Option) and Studio Report. Names that differ: ``picked_idx`` ->
``picked_index``, ``report_kind`` -> ``kind``, ``changed_doctype`` + ``changed_name`` -> ``changed``,
``data_json`` -> ``data``.
"""

from __future__ import annotations

import json

from jarz_social.services.studio import actor
from jarz_social.services.studio.wire._fmt import iso_date, iso_dt, text_or_none
from jarz_social.services.studio.wire.actions import actions_for, register

CLAUDE = "claude"


@register("Decision")
def _decision_actions(roles, obj):
	"""Only the Founder answers, and only while the decision is open."""
	return ["answer"] if actor.is_founder(roles) and (obj.get("status") or "Open") == "Open" else []


def option(row, index) -> dict:
	"""``index`` is the 1-based position the answer call takes."""
	return {
		"index": index,
		"label": row.get("label") or "",
		"pros": text_or_none(row.get("pros")),
		"cons": text_or_none(row.get("cons")),
		"main_risk": text_or_none(row.get("main_risk")),
		"when_right": text_or_none(row.get("when_right")),
		"recommended": bool(row.get("recommended")),
		"raised_by_view": text_or_none(row.get("raised_by_view")),
	}


def report_brief(row) -> dict:
	return {
		"id": row.get("name"),
		"title": row.get("title") or "",
		"kind": row.get("report_kind"),
		"report_date": iso_date(row.get("report_date")),
		"url": row.get("url") or "",
	}


def decision_brief(row) -> dict:
	return {
		"id": row.get("name"),
		"question": row.get("question") or "",
		"status": row.get("status") or "Open",
		"waiting_since": iso_dt(row.get("waiting_since") or row.get("creation")),
	}


def decision(row, options=(), report=None, answered_by=None, roles=()) -> dict:
	"""``options``: child rows in order; ``report``: the linked Studio Report row; ``answered_by``: a PersonRef."""
	opts = [option(r, i) for i, r in enumerate(options, 1)]
	recommended = next((o["index"] for o in opts if o["recommended"]), None)
	picked = row.get("picked_idx")
	changed = (
		{"doctype": row.get("changed_doctype"), "name": row.get("changed_name")}
		if row.get("changed_doctype") and row.get("changed_name")
		else None
	)
	kind = "text" if row.get("answer_kind") == "Text" else "option"
	return {
		"id": row.get("name"),
		"question": row.get("question") or "",
		"context": text_or_none(row.get("context")),
		"status": row.get("status") or "Open",
		"answer_kind": kind,
		"options": opts,
		"recommended_index": recommended,
		"raised_by": text_or_none(row.get("raised_by")) or CLAUDE,
		"report": report_brief(report) if report else None,
		"picked_index": int(picked) if picked else None,
		"pick_note": text_or_none(row.get("pick_note")),
		"answer_text": text_or_none(row.get("answer_text")) if kind == "text" else None,
		"answered_by": answered_by,
		"answered_at": iso_dt(row.get("answered_at")),
		"changed": changed,
		"waiting_since": iso_dt(row.get("waiting_since") or row.get("creation")),
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Decision", roles, row),
	}


def _json(raw):
	if raw is None or not str(raw).strip():
		return None
	try:
		return json.loads(raw) if isinstance(raw, (str, bytes)) else raw
	except ValueError:
		return None


def report(row, decisions=()) -> dict:
	"""``decisions``: the Studio Decision rows this report raised (oldest waiting first)."""
	briefs = [decision_brief(r) for r in decisions]
	return {
		**report_brief(row),
		"summary": text_or_none(row.get("summary")),
		"created_by": text_or_none(row.get("created_by")) or CLAUDE,
		"decisions_open": sum(1 for b in briefs if b["status"] == "Open"),
		"decisions": briefs,
		"data": _json(row.get("data_json")),
		"actions": [],
	}
