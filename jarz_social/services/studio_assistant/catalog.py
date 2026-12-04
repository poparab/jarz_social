"""What the model is told about the Studio (a cached block) and what is read about the caller (per call).

The shared block lists people, flavours, the open pieces of the last 30 days, upcoming shoots with their open shots and the
posts of the next 7 days. The model may answer with an id from it; the server checks every id against the SAME lists
(``draft.py``) and again at confirm, so a made-up id never reaches an endpoint.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import frappe

from jarz_social.services.studio import actor, lookups

MAX_PIECES = 120
MAX_SHOOTS = 15
MAX_SHOTS = 60
MAX_POSTS = 40
MAX_TASKS = 40
PIECE_DAYS = 30
POST_DAYS = 7
MAX_CLAIMS = 60
MAX_WAITING = 15
MAX_DECISIONS = 10
MAX_IDEAS = 15
MAX_ADS = 15
POST_BACK_DAYS = 2  # posts a couple of days back stay listed: "the story is up" is said after the slot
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
		fields=["name", "person_key", "full_name", "studio_role", "user", "studio_lang"],
		order_by="sort_order asc",
	)
	return [
		{
			"key": r.get("person_key") or r.get("name"),
			"name": r.get("full_name") or r.get("name"),
			"role": r.get("studio_role") or "",
			"user": r.get("user") or "",
			"lang": r.get("studio_lang") or "",
		}
		for r in rows
	]


def person_lang(user: str) -> str:
	"""The ``studio_lang`` the person chose ("en" / "ar"), "" when none: the assistant then answers in Arabic."""
	try:
		value = frappe.db.get_value("Studio Person", {"user": user}, "studio_lang")
	except Exception:
		return ""
	return value if value in ("en", "ar") else ""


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


def posts(today: str, piece_titles: dict[str, str] | None = None) -> list[dict[str, Any]]:
	start = (date.fromisoformat(today) - timedelta(days=POST_BACK_DAYS)).isoformat()
	end = (date.fromisoformat(today) + timedelta(days=POST_DAYS + 1)).isoformat()
	rows = frappe.get_all(
		"Social Post",
		filters=[["slot_time", ">=", start], ["slot_time", "<", end], ["status", "!=", "Cancelled"]],
		fields=["name", "title", "post_type", "slot_time", "status", "studio_piece", "studio_version", "studio_channel", "caption", "modified"],
		order_by="slot_time asc",
		limit_page_length=MAX_POSTS,
	)
	titles = piece_titles or {}
	return [
		{
			"id": r["name"],
			"title": _s(r.get("title"), 80),
			"type": r.get("post_type") or "",
			"at": _iso(r.get("slot_time")),
			"status": r.get("status") or "",
			"piece": r.get("studio_piece") or "",
			"piece_title": titles.get(r.get("studio_piece") or "", ""),
			"version": r.get("studio_version") or "",
			"channel": r.get("studio_channel") or "",
			"has_caption": bool(str(r.get("caption") or "").strip()),
			"modified": _iso_full(r.get("modified")),
		}
		for r in rows
	]


def _iso_full(value: Any) -> str:
	"""A full timestamp (to the second) for ``base_modified``: what the card showed is what the endpoint compares."""
	if isinstance(value, datetime):
		return value.replace(microsecond=0).isoformat(sep=" ")
	return str(value or "")[:19]


def claims() -> list[dict[str, Any]]:
	"""The APPROVED Studio Claims, the only claims a caption may make (HOLD and RETIRED are never read)."""
	rows = frappe.get_all(
		"Studio Claim",
		filters={"status": "APPROVED"},
		fields=["name", "claim_id", "text_en", "text_ar"],
		order_by="claim_id asc",
		limit_page_length=MAX_CLAIMS,
	)
	return [
		{"id": r.get("claim_id") or r.get("name"), "en": _s(r.get("text_en"), 200), "ar": _s(r.get("text_ar"), 200)}
		for r in rows
	]


def founder_lists() -> dict[str, list[dict[str, Any]]]:
	"""What waits on the founder: versions to approve, open decisions, new ideas, queued ads. Founder-only context."""
	out: dict[str, list[dict[str, Any]]] = {"waiting": [], "decisions": [], "ideas": [], "ads": []}
	versions = frappe.get_all(
		"Studio Version",
		filters=[["is_current", "=", 1], ["review_outcome", "is", "not set"]],
		fields=["name", "piece", "modified", "kind", "version_no"],
		order_by="modified asc",
		limit_page_length=MAX_WAITING * 3,
	)
	if versions:
		pieces_by = {
			r["name"]: r
			for r in frappe.get_all(
				"Studio Piece",
				filters={"name": ["in", sorted({v["piece"] for v in versions})], "stage": "In review", "archived": 0},
				fields=["name", "title", "title_ar"],
				limit_page_length=0,
			)
		}
		for v in versions:
			piece = pieces_by.get(v["piece"])
			if piece and len(out["waiting"]) < MAX_WAITING:
				out["waiting"].append(
					{"id": v["name"], "piece": v["piece"], "title": _s(piece.get("title"), 90), "title_ar": _s(piece.get("title_ar"), 90), "since": _iso(v.get("modified"))}
				)
	decisions = frappe.get_all(
		"Studio Decision",
		filters={"status": "Open"},
		fields=["name", "question", "answer_kind", "waiting_since"],
		order_by="waiting_since asc",
		limit_page_length=MAX_DECISIONS,
	)
	options = lookups.child_rows("Studio Decision Option", "Studio Decision", [d["name"] for d in decisions], ["label", "recommended"])
	for d in decisions:
		out["decisions"].append(
			{
				"id": d["name"],
				"question": _s(d.get("question"), 160),
				"kind": d.get("answer_kind") or "Option",
				"options": [
					{"index": i, "label": _s(o.get("label"), 90), "recommended": bool(o.get("recommended"))}
					for i, o in enumerate(options.get(d["name"], []), 1)
				],
			}
		)
	for r in frappe.get_all(
		"Studio Idea",
		filters={"status": "Open"},
		fields=["name", "title", "title_ar", "hook"],
		order_by="creation desc",
		limit_page_length=MAX_IDEAS,
	):
		out["ideas"].append({"id": r["name"], "title": _s(r.get("title"), 90), "title_ar": _s(r.get("title_ar"), 90), "hook": _s(r.get("hook"), 90)})
	for r in frappe.get_all(
		"Studio Ad",
		filters={"state": "Queued", "archived": 0},
		fields=["name", "ad_name", "piece", "version", "queue_rank"],
		order_by="queue_rank asc",
		limit_page_length=MAX_ADS,
	):
		out["ads"].append({"id": r["name"], "title": _s(r.get("ad_name"), 90), "piece": r.get("piece") or "", "version": r.get("version") or ""})
	return out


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
	piece_list = pieces(today)
	see_all = bool(have.intersection({actor.FOUNDER, actor.LEAD, actor.SYSTEM_MANAGER}))
	return {
		"today": today,
		"weekday": date.fromisoformat(today).strftime("%A"),
		"me": me,
		"people": people_list,
		"flavours": flavours(),
		"pieces": piece_list,
		"shoots": shoot_list,
		"shots": shot_list,
		"posts": posts(today, {p["id"]: p["title"] for p in piece_list}),
		"tasks": open_tasks(me["key"] if me else None, see_all),
		"founder": founder_lists() if actor.is_founder(have) else None,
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
	lines.append("Posts from 2 days ago to 7 days ahead (id | title | piece | channel | when | status):")
	lines += [
		f"- {p['id']} | {p['title']} | {p['piece'] or '-'} | {p['channel'] or p['type']} | {p['at']} | {p['status']}"
		for p in ctx["posts"]
	]
	return "\n".join(lines)


def calendar_line(today: str) -> str:
	"""The next 7 days with their dates: a weekday name means its NEXT occurrence below, never a past date."""
	base = date.fromisoformat(today)
	days = "; ".join(f"{(base + timedelta(days=n)).strftime('%a')} {(base + timedelta(days=n)).isoformat()}" for n in range(1, 8))
	return f"Calendar (today {base.strftime('%a')} {today}): {days}. A weekday name (Thursday, الخميس, يوم الخميس الجاي) is its NEXT occurrence in this list, never a date before today."


def personal_text(ctx: dict[str, Any]) -> str:
	"""Per-call lines about the caller (never in the cached block)."""
	me = ctx.get("me")
	lines = [f"Today is {ctx['weekday']} {ctx['today']}.", calendar_line(ctx["today"])]
	if ctx.get("lang"):
		lines.append(f"Reply language (say, ask_back, note): {'English' if ctx['lang'] == 'en' else 'Egyptian Arabic'}.")
	lines.append(f"The speaker is {me['name']} ({me['key']}, {me['role']})." if me else "The speaker has no Studio person.")
	if ctx.get("tasks"):
		lines.append("Open tasks the speaker may tick (id | text | assignee | due):")
		lines += [f"- {t['id']} | {t['text']} | {t['assignee'] or '-'} | {t['due'] or '-'}" for t in ctx["tasks"]]
	f = ctx.get("founder")
	if f:
		lines.append("FOUNDER ONLY. Versions waiting for approval (version id | piece id | title | since):")
		lines += [f"- {v['id']} | {v['piece']} | {v['title']}" + (f" / {v['title_ar']}" if v["title_ar"] else "") + f" | {v['since']}" for v in f["waiting"]]
		lines.append("Open decisions (id | question | options: n=label, * = recommended):")
		for d in f["decisions"]:
			opts = "; ".join(f"{o['index']}={o['label']}{'*' if o['recommended'] else ''}" for o in d["options"]) or "(answered in words)"
			lines.append(f"- {d['id']} | {d['question']} | {opts}")
		lines.append("Open ideas (id | title | hook):")
		lines += [f"- {i['id']} | {i['title']}" + (f" / {i['title_ar']}" if i["title_ar"] else "") + f" | {i['hook']}" for i in f["ideas"]]
		lines.append("Paid queue (ad id | name | piece):")
		lines += [f"- {a['id']} | {a['title']} | {a['piece']}" for a in f["ads"]]
	return "\n".join(lines)
