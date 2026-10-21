"""Caption library helpers (v2)."""

from __future__ import annotations

import frappe

ROLES = ("Social Editor", "Social Approver", "Social Moderator", "System Manager")
FIELDS = ["name", "snippet_name", "kind", "language", "body", "use_count"]


@frappe.whitelist()
def list_snippets(kind=None, language=None):
	"""Active snippets only. A snippet in 'Both' matches any language filter."""
	frappe.only_for(ROLES)
	filters = {"active": 1}
	if kind:
		filters["kind"] = kind
	if language:
		filters["language"] = ["in", [language, "Both"]]
	return frappe.get_all(
		"Social Caption Snippet", filters=filters, fields=FIELDS, order_by="use_count desc, snippet_name asc"
	)


@frappe.whitelist()
def bump(name):
	"""Count one use of a snippet. Atomic increment."""
	frappe.only_for(ROLES)
	if not frappe.db.exists("Social Caption Snippet", name):
		frappe.throw(f"Snippet {name} not found.")
	frappe.db.sql(
		"update `tabSocial Caption Snippet` set use_count = ifnull(use_count, 0) + 1 where name = %s",
		(name,),
	)
	return frappe.db.get_value("Social Caption Snippet", name, "use_count")
