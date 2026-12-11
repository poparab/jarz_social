"""The people told about a post (SYSTEM_DESIGN section 7). In-app rows through ``studio.notify``; never raises."""

from __future__ import annotations

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import lifecycle_facts, notify, words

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
		words.line("note.post_failed", title=_title(name)),
		str(reason or "")[:500],
		(POST, name),
		f"/calendar/post/{name}",
	)


def missed(name: str, grace_h) -> None:
	_safe(
		notify.notify,
		"post_missed",
		founder_and_lead(),
		words.line("note.post_missed", title=_title(name)),
		words.line("note.post_missed_body", h=f"{grace_h:g}"),
		(POST, name),
		f"/calendar/post/{name}",
	)


def ready_to_post(name: str, channel: str | None, assignee: str | None) -> None:
	_safe(
		notify.notify,
		"ready_to_post",
		poster_users(channel, assignee),
		words.line("note.post_now", title=_title(name)),
		words.line("note.post_now_body"),
		(POST, name),
		f"/calendar/post/{name}",
	)


def lead_users() -> list[str]:
	return lifecycle_facts.users_with_role(actors.LEAD)


def _person_user(assignee: str | None) -> list[str]:
	user = frappe.db.get_value("Studio Person", assignee, "user") if assignee else None
	return [user] if user else []


def hand_post_soon(name: str, assignee: str | None, slot) -> None:
	"""30 minutes before a By hand feed post's slot: the named poster, else the lead. One row per user, post and day."""
	from jarz_social.services.studio.timefmt import parse_dt

	_safe(
		notify.notify,
		"ready_to_post",
		_person_user(assignee) or lead_users(),
		words.line("note.hand_post_soon", title=_title(name), time=parse_dt(slot).strftime("%H:%M") if parse_dt(slot) else ""),
		words.line("note.post_now_body"),
		(POST, name),
		f"/calendar/post/{name}",
	)


def hand_didnt_go(name: str, assignee: str | None) -> None:
	"""45 minutes after the slot and still not posted: the lead and the named poster."""
	_safe(
		notify.notify,
		"waited_too_long",
		list(dict.fromkeys(lead_users() + _person_user(assignee))),
		words.line("note.hand_didnt_go", title=_title(name)),
		words.line("note.not_posted_body"),
		(POST, name),
		f"/calendar/post/{name}",
	)


def hand_late(name: str) -> None:
	_safe(
		notify.notify,
		"waited_too_long",
		founder_and_lead(),
		words.line("note.not_posted", title=_title(name)),
		words.line("note.not_posted_body"),
		(POST, name),
		f"/calendar/post/{name}",
	)


def tiktok_draft_sent(name: str, assignee: str | None = None) -> None:
	"""A photo draft is in the founder's TikTok inbox: he adds a sound and posts."""
	_safe(
		notify.notify,
		"ready_to_post",
		poster_users("TikTok", assignee),
		words.line("note.post_now", title=_title(name)),
		words.line("tiktok.draft_sent"),
		(POST, name),
		f"/calendar/post/{name}",
	)


def tiktok_by_hand(name: str, why, assignee: str | None = None) -> None:
	"""The draft could not be sent: the card falls back to by hand and says why (``why`` is a words Line)."""
	_safe(
		notify.notify,
		"ready_to_post",
		poster_users("TikTok", assignee),
		words.line("note.post_now", title=_title(name)),
		words.line("tiktok.by_hand", why=why),
		(POST, name),
		f"/calendar/post/{name}",
	)
