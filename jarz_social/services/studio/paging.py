"""Cursor paging and ``modified_since`` sync (API_CONTRACT 1.3).

``page`` returns ``{"items": [...], "next": cursor | None}`` over a stable order: one sort field plus the
document name as tie-break, both in the same direction. The cursor is opaque to the client (urlsafe base64
of ``[sort value, name]``); it is built from the last item of the page, so a row inserted or changed between
two pages cannot repeat or skip a row that was already behind the cursor.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import date, datetime

import frappe

from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.timefmt import parse_dt

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def clamp_limit(limit, default: int = DEFAULT_LIMIT) -> int:
	"""1-200; blank gives ``default``; anything else is refused."""
	if limit in (None, ""):
		return default
	try:
		n = int(limit)
	except (TypeError, ValueError):
		raise StudioValidationError("limit must be a number from 1 to 200.", field="limit") from None
	if not 1 <= n <= MAX_LIMIT:
		raise StudioValidationError("limit must be a number from 1 to 200.", field="limit")
	return n


def encode_cursor(sort_value, name) -> str:
	if isinstance(sort_value, datetime):
		value = sort_value.isoformat(sep=" ")
	elif isinstance(sort_value, date):  # a Date column (date.isoformat takes no ``sep``)
		value = sort_value.isoformat()
	else:
		value = sort_value
	raw = json.dumps([value, name], separators=(",", ":"), default=str).encode()
	return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor):
	"""``(sort_value, name)`` of a cursor from ``encode_cursor``; a bad one is a VALIDATION error on ``after``."""
	try:
		raw = base64.urlsafe_b64decode(str(cursor) + "=" * (-len(str(cursor)) % 4))
		value, name = json.loads(raw)
		return value, str(name)
	except Exception:
		raise StudioValidationError("This page marker is not valid. Reload the list.", field="after") from None


_FIELD_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _order_clause(sort_field: str, direction: str) -> str:
	"""Plain ``field dir, name dir``: Frappe 16 refuses backticks in ``order_by``, so the field name is checked here."""
	if not _FIELD_RE.match(sort_field or "") or direction not in ("asc", "desc"):
		raise StudioValidationError("This list cannot be sorted that way.", field="order")
	return f"{sort_field} {direction}, name {direction}"


def page(doctype, filters=None, fields=None, limit=None, after=None, order=("modified", "desc"), or_filters=None):
	"""One page of ``doctype``. Rows come back as the dicts ``frappe.get_all`` gives, ``name`` and the sort field included.

	``order`` is ``(sort_field, "asc" | "desc")``; ``name`` is the tie-break in the same direction.
	"""
	sort_field, direction = order[0], str(order[1]).lower()
	if direction not in ("asc", "desc"):
		raise ValueError("order direction must be asc or desc")
	n = clamp_limit(limit)
	fields = list(fields or [])
	for f in ("name", sort_field):
		if f not in fields:
			fields.append(f)
	filters = _as_list(filters)
	extra_or = list(or_filters or [])
	if after:
		value, name = decode_cursor(after)
		op = "<" if direction == "desc" else ">"
		# (sort beyond v) OR (sort = v AND name beyond n): get_all has no nested groups, so two reads
		rows = _keyset_rows(doctype, filters, fields, extra_or, sort_field, direction, op, value, name, n + 1)
	else:
		rows = frappe.get_all(
			doctype,
			filters=filters,
			or_filters=extra_or or None,
			fields=fields,
			order_by=_order_clause(sort_field, direction),
			limit_page_length=n + 1,
		)
	more = len(rows) > n
	items = rows[:n]
	nxt = encode_cursor(items[-1].get(sort_field), items[-1].get("name")) if more and items else None
	return {"items": items, "next": nxt}


def _as_list(filters) -> list:
	"""Filters as a list of ``[field, op, value]``: a dict becomes triples ({"f": ["in", [..]]} keeps its operator)."""
	if not filters:
		return []
	if isinstance(filters, dict):
		out = []
		for k, v in filters.items():
			if isinstance(v, (list, tuple)) and len(v) == 2 and isinstance(v[0], str):
				out.append([k, v[0], v[1]])
			else:
				out.append([k, "=", v])
		return out
	return [list(f) for f in filters]


def _keyset_rows(doctype, filters, fields, or_filters, sort_field, direction, op, value, name, want):
	order_by = _order_clause(sort_field, direction)
	base = _as_list(filters)
	# in this direction the rows that tie on the sort value come before the ones strictly beyond it
	ties = frappe.get_all(
		doctype,
		filters=[*base, [sort_field, "=", value], ["name", op, name]],
		or_filters=or_filters or None,
		fields=fields,
		order_by=order_by,
		limit_page_length=want,
	)
	if len(ties) >= want:
		return ties
	beyond = frappe.get_all(
		doctype,
		filters=[*base, [sort_field, op, value]],
		or_filters=or_filters or None,
		fields=fields,
		order_by=order_by,
		limit_page_length=want - len(ties),
	)
	return ties + beyond


def changed_since(doctype, since, filters=None, fields=None, archived_field: str | None = None, limit=None):
	"""Rows changed after ``since`` and the ids that left: ``{"items": [...], "deleted": [...]}``.

	``since`` is a datetime or ISO string (None: everything, nothing deleted). ``deleted`` holds the names in
	Frappe's ``Deleted Document`` log for ``doctype`` after ``since`` and, with ``archived_field``, the changed
	rows that are archived (they leave ``items``). Ordered by ``modified`` then name, oldest first, so a client that
	stores ``server_time`` and sends it back misses nothing.
	"""
	fields = list(fields or [])
	for f in ("name", "modified", *([archived_field] if archived_field else [])):
		if f not in fields:
			fields.append(f)
	filters = _as_list(filters)
	if since:
		filters.append(["modified", ">", parse_dt(since)])
	rows = frappe.get_all(
		doctype,
		filters=filters,
		fields=fields,
		order_by="modified asc, name asc",
		limit_page_length=clamp_limit(limit, default=MAX_LIMIT) if limit else 0,
	)
	if not since:
		items = [r for r in rows if not (archived_field and r.get(archived_field))]
		return {"items": items, "deleted": []}
	items = [r for r in rows if not (archived_field and r.get(archived_field))]
	deleted = [r["name"] for r in rows if archived_field and r.get(archived_field)]
	gone = frappe.get_all(
		"Deleted Document",
		filters={"deleted_doctype": doctype, "creation": [">", parse_dt(since)]},
		fields=["deleted_name"],
		limit_page_length=0,
	)
	deleted.extend(g["deleted_name"] for g in gone if g.get("deleted_name"))
	return {"items": items, "deleted": sorted(set(deleted))}
