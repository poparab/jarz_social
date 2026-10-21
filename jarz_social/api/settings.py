"""Settings page actions: the Test connection and Run health check buttons."""

from __future__ import annotations

import frappe
from frappe.utils import now_datetime

from jarz_social.services import health, meta_client
from jarz_social.services.meta_client import MetaAPIError

SETTINGS = "Social Account Settings"


def summarize_limit(resp: dict) -> dict:
	"""content_publishing_limit returns {"data": [{"quota_usage": n, "config": {...}}]}."""
	row = ((resp or {}).get("data") or [{}])[0]
	cfg = row.get("config") or {}
	return {
		"quota_usage": row.get("quota_usage"),
		"quota_total": cfg.get("quota_total"),
		"quota_duration": cfg.get("quota_duration"),
	}


def format_status(profile: dict, limit: dict, page_name: str | None, problems: list[str]) -> str:
	if problems and not profile:
		return "Failed: " + "; ".join(problems)[:300]
	bits = [f"OK: @{profile.get('username')}", f"{profile.get('followers_count', '?')} followers"]
	if limit.get("quota_total") is not None:
		bits.append(f"publishing {limit.get('quota_usage')}/{limit.get('quota_total')} in 24h")
	if page_name:
		bits.append(f"Page: {page_name}")
	if problems:
		bits.append("Warnings: " + "; ".join(problems))
	return " | ".join(bits)[:300]


@frappe.whitelist()
def test_connection():
	frappe.only_for(("Social Approver", "System Manager"))
	s = frappe.get_single(SETTINGS)
	profile, limit, page_name, problems = {}, {}, None, []
	if not s.ig_user_id:
		problems.append("Instagram user id is not set")
	else:
		try:
			profile = meta_client.graph_get(
				s.ig_user_id, {"fields": "username,followers_count"}, step="test_connection"
			) or {}
		except MetaAPIError as err:
			problems.append(f"Instagram: {err}")
		try:
			limit = summarize_limit(
				meta_client.graph_get(
					f"{s.ig_user_id}/content_publishing_limit",
					{"fields": "quota_usage,config"},
					step="test_limit",
				)
			)
		except MetaAPIError as err:
			problems.append(f"Publishing limit: {err}")
	if s.fb_page_id:
		try:
			page = meta_client.graph_get(s.fb_page_id, {"fields": "name"}, channel="Facebook", step="test_page")
			page_name = (page or {}).get("name")
		except MetaAPIError as err:
			problems.append(f"Facebook Page: {err}")
	status = format_status(profile, limit, page_name, problems)
	frappe.db.set_value(SETTINGS, SETTINGS, {"connection_status": status, "last_checked_at": now_datetime()})
	frappe.db.commit()
	return {
		"ok": bool(profile) and not problems,
		"status": status,
		"profile": profile,
		"limit": limit,
		"page_name": page_name,
		"problems": problems,
	}


@frappe.whitelist()
def run_health_check():
	"""Run the full health check now (the Run health check button). Alerts only on a status change."""
	frappe.only_for(("Social Approver", "System Manager"))
	return health.run_check(notify=True)
