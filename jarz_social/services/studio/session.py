"""Who is the caller, as the Studio app needs to know."""

from __future__ import annotations

import frappe
from frappe.utils import now_datetime

from jarz_social.services.studio import actor, settings


def me() -> dict:
	user = frappe.session.user
	roles = [r for r in settings.STUDIO_ROLES if r in actor.user_roles(user)]
	full_name = frappe.db.get_value("User", user, "full_name") or user
	return {
		"user": user,
		"full_name": full_name,
		"roles": roles,
		"is_founder": "Studio Founder" in roles,
		"mode": settings.get_settings().get("mode") or "Shadow",
		"server_time": str(now_datetime()),
	}
