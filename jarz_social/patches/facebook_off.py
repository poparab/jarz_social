"""Instagram only: set ``post_to_facebook`` to 0 on every Social Post that is not published yet.

The old system never posted to Facebook, and the field used to default to 1. ``post_to_facebook`` is part of the content
hash, so an approved post keeps its approval: when its stored hashes matched the content before the change, they are
moved to the hash of the same content with Facebook off (nothing else about the approval changes). Idempotent.
"""

from __future__ import annotations

import frappe

from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic

DONE_STATES = ("Published",)


def hashes_after(values: dict, urls, content_hash, approval_hash) -> dict:
	"""The field changes for one post. ``values``: the hashed fields as stored (Facebook still as it was)."""
	before = logic.compute_content_hash(values, urls)
	after = logic.compute_content_hash({**values, "post_to_facebook": 0}, urls)
	out = {"post_to_facebook": 0}
	if content_hash == before:
		out["content_hash"] = after
		if approval_hash == before:
			out["approval_hash"] = after
	return out


def execute():
	rows = frappe.get_all(
		"Social Post",
		filters={"status": ["not in", list(DONE_STATES)], "post_to_facebook": 1},
		fields=["name", "content_hash", "approval_hash", *logic.HASH_FIELDS],
		limit_page_length=0,
	)
	for r in rows:
		urls = frappe.get_all(
			"Post Asset", filters={"parent": r["name"], "parenttype": "Social Post"}, pluck="url", order_by="idx asc", limit_page_length=0
		)
		changes = hashes_after({k: r.get(k) for k in logic.HASH_FIELDS}, urls, r.get("content_hash"), r.get("approval_hash"))
		frappe.db.set_value("Social Post", r["name"], changes, update_modified=False)
	frappe.db.commit()
