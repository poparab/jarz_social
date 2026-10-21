"""Whitelisted results endpoints (button "Pull results now" on Social Account Settings)."""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe.utils import get_datetime, now_datetime

ALLOWED_ROLES = {"Social Editor", "Social Approver", "System Manager"}
PULL_NOW_DAYS = 8


def _check_roles() -> None:
	if not ALLOWED_ROLES.intersection(set(frappe.get_roles())):
		frappe.throw("Only Social Editor or Social Approver may pull results.", frappe.PermissionError)


@frappe.whitelist()
def pull_now(post: str | None = None) -> dict:
	"""Pull insights now (bucket "manual") for one post, or every post Published in the last 8 days."""
	_check_roles()
	from jarz_social.services import insights

	if post:
		names = [post]
	else:
		cutoff = get_datetime(now_datetime()) - timedelta(days=PULL_NOW_DAYS)
		names = frappe.get_all(
			"Social Post",
			filters={"status": "Published", "published_at": [">=", cutoff], "ig_media_id": ["is", "set"]},
			pluck="name",
			limit_page_length=0,
		)
	pulled, errors = [], []
	for name in names:
		try:
			if insights.pull_post(name, "manual"):
				pulled.append(name)
			frappe.db.commit()
		except Exception as err:
			frappe.db.rollback()
			errors.append({"post": name, "error": str(err)[:300]})
	return {"pulled": len(pulled), "posts": pulled, "errors": errors}
