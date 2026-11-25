"""Logic behind the ``reports`` endpoint group (API_CONTRACT 3.14): the index of pages Claude produced."""

from __future__ import annotations

import frappe

from jarz_social.services.studio import paging
from jarz_social.services.studio.errors import StudioNotFoundError, StudioValidationError
from jarz_social.services.studio.reports import KINDS
from jarz_social.services.studio.wire import decisions as wire

FIELDS = ["name", "title", "report_kind", "report_date", "url", "summary", "created_by", "data_json"]
DECISION_FIELDS = ["name", "question", "status", "waiting_since", "report", "creation"]


def _hydrate(rows) -> list[dict]:
	names = [r["name"] for r in rows]
	raised: dict[str, list] = {}
	if names:
		for d in frappe.get_all(
			"Studio Decision",
			filters={"report": ["in", names]},
			fields=DECISION_FIELDS,
			order_by="waiting_since asc, name asc",
			limit_page_length=0,
		):
			raised.setdefault(d["report"], []).append(d)
	return [wire.report(r, raised.get(r["name"], [])) for r in rows]


def list_items(kind=None, from_date=None, to_date=None, limit=None, after=None) -> dict:
	filters: list = [["archived", "=", 0]]
	if kind:
		if kind not in KINDS:
			raise StudioValidationError("kind must be one of: " + ", ".join(KINDS) + ".", field="kind")
		filters.append(["report_kind", "=", kind])
	if from_date and to_date and from_date > to_date:
		raise StudioValidationError("from cannot be after to.", field="from")
	if from_date:
		filters.append(["report_date", ">=", from_date])
	if to_date:
		filters.append(["report_date", "<=", to_date])
	result = paging.page("Studio Report", filters, FIELDS, limit, after, order=("report_date", "desc"))
	return {"items": _hydrate(result["items"]), "next": result["next"]}


def get(report_id) -> dict:
	if not report_id:
		raise StudioValidationError("report_id is needed.", field="report_id")
	rows = frappe.get_all("Studio Report", filters={"name": report_id}, fields=FIELDS, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError()
	return _hydrate(rows)[0]
