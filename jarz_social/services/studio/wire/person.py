"""Person and PersonRef (API_CONTRACT 2.2, 2.13)."""

from __future__ import annotations

from jarz_social.services.studio.wire._fmt import hhmm
from jarz_social.services.studio.wire.actions import actions_for

CLAUDE_KEY = "claude"


def person_ref(row) -> dict:
	"""``{key, full_name}`` from a Studio Person row."""
	return {"key": row.get("person_key"), "full_name": row.get("full_name") or row.get("person_key")}


def claude_ref() -> dict:
	return {"key": CLAUDE_KEY, "full_name": "Claude"}


def person(row, roles=()) -> dict:
	"""The ``Person`` shape. ``has_login`` is true when a login is linked."""
	user = row.get("user") or None
	return {
		"key": row.get("person_key"),
		"full_name": row.get("full_name"),
		"studio_role": row.get("studio_role"),
		"user": user,
		"has_login": bool(user),
		"must_rate": bool(row.get("must_rate")),
		"enabled": bool(row.get("enabled")),
		"sort_order": int(row.get("sort_order") or 0),
		"quiet_from": hhmm(row.get("quiet_from")),
		"quiet_to": hhmm(row.get("quiet_to")),
		"digest_enabled": bool(row.get("digest_enabled")),
		"digest_time": hhmm(row.get("digest_time")),
		"actions": actions_for("Person", roles, row),
	}
