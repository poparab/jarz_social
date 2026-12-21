"""Who is acting: Studio role names, role predicates and the login-to-person lookup.

The predicates are pure over a role list; ``person_for_user``, ``user_roles`` and ``assert_role`` read the
site. This is the one place that knows what each role may do.
"""

from __future__ import annotations

FOUNDER = "Studio Founder"
LEAD = "Studio Marketing Lead"
CREATOR = "Studio Creator"
STORY_LEAD = "Studio Story Lead"
SERVICE = "Studio Service"
UPLOADER = "Studio Uploader"
SYSTEM_MANAGER = "System Manager"

FOUNDER_ROLES = (FOUNDER, SYSTEM_MANAGER)
LEAD_ROLES = (LEAD,)
SERVICE_ROLES = (SERVICE,)


def is_founder(roles) -> bool:
	"""Only the Studio Founder (or System Manager) may answer a Decision, approve or write the [L1] fields."""
	return bool(set(roles or ()).intersection(FOUNDER_ROLES))


# What the Marketing Lead may approve and send back (Abdelrahman, 21 Dec 2026: "let Marketing Lead approve statics too").
# Reels, trials, carousels and stories stay the founder's.
LEAD_APPROVE_FORMATS = ("static",)


def can_approve(roles, piece_format) -> bool:
	"""May approve a version of a piece of this format, send it back or clear its review: the founder any piece, the
	Marketing Lead a static."""
	if is_founder(roles):
		return True
	return piece_format in LEAD_APPROVE_FORMATS and bool(set(roles or ()).intersection(LEAD_ROLES))


def approve_formats(roles) -> tuple | None:
	"""The piece formats this caller approves: None for every format (the founder), else a tuple (maybe empty)."""
	if is_founder(roles):
		return None
	return LEAD_APPROVE_FORMATS if set(roles or ()).intersection(LEAD_ROLES) else ()


def is_service(roles) -> bool:
	"""The studio-bot API user. System Manager counts as a system actor too."""
	return bool(set(roles or ()).intersection(SERVICE_ROLES + (SYSTEM_MANAGER,)))


def can_review(roles) -> bool:
	"""Founder or Marketing Lead (the Sunday review)."""
	return bool(set(roles or ()).intersection(FOUNDER_ROLES + LEAD_ROLES))


def person_for_user(user: str | None = None) -> str | None:
	"""The Studio Person key of a login (default: the session user), or None while none is linked."""
	import frappe

	return frappe.db.get_value("Studio Person", {"user": user or frappe.session.user}, "name") or None


def user_roles(user: str | None = None) -> list[str]:
	import frappe

	return list(frappe.get_roles(user or frappe.session.user))


def assert_role(*roles: str) -> None:
	"""Throw PermissionError unless the session user has one of ``roles`` (System Manager always passes)."""
	import frappe

	have = set(user_roles())
	if SYSTEM_MANAGER in have or have.intersection(roles):
		return
	frappe.throw("Not permitted: needs one of " + ", ".join(roles), frappe.PermissionError)
