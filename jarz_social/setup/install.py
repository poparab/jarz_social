"""Install / migrate hooks for Jarz Social.

* ``ensure_roles`` is idempotent and runs on install and on every migrate.
* ``seed_default_slots`` runs on install only, and only when the slots table is empty.

The slot list below is a PLACEHOLDER chosen by the scaffold, not a decision by the owner.
Change it in Social Account Settings > Posting slots.
"""

from __future__ import annotations

ROLES = ("Social Editor", "Social Approver", "Social Moderator")

# (weekday, "HH:MM:SS", slot_kind, label)
DEFAULT_SLOTS = (
	("Sunday", "20:00:00", "Reel", "Reel 1"),
	("Monday", "20:00:00", "Reel", "Reel 2"),
	("Tuesday", "20:00:00", "Reel", "Reel 3"),
	("Wednesday", "20:00:00", "Reel", "Reel 4"),
	("Thursday", "20:00:00", "Reel", "Reel 5"),
	("Monday", "14:00:00", "Static or Carousel", "Static 1"),
	("Thursday", "14:00:00", "Static or Carousel", "Static 2"),
)


def build_default_slots() -> list[dict]:
	return [
		{"weekday": day, "slot_time": at, "slot_kind": kind, "label": label}
		for (day, at, kind, label) in DEFAULT_SLOTS
	]


def ensure_roles() -> None:
	import frappe

	for role in ROLES:
		if frappe.db.exists("Role", role):
			continue
		frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
			ignore_permissions=True
		)


def seed_default_slots() -> bool:
	"""Fill the slots table once. Returns True when rows were added."""
	import frappe

	settings = frappe.get_single("Social Account Settings")
	if settings.get("slots"):
		return False
	for row in build_default_slots():
		settings.append("slots", row)
	settings.flags.ignore_permissions = True
	settings.save()
	return True


def after_install() -> None:
	ensure_roles()
	seed_default_slots()


def after_migrate() -> None:
	ensure_roles()
