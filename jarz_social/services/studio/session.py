"""Who is the caller, as the Studio app needs to know (API_CONTRACT 3.1)."""

from __future__ import annotations

import json
import re

import frappe

from jarz_social.services.studio import actor, settings
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.timefmt import now_iso
from jarz_social.services.studio.wire.person import person_ref

SEEN_HELP_KEY = "studio_seen_help"
HELP_KEY_RE = re.compile(r"^[a-z0-9_]{1,64}$")

# Nav entries in order: (key, label, route, in_bar). The bottom bar is the first five.
NAV = (
	("today", "Today", "/today", True),
	("inbox", "Inbox", "/inbox/approve", True),
	("calendar", "Calendar", "/calendar", True),
	("pieces", "Pieces", "/pieces", True),
	("more", "More", "/more", True),
	("shoots", "Shoots", "/shoots", False),
	("assets", "Assets", "/assets", False),
	("references", "References", "/references", False),
	("paid", "Paid", "/paid", False),
	("results", "Results", "/results", False),
	("reports", "Reports", "/reports", False),
	("settings", "Settings", "/settings", False),
)
_BAR = ("today", "inbox", "calendar", "pieces", "more")
NAV_KEYS = {
	"Studio Founder": _BAR + ("shoots", "assets", "references", "paid", "results", "reports", "settings"),
	"Studio Marketing Lead": _BAR + ("shoots", "assets", "references", "paid", "results", "reports", "settings"),  # reads; changes moments
	"Studio Creator": _BAR + ("shoots", "assets", "references", "results"),  # the scorecard lines the system cannot read
	"Studio Story Lead": _BAR + ("assets",),
}
# Highest first: the studio_role a login without a Person row is shown as.
ROLE_NAMES = (
	("Studio Founder", "Founder"),
	("Studio Marketing Lead", "Marketing Lead"),
	("Studio Creator", "Creator"),
	("Studio Story Lead", "Story Lead"),
	("Studio Moderator", "Moderator"),
)

PERSON_FIELDS = ["name", "person_key", "full_name", "studio_role"]

FEATURE_RESTRUCTURE = "studio_restructure"
RESTRUCTURE_SETTING = "studio_restructure"  # Studio Settings: off | founder only | everyone
RESTRUCTURE_VALUES = ("off", "founder only", "everyone")
PEOPLE_ROLES = (actor.FOUNDER, actor.LEAD, actor.CREATOR, actor.STORY_LEAD)


def features_for(roles, setting) -> list[str]:
	"""The switches this login has, as strings the app reads. ``studio_restructure`` (restructure C): off for nobody,
	founder only for the founder (the Studio Founder role, or System Manager), everyone for the four people who use the
	app. Pure: ``setting`` is the value of Studio Settings ``studio_restructure``; anything else counts as off."""
	value = str(setting or "off").strip().lower()
	out = []
	if value == "everyone" and set(roles or ()).intersection(PEOPLE_ROLES + (actor.SYSTEM_MANAGER,)):
		out.append(FEATURE_RESTRUCTURE)
	elif value == "founder only" and actor.is_founder(roles):
		out.append(FEATURE_RESTRUCTURE)
	return out


def nav_for(roles, badges=None) -> list[dict]:
	"""The entries ``roles`` may open, in order. ``badges`` maps a nav key to a count (later groups supply them)."""
	allowed = set()
	for r in roles:
		allowed.update(NAV_KEYS.get(r, ()))
	badges = badges or {}
	return [
		{"key": k, "label": label, "route": route, "in_bar": bar, "badge": badges.get(k) or None}
		for k, label, route, bar in NAV
		if k in allowed
	]


def seen_help(user) -> list[str]:
	raw = frappe.defaults.get_user_default(SEEN_HELP_KEY, user)
	try:
		data = json.loads(raw) if isinstance(raw, str) else raw
	except ValueError:
		data = None
	return [str(k) for k in data] if isinstance(data, list) else []


def csrf_token() -> str | None:
	"""The CSRF token the app sends as ``X-Frappe-CSRF-Token`` on every POST (contract v1.5).

	Only a cookie session has one. A request signed with an API key or token (``Authorization`` header) needs none, and
	Guest has no session: both get ``None``."""
	if frappe.session.user == "Guest":
		return None
	try:
		if frappe.get_request_header("Authorization"):
			return None
	except Exception:  # no request (a job, a console): nothing to protect
		pass
	try:
		from frappe.sessions import get_csrf_token

		return get_csrf_token() or None
	except Exception:
		return None


def me() -> dict:
	user = frappe.session.user
	have = actor.user_roles(user)
	roles = [r for r in settings.STUDIO_ROLES if r in have]
	row = frappe.db.get_value("Studio Person", {"user": user}, PERSON_FIELDS, as_dict=True)
	full_name = (row or {}).get("full_name") or frappe.db.get_value("User", user, "full_name") or user
	studio_role = (row or {}).get("studio_role")
	if not studio_role:
		studio_role = next((label for name, label in ROLE_NAMES if name in roles), None)
	return {
		"user": user,
		"full_name": full_name,
		"roles": roles,
		"is_founder": "Studio Founder" in roles,
		"mode": settings.get_settings().get("mode") or "Shadow",
		"server_time": now_iso(),
		"person": person_ref(row) if row else None,
		"studio_role": studio_role,
		"home_route": "/today",
		"nav": nav_for(roles),
		"seen_help": seen_help(user),
		"csrf_token": csrf_token(),
		"features": features_for(have, settings.get_settings().get(RESTRUCTURE_SETTING)),
	}


def help_seen(key) -> dict:
	"""Remember that this login has seen the help sheet or walkthrough ``key``."""
	key = str(key or "").strip()
	if not HELP_KEY_RE.match(key):
		raise StudioValidationError("key is lower-case letters, digits and underscores, up to 64.", field="key")
	user = frappe.session.user
	seen = seen_help(user)
	if key not in seen:
		seen.append(key)
		frappe.defaults.set_user_default(SEEN_HELP_KEY, json.dumps(seen), user)
	return {"seen_help": seen}
