"""Whitelisted attribution endpoints: tracking links, the Ads Manager url template, recompute."""

from __future__ import annotations

import frappe

from jarz_social.services import attribution

RECOMPUTE_ROLES = {"Social Approver", "System Manager"}
ADS_URL_TEMPLATE = "utm_source=meta&utm_medium=paid&utm_campaign={{campaign.id}}&utm_content={{ad.id}}"


@frappe.whitelist()
def get_tracking_links(post: str) -> dict:
	"""Instagram and Facebook tracking links of one post (needs read permission on it)."""
	doc = frappe.get_doc("Social Post", post)
	doc.check_permission("read")
	return {
		"instagram": attribution.tracking_link(doc, "instagram"),
		"facebook": attribution.tracking_link(doc, "facebook"),
	}


@frappe.whitelist()
def get_ads_url_template() -> str:
	"""The URL parameters to paste into Ads Manager so ad orders carry the ad id."""
	return ADS_URL_TEMPLATE


@frappe.whitelist()
def recompute(post: str | None = None) -> dict:
	"""Recompute attribution: one post right now, or everything (posts + ads) in the background."""
	if not RECOMPUTE_ROLES.intersection(set(frappe.get_roles())) and frappe.session.user != "Administrator":
		frappe.throw(
			"Only Social Approver or System Manager may recompute attribution.", frappe.PermissionError
		)
	if post:
		attribution.recompute_posts([post])
		frappe.db.commit()
		return {"queued": False, "post": post}
	frappe.enqueue("jarz_social.services.attribution.run_daily", queue="long", timeout=600)
	return {"queued": True}
