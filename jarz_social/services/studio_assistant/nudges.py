"""Phase 5: nudges. A light job (every 30 minutes, bounded queries, Cairo time) with ONE nudge, the one the Studio's own
reminders job does not send: ``post_due``, a post slotted within the next 60 minutes that is not ready (it has an approved
cut expected and none is approved, or it is not a Story and has no caption). Shoot prep, cuts waiting for the founder and
overdue tasks are already reminded by ``jobs/reminders.py``, so they are not repeated here (one source per event).

It goes through the Studio's EXISTING notifications (``notify.notify``: the in-app row, then ``delivery`` pushes it when
push is configured and holds it through quiet hours). Its route opens the assistant (``/assistant?nudge=post_due&record=<id>``)
and ``pending`` turns the person's unread nudges into ``{nudge, record, title, body, prefill, kind}`` for ``bootstrap``,
with a prefilled message the person can send as it is. One notification per (person, record, event, day) (``notify``
dedupes); a person inside their quiet hours is skipped and reached by the next run after they end. The job does not run in
Shadow (``base.run_job``).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import lifecycle_facts, notify
from jarz_social.services.studio.jobs import base, delivery
from jarz_social.services.studio_assistant import lines
from jarz_social.services.studio_assistant.lines import t as T

ROUTE = "/assistant"
POST_WINDOW_MIN = 60
MAX_POSTS = 30
PENDING_LIMIT = 10
PLANNED = ("Draft", "Checked", "Scheduled")
NO_CAPTION_CHANNELS = ("Story",)  # a Story has no caption by design
#: nudge code -> the Studio event it travels as (an existing wire event: no new event to toggle or translate)
EVENT = {"post_due": "waited_too_long"}
CODES = tuple(EVENT)


def route(code: str, record: str = "") -> str:
	return f"{ROUTE}?nudge={code}" + (f"&record={quote(str(record), safe='')}" if record else "")


# ---- decide (pure) ---------------------------------------------------------------------------


def decide(facts: Mapping[str, Any], now: datetime) -> list[dict[str, Any]]:
	"""Facts in, nudges out: ``{code, event, users, doc, route, key, values}`` (``key``/``values`` word the title and body in
	each recipient's language). ``facts`` is what ``load_facts`` returns (every user is a login)."""
	out: list[dict[str, Any]] = []
	leads = list(facts.get("leads") or ())
	for p in facts.get("posts") or ():
		missing = []
		if not str(p.get("caption") or "").strip() and p.get("studio_channel") not in NO_CAPTION_CHANNELS:
			missing.append("caption")
		if p.get("expects_approval") and not p.get("approved"):
			missing.append("approval")
		if not missing:
			continue
		out.append(
			{
				"code": "post_due",
				"users": base.unique(list(p.get("users") or ()) or leads),
				"doc": ("Social Post", p["name"]),
				"route": route("post_due", p["name"]),
				"key": "n_post_due",
				"values": {"title": str(p.get("title") or p["name"])[:80], "missing": missing},
			}
		)
	return [n for n in out if n["users"]]


# ---- wording ---------------------------------------------------------------------------------


def wording(nudge: Mapping[str, Any], lang: str) -> tuple[str, str]:
	"""``(title, body)`` of one nudge in the recipient's language."""
	v = dict(nudge["values"])
	missing = T("list_sep", lang).join(T(f"n_missing_{m}", lang) for m in v["missing"])
	return T(nudge["key"], lang, title=v["title"]), T("n_post_due_body", lang, missing=missing)


def prefill(code: str, record: str, lang: str) -> dict[str, str]:
	"""The message the assistant opens with for this nudge (the person sends it as it is) and the kind it hints at."""
	title = ""
	try:
		if code == "post_due":
			title = frappe.db.get_value("Social Post", record, "title") or ""
	except Exception:
		title = ""
	return {"text": T(f"n_prefill_{code}", lang, title=str(title)[:80]), "kind": "caption"}


# ---- facts -----------------------------------------------------------------------------------


def _person_users(keys: Any) -> dict[str, str]:
	keys = sorted({k for k in keys if k})
	if not keys:
		return {}
	rows = frappe.get_all("Studio Person", filters={"name": ["in", keys]}, fields=["name", "user"], limit_page_length=0)
	return {r["name"]: r["user"] for r in rows if r.get("user")}


def load_facts(now: datetime) -> dict[str, Any]:
	"""Bounded reads: the posts of the next hour, their pieces' current cuts and which of those are approved."""
	facts: dict[str, Any] = {"leads": lifecycle_facts.users_with_role(actors.LEAD)}
	slot_from = now.strftime("%Y-%m-%d %H:%M:%S")
	slot_to = (now + timedelta(minutes=POST_WINDOW_MIN)).strftime("%Y-%m-%d %H:%M:%S")
	posts = frappe.get_all(
		"Social Post",
		filters=[["slot_time", ">=", slot_from], ["slot_time", "<=", slot_to], ["status", "in", list(PLANNED)], ["studio_channel", "is", "set"]],
		fields=["name", "title", "caption", "studio_channel", "studio_piece", "studio_version", "assignee"],
		order_by="slot_time asc",
		limit_page_length=MAX_POSTS,
	)
	users = _person_users(p.get("assignee") for p in posts)
	piece_current = {
		r["name"]: r.get("current_version")
		for r in frappe.get_all("Studio Piece", filters={"name": ["in", sorted({p["studio_piece"] for p in posts if p.get("studio_piece")}) or ["-"]]}, fields=["name", "current_version"], limit_page_length=0)
	}
	expected = {p["name"]: p.get("studio_version") or piece_current.get(p.get("studio_piece")) for p in posts}
	versions = set(expected.values()) - {None, ""}
	approved = {
		r["name"]
		for r in frappe.get_all("Studio Version", filters={"name": ["in", sorted(versions) or ["-"]], "review_outcome": "Approved"}, fields=["name"], limit_page_length=0)
	}
	facts["posts"] = [
		{
			**p,
			"expects_approval": bool(expected[p["name"]]),  # a post with no cut at all has nothing to wait for
			"approved": expected[p["name"]] in approved,
			"users": [users[p["assignee"]]] if p.get("assignee") in users else [],
		}
		for p in posts
	]
	return facts


def _prefs(users: list[str]) -> dict[str, dict[str, Any]]:
	"""Quiet hours and language of each recipient (``Studio Person``; a login with none has no quiet hours, Arabic)."""
	if not users:
		return {}
	rows = frappe.get_all(
		"Studio Person",
		filters={"user": ["in", sorted(set(users))]},
		fields=["user", "quiet_from", "quiet_to", "studio_lang"],
		limit_page_length=0,
	)
	return {
		r["user"]: {
			"quiet": (delivery.parse_clock(r.get("quiet_from")), delivery.parse_clock(r.get("quiet_to"))),
			"lang": r.get("studio_lang") if r.get("studio_lang") in ("en", "ar") else lines.DEFAULT,
		}
		for r in rows
	}


# ---- the job ---------------------------------------------------------------------------------


def apply(nudge: Mapping[str, Any], now: datetime, prefs: Mapping[str, Mapping[str, Any]]) -> int:
	"""Write the notification for each recipient who is not in quiet hours, in their language. Returns the rows written."""
	written = 0
	for user in nudge["users"]:
		pref = prefs.get(user) or {}
		qf, qt = pref.get("quiet") or (None, None)
		if delivery.in_quiet(now.time(), qf, qt):
			continue  # held: the next run after quiet hours end tells them (the day's de-dup only counts what was written)
		title, body = wording(nudge, pref.get("lang") or lines.DEFAULT)
		written += len(notify.notify(EVENT[nudge["code"]], [user], title, body, nudge["doc"], nudge["route"]))
	return written


def _run(ctx: base.Ctx) -> None:
	nudges = decide(load_facts(ctx.now), ctx.now)
	ctx.count("due", len(nudges))
	prefs = _prefs([u for n in nudges for u in n["users"]])
	for n in nudges:
		label = f"{n['code']} {(n['doc'] or ('', ''))[1] or n['users'][0]}"
		ctx.count("sent", ctx.item(label, apply, n, ctx.now, prefs) or 0)


SPEC = base.JobSpec("assistant_nudges", "Studio assistant nudges", 30, False, _run, "*/30 * * * *")


def run(now=None) -> dict:
	"""The scheduler entry (hooks.py). Skipped in Shadow, locked against a second worker, health recorded."""
	return base.run_job(SPEC, now)


# ---- what the app shows ----------------------------------------------------------------------


def pending(user: str, lang: str) -> list[dict[str, Any]]:
	"""The person's nudges of the last two days (newest first), each with the message the assistant opens with."""
	try:
		since = (frappe.utils.getdate(frappe.utils.nowdate()) - timedelta(days=2)).isoformat()
		rows = frappe.get_all(
			"Notification Log",
			filters=[["for_user", "=", user], ["link", "like", ROUTE + "?nudge=%"], ["creation", ">=", since]],
			fields=["name", "subject", "email_content", "link", "read", "creation"],
			order_by="creation desc",
			limit_page_length=PENDING_LIMIT,
		)
	except Exception:
		return []
	out = []
	for r in rows:
		query = parse_qs(urlparse(str(r.get("link") or "")).query)
		code = (query.get("nudge") or [""])[0]
		record = (query.get("record") or [""])[0]
		if code not in CODES:
			continue
		out.append(
			{
				"id": r["name"],
				"nudge": code,
				"record": record or None,
				"title": r.get("subject"),
				"body": r.get("email_content") or None,
				"read": bool(r.get("read")),
				"at": str(r.get("creation") or "")[:19],
				"route": r.get("link"),
				"prefill": prefill(code, record, lang),
			}
		)
	return out
