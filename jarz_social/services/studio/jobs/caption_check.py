"""The mechanical part of the old ``caption_check`` (banned words, hashtag and emoji limits, blocked names).

For every planned feed, trial, static, carousel and TikTok post in the next ``caption_days`` days (default 7) that
has a version, it checks the caption with the one set of rules the machine gate already uses and writes one warning
per post for Today (src ``jobs-captions``; the day's rows replaced on every run, so the list shrinks as captions are
fixed):

* no caption, not starting in Arabic, no #JarzEgypt, more than 5 hashtags or 2 emoji: ``derived.caption_problems``
* banned words and offer patterns: ``gate.banned_hits`` over the Social Banned Word rows (the one banned list)
* blocked names: the name keywords of a flavour whose status is ``paused`` (for example a paused flavour)

The judgment parts of the old script (Arabic naturalness, voice gates, sell judge) stay with Claude. Only computes and
writes signals, so it runs in Shadow too.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import derived, gate, lifecycle_facts, words
from jarz_social.services.studio.jobs import base

SRC = "jobs-captions"
CHANNELS = ("Feed reel", "Trial reel", "Trial reel → feed", "Feed static", "Feed carousel", "TikTok")
PLANNED = ("Draft", "Checked", "Scheduled")
DEFAULT_DAYS = 7


def keywords_of(flavour: Mapping[str, Any]) -> list[str]:
	"""A flavour's blocked words: its ``name_keywords`` (comma or line separated) and its display name."""
	raw = [flavour.get("flavour_name")] + re.split(r"[,\n;]", flavour.get("name_keywords") or "")
	return base.unique(w.strip() for w in raw if w and w.strip())


def decide(
	posts: Iterable[Mapping[str, Any]],
	banned_rows: Iterable[Mapping[str, Any]],
	blocked: Iterable[Mapping[str, Any]],
	today: date,
	days: int = DEFAULT_DAYS,
) -> list[dict]:
	"""One row per post with problems. ``posts``: ``name, title, status, slot_time, studio_channel, studio_version,
	caption, assignee_name``. ``blocked``: ``{label, keywords}``."""
	banned_rows, blocked = list(banned_rows), list(blocked)
	last = today + timedelta(days=days)
	out = []
	for p in sorted(posts, key=lambda r: (str(r.get("slot_time")), r["name"])):
		slot = base.wall(p.get("slot_time"))
		if (
			p.get("status") not in PLANNED
			or p.get("studio_channel") not in CHANNELS
			or not p.get("studio_version")
			or slot is None
			or not today <= slot.date() <= last
		):
			continue
		caption = p.get("caption") or ""
		problems = [x["message"] for x in derived.caption_problems(caption)]
		hits = base.unique(gate.banned_hits(caption, banned_rows))
		if hits:
			problems.append(words.line("sig.banned", list=", ".join(hits)))
		for b in blocked:
			if gate.kw_hit(caption, b.get("keywords")):
				problems.append(words.line("sig.blocked_name", label=b["label"]))
		if problems:
			out.append(
				{
					"key": f"caption:{p['name']}",
					"level": "warn",
					"text": words.line("sig.caption", title=p.get("title") or p["name"], day=words.dm(slot), problems=words.joined(problems, sep=" ")),
					"owner": p.get("assignee_name") or "Ali",
					"ids": {"post": p["name"]},
				}
			)
	return out


def load(today: date, days: int) -> tuple[list[dict], list[dict], list[dict]]:
	last = (today + timedelta(days=days + 1)).isoformat()
	posts = [
		dict(p)
		for p in frappe.get_all(
			"Social Post",
			filters={"status": ["in", list(PLANNED)], "studio_channel": ["in", list(CHANNELS)], "studio_version": ["is", "set"], "slot_time": ["between", [today.isoformat(), last]]},
			fields=["name", "title", "status", "slot_time", "studio_channel", "studio_version", "caption", "assignee"],
			limit_page_length=0,
		)
	]
	people = {r["name"]: r.get("full_name") for r in frappe.get_all("Studio Person", filters={"name": ["in", [p["assignee"] for p in posts if p.get("assignee")] or ["-"]]}, fields=["name", "full_name"], limit_page_length=0)}
	for p in posts:
		p["assignee_name"] = people.get(p.get("assignee"))
	blocked = [
		{"label": f.get("flavour_name") or f["name"], "keywords": keywords_of(f)}
		for f in frappe.get_all("Studio Flavour", filters={"status": "paused", "archived": 0}, fields=["name", "flavour_name", "name_keywords"], limit_page_length=0)
	]
	return posts, lifecycle_facts._banned_words(), blocked


def _run(ctx: base.Ctx) -> None:
	days = int(base.rule("caption_days"))
	posts, banned, blocked = load(ctx.today, days)
	ctx.count("checked", len(posts))
	rows = decide(posts, banned, blocked, ctx.today, days)
	ctx.count("flagged", len(rows))
	base.write_signals(SRC, rows, ctx.today, ctx)


SPEC = base.JobSpec("caption_check", "Caption check", 1440, True, _run, "45 7 * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
