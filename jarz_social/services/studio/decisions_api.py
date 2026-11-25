"""Logic behind the ``decisions`` endpoint group (API_CONTRACT 3.15): list, get, answer.

The rules of answering (who, which option, frozen fields) are ``decisions.evaluate``; this module only loads,
shapes the new state, asks that function and saves (the Decision controller stamps who answered and when).
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import actor, decisions, lookups, paging
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioNotFoundError,
	StudioValidationError,
)
from jarz_social.services.studio.wire import decisions as wire

FIELDS = [
	"name", "question", "context", "status", "raised_by", "report", "picked_idx", "pick_note", "answered_by",
	"answered_at", "changed_doctype", "changed_name", "waiting_since", "creation", "modified",
]  # fmt: skip
OPTION_FIELDS = ["label", "pros", "cons", "main_risk", "when_right", "recommended", "raised_by_view"]
REPORT_FIELDS = ["name", "title", "report_kind", "report_date", "url"]
LIST_STATUSES = decisions.STATUSES


def _hydrate(rows) -> list[dict]:
	names = [r["name"] for r in rows]
	options = lookups.child_rows("Studio Decision Option", "Studio Decision", names, OPTION_FIELDS)
	reports = lookups.bulk("Studio Report", (r.get("report") for r in rows), REPORT_FIELDS)
	people = lookups.person_refs(r.get("answered_by") for r in rows)
	roles = actor.user_roles()
	return [
		wire.decision(
			r,
			options.get(r["name"], []),
			reports.get(r.get("report")),
			people.get(r.get("answered_by")),
			roles,
		)
		for r in rows
	]


def _row(decision_id) -> dict:
	rows = frappe.get_all("Studio Decision", filters={"name": decision_id}, fields=FIELDS, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def _wire(decision_id) -> dict:
	return _hydrate([_row(decision_id)])[0]


def list_items(status=None, report_id=None, limit=None, after=None) -> dict:
	status = (status or "Open").strip()
	filters: list = []
	if status.lower() != "all":
		if status not in LIST_STATUSES:
			raise StudioValidationError("status must be Open, Answered or all.", field="status")
		filters.append(["status", "=", status])
	if report_id:
		filters.append(["report", "=", report_id])
	result = paging.page("Studio Decision", filters, FIELDS, limit, after, order=("waiting_since", "asc"))
	return {"items": _hydrate(result["items"]), "next": result["next"]}


def get(decision_id) -> dict:
	if not decision_id:
		raise StudioValidationError("decision_id is needed.", field="decision_id")
	return _wire(decision_id)


def answer(decision_id, option_index, note=None) -> dict:
	"""Answer once; the Founder may later change the pick; the same pick again is ``ALREADY_DONE``."""
	if not decision_id:
		raise StudioValidationError("decision_id is needed.", field="decision_id")
	if option_index is None:
		raise StudioValidationError("Pick one of the options.", field="option_index")
	row = _row(decision_id)
	doc = frappe.get_doc("Studio Decision", decision_id)
	count = len(doc.get("options") or [])
	if row["status"] in decisions.TERMINAL:
		raise StudioAlreadyDoneError(_hydrate([row])[0], f"This decision is {row['status']}, so it cannot be answered.")
	if not 1 <= option_index <= count:
		raise StudioValidationError(f"Pick an option from 1 to {count}.", field="option_index")
	text = None if note is None else str(note).strip()
	if (
		row["status"] == "Answered"
		and int(row.get("picked_idx") or 0) == option_index
		and (text is None or text == (row.get("pick_note") or ""))
	):
		raise StudioAlreadyDoneError(_hydrate([row])[0])
	old = decisions.snapshot(doc)
	doc.set("status", "Answered")
	doc.set("picked_idx", option_index)
	if text is not None:
		doc.set("pick_note", text)
	errors = decisions.evaluate(old, decisions.snapshot(doc), actor.user_roles(), count)
	if errors:
		raise StudioValidationError(" ".join(dict.fromkeys(errors)), field="option_index")
	doc.save()
	return _wire(decision_id)
