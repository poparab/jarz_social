"""Bulk lookups the list endpoints share: people, flavours, media and child-table rows for a page of parents.

One query per kind per page (never one per row). Every function returns plain dicts keyed by the linked name.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import actor
from jarz_social.services.studio.wire import flavours as flavour_wire
from jarz_social.services.studio.wire import media as media_wire
from jarz_social.services.studio.wire import person as person_wire

MEDIA_FIELDS = [
	"name", "kind", "cdn_url", "thumb_url", "poster_url", "feed_url", "width", "height", "duration_s", "lang",
]  # fmt: skip


FLAVOUR_FIELDS = ["name", "flavour_id", "flavour_name", "status", "available_from", "available_to"]  # what the refs and the gate read


def bulk(doctype, names, fields, key="name") -> dict:
	"""``{key value: row}`` for the rows of ``doctype`` whose ``key`` is in ``names`` (blanks ignored)."""
	wanted = sorted({n for n in names if n})
	if not wanted:
		return {}
	rows = frappe.get_all(doctype, filters={key: ["in", wanted]}, fields=sorted({*fields, key}), limit_page_length=0)
	return {r[key]: r for r in rows}


def child_rows(child_doctype, parent_doctype, parents, fields, order_by="idx asc") -> dict:
	"""``{parent name: [child rows in row order]}`` of a child table, for a list of parent names."""
	parents = sorted({p for p in parents if p})
	if not parents:
		return {}
	rows = frappe.get_all(
		child_doctype,
		filters={"parent": ["in", parents], "parenttype": parent_doctype},
		fields=list(dict.fromkeys([*fields, "parent", "idx"])),
		parent_doctype=parent_doctype,
		order_by=order_by,
		limit_page_length=0,
	)
	out: dict[str, list] = {}
	for r in sorted(rows, key=lambda r: (r.get("idx") or 0)):
		out.setdefault(r["parent"], []).append(r)
	return out


def person_refs(names) -> dict:
	"""``{Studio Person name: PersonRef}``."""
	rows = bulk("Studio Person", names, ["name", "person_key", "full_name"])
	return {n: person_wire.person_ref(r) for n, r in rows.items()}


def flavour_refs(parent_doctype, child_doctype, parents) -> dict:
	"""``{parent name: [FlavourRef]}`` from a flavours child table whose rows carry ``flavour``."""
	rows = child_rows(child_doctype, parent_doctype, parents, ["flavour"])
	names = {r["flavour"] for rs in rows.values() for r in rs}
	flavours = bulk("Studio Flavour", names, ["name", "flavour_id", "flavour_name"])
	return {
		p: [flavour_wire.flavour_ref(flavours[r["flavour"]]) for r in rs if r["flavour"] in flavours]
		for p, rs in rows.items()
	}


def media_objects(names) -> dict:
	"""``{Studio Media name: Media}``."""
	return {n: media_wire.media(r) for n, r in bulk("Studio Media", names, MEDIA_FIELDS).items()}


def my_person_key() -> str | None:
	return actor.person_for_user()


def my_author() -> tuple[str, str]:
	"""``(key, full name)`` of the caller for a note: the Studio Person, else the login itself."""
	user = frappe.session.user
	row = frappe.db.get_value("Studio Person", {"user": user}, ["person_key", "full_name"], as_dict=True)
	if row:
		return row.get("person_key"), row.get("full_name") or row.get("person_key")
	full = frappe.db.get_value("User", user, "full_name")
	return user, full or user
