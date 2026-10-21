"""Whitelisted entry points for the (read-only) paid-ads sync."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint

ALLOWED_ROLES = {"System Manager", "Social Approver"}


def _require(roles: set[str]) -> None:
	if frappe.session.user == "Administrator":
		return
	if not roles.intersection(set(frappe.get_roles())):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


@frappe.whitelist()
def sync_now(days=None) -> dict:
	"""Settings button "Sync ads now": re-pull the last `days` (default ads_lookback_days)."""
	_require(ALLOWED_ROLES)
	from jarz_social.services import ads_insights

	since = ads_insights.lookback_since(cint(days) or None)
	frappe.enqueue(
		"jarz_social.services.ads_insights.sync",
		queue="long", timeout=3000, since=since, job_id="social-ads-sync", deduplicate=True,
	)
	return {"queued": True, "since": since}


@frappe.whitelist()
def backfill(since) -> dict:
	"""System Manager only: pull history from `since` (YYYY-MM-DD) to today, in 7-day chunks."""
	_require({"System Manager"})
	from frappe.utils import getdate

	since = str(getdate(since))
	frappe.enqueue(
		"jarz_social.services.ads_insights.sync",
		queue="long", timeout=7200, since=since, job_id="social-ads-sync", deduplicate=True,
	)
	return {"queued": True, "since": since}
