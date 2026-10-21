"""Manual publish action for approvers."""

from __future__ import annotations

import frappe
from frappe.utils import cint

from jarz_social.services import publisher


@frappe.whitelist()
def publish_now(name):
	"""Queue a Scheduled, approved post now, ignoring its slot time. Kill switch must be on."""
	frappe.only_for(("Social Approver", "System Manager"))
	if not cint(frappe.db.get_single_value("Social Account Settings", "publishing_enabled")):
		frappe.throw("Publishing is switched off (kill switch). Turn it on in Social Account Settings first.")
	doc = frappe.get_doc("Social Post", name)
	if doc.status != "Scheduled":
		frappe.throw(f"Only a Scheduled post can be published now (this one is {doc.status}).")
	if not publisher.approval_ok(doc):
		frappe.throw("This post is not approved, or changed after approval. Approve it again first.")
	frappe.db.set_value("Social Post", name, "next_attempt_at", None)
	frappe.db.commit()
	publisher.enqueue_publish(name)
	return {"queued": True, "name": name}
