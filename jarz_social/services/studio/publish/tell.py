"""The people told about a post (SYSTEM_DESIGN section 7). In-app rows through ``studio.notify``; never raises."""

from __future__ import annotations

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import lifecycle_facts, notify

POST = "Social Post"


def _title(name: str) -> str:
	try:
		row = frappe.db.get_value(POST, name, ["title", "studio_piece"], as_dict=True) or {}
		if row.get("studio_piece"):
			return frappe.db.get_value("Studio Piece", row["studio_piece"], "title") or name
		return row.get("title") or name
	except Exception:
		return name


def founder_and_lead() -> list[str]:
	users = lifecycle_facts.users_with_role(actors.FOUNDER) + lifecycle_facts.users_with_role(actors.LEAD)
	return list(dict.fromkeys(users))


def poster_users(channel: str | None, assignee: str | None = None) -> list[str]:
	"""Who posts a hand-posted kind: its owner when he has a login, else by kind (C3): the story lead posts story
	photos, the founder posts statics and carousels."""
	if assignee:
		user = frappe.db.get_value("Studio Person", assignee, "user")
		if user:
			return [user]
	if channel == "Story":
		return lifecycle_facts.users_with_role(actors.STORY_LEAD)
	return lifecycle_facts.users_with_role(actors.FOUNDER)


def _safe(fn, *a):
	try:
		return fn(*a)
	except Exception:
		try:
			frappe.log_error(title="Studio publisher: notification failed", message=frappe.get_traceback())
		except Exception:
			pass
		return None


def posted(name: str) -> None:
	"""A post went out: ``lifecycle.on_post_published`` restages the piece and tells the founder and lead."""
	from jarz_social.services.studio import lifecycle

	_safe(lifecycle.on_post_published, name)


def failed(name: str, reason: str) -> None:
	_safe(
		notify.notify,
		"post_failed",
		founder_and_lead(),
		f"A post did not go out: {_title(name)}",
		str(reason or "")[:500],
		(POST, name),
		f"/calendar/post/{name}",
	)


def missed(name: str, grace_h) -> None:
	_safe(
		notify.notify,
		"post_missed",
		founder_and_lead(),
		f"A post was missed: {_title(name)}",
		f"It was more than {grace_h:g} h past its slot and was not sent. Move its slot to send it.",
		(POST, name),
		f"/calendar/post/{name}",
	)


def ready_to_post(name: str, channel: str | None, assignee: str | None) -> None:
	_safe(
		notify.notify,
		"ready_to_post",
		poster_users(channel, assignee),
		f"Post it now: {_title(name)}",
		"It is time. Open it, post it, then tap I posted it.",
		(POST, name),
		f"/calendar/post/{name}",
	)


def hand_late(name: str) -> None:
	_safe(
		notify.notify,
		"waited_too_long",
		founder_and_lead(),
		f"Not posted yet: {_title(name)}",
		"Its slot passed and the post is not on the account yet.",
		(POST, name),
		f"/calendar/post/{name}",
	)
