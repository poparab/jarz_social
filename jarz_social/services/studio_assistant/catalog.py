"""What the model is told about the Studio (a cached block) and what is read about the caller (per call).

The shared block lists people, flavours, the open pieces of the last 30 days, upcoming shoots with their open shots and the
posts of the next 7 days. The model may answer with an id from it; the server checks every id against the SAME lists
(``draft.py``) and again at confirm, so a made-up id never reaches an endpoint.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import frappe

from jarz_social.services.studio import actor

MAX_PIECES = 120
MAX_SHOOTS = 15
MAX_SHOTS = 60
MAX_POSTS = 40
MAX_TASKS = 40
PIECE_DAYS = 30
POST_DAYS = 7
DONE_STAGES = ("Posted", "Read")
OPEN_SHOOT = ("Done", "Skipped")


def _s(value: Any, limit: int = 80) -> str:
	return " ".join(str(value or "").split())[:limit]


def _iso(value: Any) -> str:
	if isinstance(value, (datetime, date)):
		return value.isoformat(sep=" ")[:16] if isinstance(value, datetime) else value.isoformat()
	return str(value or "")[:16]


def today_str() -> str:
	return str(frappe.utils.nowdate())


def people() -> list[dict[str, Any]]:
	rows = frappe.get_all(
		"Studio Person",
		filters={"enabled": 1},
		fields=["name", "person_key", "full_name", "studio_role", "user"],
		order_by="sort_order asc",
	)
	return [
		{
			"key": r.get("person_key") or r.get("name"),
			"name": r.get("full_name") or r.get("name"),
			"role": r.get("studio_role") or "",
			"user": r.get("user") or "",
		}
		for r in rows
	]


def flavours() -> list[dict[str, Any]]:
	rows = frappe.get_all(
		"Studio Flavour",
		filters={"archived": 0},
		fields=["name", "flavour_id", "flavour_name", "status", "name_keywords"],
		order_by="sort_order asc",
	)
	return [
		{
			"id": r.get("flavour_id") or r.get("name"),
			"name": r.get("flavour_name") or r.get("name"),
			"status": r.get("status") or "",
			"keywords": _s(r.get("name_keywords"), 120),
		}
		for r in rows
	]


def pieces(today: str) -> list[dict[str, Any]]:
	since = (date.fromisoformat(today) - timedelta(days=PIECE_DAYS)).isoformat()
	rows = frappe.get_all(
		"Studio Piece",
		filters=[["archived", "=", 0], ["stage", "not in", list(DONE_STAGES)], ["modified", ">=", since]],
		fields=["name", "title", "title_ar", "stage", "assignee", "due_date", "format", "current_version"],
		order_by="modified desc",
		limit_page_length=MAX_PIECES,
	)
	return [
		{
			"id": r["name"],
			"title": _s(r.get("title"), 90),
			"title_ar": _s(r.get("title_ar"), 90),
			"stage": r.get("stage") or "",
			"assignee": r.get("assignee") or "",
			"due": _iso(r.get("due_date"))[:10],
			"format": r.get("format") or "",
			"current_version": r.get("current_version") or "",
		}
		for r in rows
	]


def shoots(today: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
	rows = frappe.get_all(
		"Studio Shoot",
		filters=[["archived", "=", 0], ["shoot_date", ">=", today], ["status", "not in", list(OPEN_SHOOT)]],
		fields=["name", "title", "shoot_date", "shoot_time", "status"],
		order_by="shoot_date asc",
		limit_page_length=MAX_SHOOTS,
	)
	out = [
		{"id": r["name"], "title": _s(r.get("title"), 90), "date": _iso(r.get("shoot_date"))[:10], "status": r.get("status") or ""}
		for r in rows
	]
	if not out:
		return out, []
	shot_rows = frappe.get_all(
		"Studio Shot",
		filters=[["archived", "=", 0], ["done", "=", 0], ["shoot", "in", [s["id"] for s in out]]],
		fields=["name", "shoot", "what", "setup", "sort_order"],
		order_by="sort_order asc",
		limit_page_length=MAX_SHOTS,
	)
	shots = [
		{"id": r["name"], "shoot": r.get("shoot"), "what": _s(r.get("what"), 70), "setup": _s(r.get("setup"), 30)}
		for r in shot_rows
	]
	return out, shots


def posts(today: str) -> list[dict[str, Any]]:
	end = (date.fromisoformat(today) + timedelta(days=POST_DAYS + 1)).isoformat()
	rows = frappe.get_all(
		"Social Post",
		filters=[["slot_time", ">=", today], ["slot_time", "<", end], ["status", "!=", "Cancelled"]],
		fields=["name", "title", "post_type", "slot_time", "status"],
		order_by="slot_time asc",
		limit_page_length=MAX_POSTS,
	)
	return [
		{"id": r["name"], "title": _s(r.get("title"), 80), "type": r.get("post_type") or "", "at": _iso(r.get("slot_time")), "status": r.get("status") or ""}
		for r in rows
	]


def open_tasks(me_key: str | None, see_all: bool) -> list[dict[str, Any]]:
	"""Open one-off tasks the caller may tick: their own (and unassigned); a lead or the founder sees everyone's."""
	filters: list[Any] = [["done", "=", 0], ["skipped", "=", 0], ["archived", "=", 0], ["kind", "=", "todo"]]
	rows = frappe.get_all(
		"Studio Task",
		filters=filters,
		fields=["name", "text", "assignee", "due"],
		order_by="due asc",
		limit_page_length=MAX_TASKS * 3,
	)
	if not see_all:
		rows = [r for r in rows if not r.get("assignee") or r.get("assignee") == me_key]
	return [
		{"id": r["name"], "text": _s(r.get("text"), 90), "assignee": r.get("assignee") or "", "due": _iso(r.get("due"))[:10]}
		for r in rows[:MAX_TASKS]
	]


def load(user: str, roles: list[str] | None = None) -> dict[str, Any]:
	"""The whole context of one call: the shared lists plus who is asking. Read-only."""
	today = today_str()
	have = set(roles if roles is not None else actor.user_roles(user))
	people_list = people()
	me = next((p for p in people_list if p.get("user") and p["user"] == user), None)
	shoot_list, shot_list = shoots(today)
	see_all = bool(have.intersection({actor.FOUNDER, actor.LEAD, actor.SYSTEM_MANAGER}))
	return {
		"today": today,
		"weekday": date.fromisoformat(today).strftime("%A"),
		"me": me,
		"people": people_list,
		"flavours": flavours(),
		"pieces": pieces(today),
		"shoots": shoot_list,
		"shots": shot_list,
		"posts": posts(today),
		"tasks": open_tasks(me["key"] if me else None, see_all),
	}


# ---- text ----------------------------------------------------------------------------------


def shared_text(ctx: dict[str, Any]) -> str:
	"""The cached catalog block (the same for everyone on a given day)."""
	lines = ["STUDIO CATALOG (ids are exact; use an id only when it is listed here)"]
	lines.append("People (key | name | role):")
	lines += [f"- {p['key']} | {p['name']} | {p['role']}" for p in ctx["people"]]
	lines.append("Flavours (id | name | keywords):")
	lines += [f"- {f['id']} | {f['name']}" + (f" | {f['keywords']}" if f["keywords"] else "") for f in ctx["flavours"]]
	lines.append("Open pieces of the last 30 days (id | title | stage | assignee | due):")
	lines += [
		f"- {p['id']} | {p['title']}" + (f" / {p['title_ar']}" if p["title_ar"] else "") + f" | {p['stage']} | {p['assignee'] or '-'} | {p['due'] or '-'}"
		for p in ctx["pieces"]
	]
	lines.append("Upcoming shoots (id | title | date | status):")
	lines += [f"- {s['id']} | {s['title']} | {s['date']} | {s['status']}" for s in ctx["shoots"]]
	lines.append("Open shots of those shoots (id | shoot | what):")
	lines += [f"- {s['id']} | {s['shoot']} | {s['what']}" for s in ctx["shots"]]
	lines.append("Posts in the next 7 days (id | title | type | when | status):")
	lines += [f"- {p['id']} | {p['title']} | {p['type']} | {p['at']} | {p['status']}" for p in ctx["posts"]]
	return "\n".join(lines)


def personal_text(ctx: dict[str, Any]) -> str:
	"""Per-call lines about the caller (never in the cached block)."""
	me = ctx.get("me")
	lines = [f"Today is {ctx['weekday']} {ctx['today']}."]
	lines.append(f"The speaker is {me['name']} ({me['key']}, {me['role']})." if me else "The speaker has no Studio person.")
	if ctx.get("tasks"):
		lines.append("Open tasks the speaker may tick (id | text | assignee | due):")
		lines += [f"- {t['id']} | {t['text']} | {t['assignee'] or '-'} | {t['due'] or '-'}" for t in ctx["tasks"]]
	return "\n".join(lines)
