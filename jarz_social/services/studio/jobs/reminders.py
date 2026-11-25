"""Reminders (SYSTEM_DESIGN 7): the nudges the system sends so nothing waits unseen.

Runs hourly. Notifies people, so it does NOT run in Shadow. ``decide`` is pure: it gets the facts already resolved
to logins and returns the notifications to send; ``notify`` dedupes on (user, document, event, day), so a
reminder repeats at most once a day.

* a shoot tomorrow with unfinished prep: the people on the shoot, from 18:00 (``shoot_tomorrow``)
* a version waiting for the founder past ``remind_version_hours``: the founder; past twice that, the lead too
  (``waited_too_long``)
* a decision open past ``remind_decision_hours``: the founder (``decision_waiting``)
* a piece sent back and untouched for ``remind_sent_back_days``: its owner, else the lead (``waited_too_long``)
* a task overdue (due before today): its assignee, else the lead (``waited_too_long``)
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import lifecycle_facts, notify, versions, words
from jarz_social.services.studio.common import to_date
from jarz_social.services.studio.jobs import base

SHOOT_REMINDER_HOUR = 18
ESCALATE_X = 2  # past this many times the threshold the lead is told too
SHOOT_OPEN_STATUSES = ("Idea", "Prep", "Ready")
MAX_PREP_LINES = 5

# (key, default, unit): rules this job reads; they live in the seed (the default here is only what the seed holds).
RULES = (
	("remind_version_hours", 24, "hours"),
	("remind_decision_hours", 24, "hours"),
	("remind_sent_back_days", 2, "days"),
)


def thresholds() -> dict:
	return {
		"version_hours": float(base.rule("remind_version_hours")),
		"decision_hours": float(base.rule("remind_decision_hours")),
		"sent_back_days": float(base.rule("remind_sent_back_days")),
	}


def _hours(since: datetime | None, now: datetime) -> float:
	return (now - since).total_seconds() / 3600.0 if since else 0.0


def decide(facts: Mapping[str, Any], now: datetime, th: Mapping[str, float]) -> list[dict]:
	"""Facts in, notifications out. ``facts`` (every user is a login):

	``founders``, ``leads``: lists of logins.
	``shoots``: ``{name, title, shoot_date, status, crew, prep_open: [text]}``.
	``versions``: ``{name, piece, title, since}`` waiting for the founder.
	``decisions``: ``{name, question, since}`` open.
	``sent_back``: ``{piece, title, owners, since}``.
	``tasks``: ``{name, text, due, assignees}``.
	Returns ``{event, users, title, body, doc, route}`` dicts.
	"""
	out: list[dict] = []
	founders, leads = list(facts.get("founders") or ()), list(facts.get("leads") or ())
	today = now.date()
	tomorrow = today + timedelta(days=1)

	if now.hour >= SHOOT_REMINDER_HOUR:
		for s in facts.get("shoots") or ():
			if to_date(s.get("shoot_date")) != tomorrow or s.get("status") not in SHOOT_OPEN_STATUSES:
				continue
			open_prep = list(s.get("prep_open") or ())
			if not open_prep:
				continue
			more = (
				words.line("note.and_more", n=len(open_prep) - MAX_PREP_LINES) if len(open_prep) > MAX_PREP_LINES else ""
			)
			out.append(
				{
					"event": "shoot_tomorrow",
					"users": base.unique(list(s.get("crew") or ()) + founders),
					"title": words.line("note.shoot_tomorrow", title=s.get("title") or s["name"]),
					"body": words.line("note.prep_open", n=len(open_prep), lines=open_prep[:MAX_PREP_LINES], more=more),
					"doc": ("Studio Shoot", s["name"]),
					"route": f"/shoots/{s['name']}",
				}
			)

	for v in facts.get("versions") or ():
		waited = _hours(base.wall(v.get("since")), now)
		if waited < th["version_hours"]:
			continue
		users = founders + (leads if waited >= th["version_hours"] * ESCALATE_X else [])
		out.append(
			{
				"event": "waited_too_long",
				"users": base.unique(users),
				"title": words.line("note.wait_approval", title=v.get("title") or v["piece"]),
				"body": words.line("note.wait_hours", hours=words.count_hours(int(waited))),
				"doc": ("Studio Version", v["name"]),
				"route": f"/inbox/approve/{v['name']}",
			}
		)

	for d in facts.get("decisions") or ():
		waited = _hours(base.wall(d.get("since")), now)
		if waited < th["decision_hours"]:
			continue
		out.append(
			{
				"event": "decision_waiting",
				"users": founders,
				"title": words.line("event.decision_waiting"),
				"body": str(d.get("question") or "")[:200],
				"doc": ("Studio Decision", d["name"]),
				"route": f"/inbox/decisions/{d['name']}",
			}
		)

	for p in facts.get("sent_back") or ():
		since = base.wall(p.get("since"))
		if since is None or now - since < timedelta(days=th["sent_back_days"]):
			continue
		days = (now - since).days
		out.append(
			{
				"event": "waited_too_long",
				"users": base.unique(list(p.get("owners") or ()) or leads),
				"title": words.line("note.sent_back_wait", title=p.get("title") or p["piece"]),
				"body": words.line("note.sent_back_ago", days=words.count_days(days)),
				"doc": ("Studio Piece", p["piece"]),
				"route": f"/pieces/{p['piece']}",
			}
		)

	for t in facts.get("tasks") or ():
		due = to_date(t.get("due"))
		if due is None or due >= today:
			continue
		out.append(
			{
				"event": "waited_too_long",
				"users": base.unique(list(t.get("assignees") or ()) or leads),
				"title": words.line("note.overdue", text=str(t.get("text") or "")[:80]),
				"body": words.line("note.due_on", date=due.isoformat()),
				"doc": ("Studio Task", t["name"]),
				"route": f"/today?task={t['name']}",
			}
		)
	return [a for a in out if a["users"]]


# ------------------------------------------------------------------ facts


def _person_users(keys: Iterable[str | None]) -> dict:
	keys = [k for k in set(keys) if k]
	if not keys:
		return {}
	rows = frappe.get_all("Studio Person", filters={"name": ["in", keys]}, fields=["name", "user"], limit_page_length=0)
	return {r["name"]: r.get("user") for r in rows if r.get("user")}


def _team_users(team: str | None) -> list[str]:
	return lifecycle_facts.users_with_role("Studio Creator") if team == "creators" else []


def load_facts(now: datetime) -> dict:
	founders = lifecycle_facts.users_with_role(actors.FOUNDER)
	leads = lifecycle_facts.users_with_role(actors.LEAD)
	today = now.date()
	tomorrow = (today + timedelta(days=1)).isoformat()
	facts: dict = {"founders": founders, "leads": leads}

	shoots = frappe.get_all(
		"Studio Shoot",
		filters={"shoot_date": tomorrow, "archived": 0, "status": ["in", list(SHOOT_OPEN_STATUSES)]},
		fields=["name", "title", "shoot_date", "status", "assignee", "assignee_team"],
		limit_page_length=0,
	)
	prep = frappe.get_all(
		"Studio Task",
		filters={"kind": "prep", "shoot": ["in", [s["name"] for s in shoots] or ["-"]], "done": 0, "skipped": 0, "archived": 0},
		fields=["shoot", "text", "sort_order"],
		order_by="sort_order asc",
		limit_page_length=0,
	)
	prep_by: dict = {}
	for t in prep:
		prep_by.setdefault(t["shoot"], []).append(t.get("text") or "")
	users = _person_users(s.get("assignee") for s in shoots)
	facts["shoots"] = [
		{
			**s,
			"crew": [users[s["assignee"]]] if s.get("assignee") in users else _team_users(s.get("assignee_team")),
			"prep_open": prep_by.get(s["name"], []),
		}
		for s in shoots
	]

	waiting = []
	for v in frappe.get_all(
		"Studio Version",
		filters={"is_current": 1, "review_outcome": ["is", "not set"]},
		fields=["name", "piece", "modified"],
		limit_page_length=0,
	):
		stage = frappe.db.get_value("Studio Piece", v["piece"], "stage")
		if versions.awaiting_review(stage, 1, None):
			waiting.append(
				{
					"name": v["name"],
					"piece": v["piece"],
					"title": frappe.db.get_value("Studio Piece", v["piece"], "title"),
					"since": v.get("modified"),
				}
			)
	facts["versions"] = waiting

	facts["decisions"] = [
		{"name": d["name"], "question": d.get("question"), "since": d.get("waiting_since") or d.get("creation")}
		for d in frappe.get_all(
			"Studio Decision", filters={"status": "Open"}, fields=["name", "question", "waiting_since", "creation"], limit_page_length=0
		)
	]

	sent_back = []
	for p in frappe.get_all(
		"Studio Piece",
		filters={"stage": "To edit", "archived": 0, "parked": ["is", "not set"]},
		fields=["name", "title", "assignee", "assignee_team", "modified", "current_version"],
		limit_page_length=0,
	):
		if not p.get("current_version"):
			continue
		ver = frappe.db.get_value("Studio Version", p["current_version"], ["review_outcome", "reviewed_at"], as_dict=True) or {}
		if ver.get("review_outcome") != "Fix":
			continue
		since = max((x for x in (base.wall(ver.get("reviewed_at")), base.wall(p.get("modified"))) if x), default=None)
		sent_back.append({"piece": p["name"], "title": p.get("title"), "owners": lifecycle_facts.owner_users(dict(p)), "since": since})
	facts["sent_back"] = sent_back

	tasks = frappe.get_all(
		"Studio Task",
		filters={"done": 0, "skipped": 0, "archived": 0, "due": ["<", today.isoformat()]},
		fields=["name", "text", "due", "assignee", "assignee_team"],
		limit_page_length=0,
	)
	users = _person_users(t.get("assignee") for t in tasks)
	facts["tasks"] = [
		{**t, "assignees": [users[t["assignee"]]] if t.get("assignee") in users else _team_users(t.get("assignee_team"))}
		for t in tasks
	]
	return facts


# ------------------------------------------------------------------ runner


def apply(action: Mapping[str, Any]) -> int:
	return len(notify.notify(action["event"], action["users"], action["title"], action["body"], action["doc"], action["route"]))


def _run(ctx: base.Ctx) -> None:
	actions = decide(load_facts(ctx.now), ctx.now, thresholds())
	ctx.count("due", len(actions))
	for a in actions:
		ctx.count("sent", ctx.item(f"{a['event']} {a['doc'][1]}", apply, a) or 0)


SPEC = base.JobSpec("reminders", "Reminders", 60, False, _run, "5 * * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
