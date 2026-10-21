"""Install / migrate hooks for Jarz Social.

* ``ensure_roles`` is idempotent and runs on install and on every migrate.
* ``seed_default_slots`` runs on install only, and only when the slots table is empty.
* ``fill_new_defaults`` runs on every migrate: a Single doctype ignores the default of a field
  added later, so each default is written once, only where the field was never stored.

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


SETTINGS = "Social Account Settings"

# field -> (default, kind). kind "text" means an empty string also counts as "never set";
# for every other kind only a missing / NULL stored value does, so a Check the owner switched
# off (stored 0) or a number they set to 0 is left alone.
NEW_DEFAULTS = {
	"health_check_before_post_min": (30, "num"),
	"attribution_window_days": (7, "num"),
	"tracking_base_url": ("https://orderjarz.com", "text"),
	"utm_campaign_default": ("jarz_social", "text"),
	"fatigue_enabled": (1, "num"),
	"fatigue_recent_days": (3, "num"),
	"fatigue_baseline_days": (7, "num"),
	"fatigue_ctr_drop_pct": (25, "num"),
	"fatigue_min_frequency": (2.5, "num"),
	"fatigue_min_spend": (200, "num"),
	"weekly_digest_enabled": (1, "num"),
	"weekly_digest_day": ("Monday", "text"),
}


def defaults_to_apply(stored: dict, defaults: dict | None = None) -> dict:
	"""Pick the defaults to write. ``stored`` maps field -> stored value for rows that exist."""
	out = {}
	for field, (value, kind) in (defaults or NEW_DEFAULTS).items():
		if field not in stored or stored[field] is None:
			out[field] = value
		elif kind == "text" and str(stored[field]).strip() == "":
			out[field] = value
	return out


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


def fill_new_defaults() -> dict:
	"""Write the defaults of fields added after the Single was first saved. Idempotent."""
	import frappe

	rows = frappe.db.sql(
		"select field, value from `tabSingles` where doctype = %s and field in %s",
		(SETTINGS, tuple(NEW_DEFAULTS)),
	)
	todo = defaults_to_apply({r[0]: r[1] for r in rows})
	for field, value in todo.items():
		frappe.db.set_single_value(SETTINGS, field, value)
	return todo


def after_install() -> None:
	ensure_roles()
	seed_default_slots()


def after_migrate() -> None:
	ensure_roles()
	try:
		fill_new_defaults()
	except Exception:
		import frappe

		frappe.log_error(title="jarz_social: fill_new_defaults failed")
