"""Planned versus actually posted (port of the old ``scripts/today/reconcile.py``; DATA_MODEL 10 "Drift").

The old script pulled Instagram, Facebook and Meta ads from the Graph API and matched pictures by perceptual hash.
That part is gone: the publisher records what it posted on the Social Post, and Studio Actual rows (written by the
calendar match flow) say what is out there. This job only reads those rows and writes warnings for Today
(src ``jobs-reconcile``; the day's rows are replaced on every run):

* ``missing``   a planned post (Draft, Checked, Scheduled, Failed) whose slot passed more than ``missing_after_min``
                minutes ago (default 180): it did not go out
* ``late``      a matched actual posted more than ``late_after_min`` minutes (default 120) from the slot
* ``unplanned`` an actual with no post that nobody ignored, within the last ``drift_days`` days (default 7)

Only computes and writes signals, so it runs in Shadow too. It never posts or changes a post.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import post_rules, words
from jarz_social.services.studio import calendar_drift
from jarz_social.services.studio.jobs import base

SRC = "jobs-reconcile"
PLANNED = post_rules.PLANNED_STATES  # Draft, Checked, Scheduled, Failed


def thresholds() -> dict:
	"""The same rules the calendar drift and Today read (one key per meaning)."""
	return {
		"missing_after_min": int(base.rule("drift_missing_min")),
		"late_after_min": int(base.rule("drift_late_min")),
		"drift_days": int(base.rule("drift_days")),
	}


def decide(posts: Iterable[Mapping[str, Any]], actuals: Iterable[Mapping[str, Any]], now: datetime, th: Mapping[str, int], moments: Mapping[str, Any] | None = None) -> list[dict]:
	"""Warning rows from THE drift rule (``calendar_drift.classify``; this job only schedules it and words the signals).
	``posts``: ``name, title, status, slot_time, studio_channel, assignee_name`` (open posts, and the posts the actuals
	are linked to); ``actuals``: ``name, platform, kind, posted_at, post, match, caption``."""
	posts = [dict(p) for p in posts]
	by_post = {p["name"]: p for p in posts}
	open_posts = [p for p in posts if p.get("status") in PLANNED and p.get("studio_channel")]
	found = calendar_drift.classify(
		open_posts, list(actuals), by_post, dict(moments or {}), base.wall(now), int(th["drift_days"]),
		int(th["missing_after_min"]), int(th["late_after_min"]),
	)
	rows: list[dict] = []
	for _day, slot, p in found["missing"]:
		hours = int((now - slot).total_seconds() // 3600)
		rows.append(
			{
				"key": f"missing:{p['name']}",
				"level": "stop",
				"text": words.line(
					"sig.missing", title=p.get("title") or p["name"], channel=p.get("studio_channel") or words.line("sig.post"),
					when=words.dm_at(slot), hours=words.count_hours(hours),
				),
				"owner": p.get("assignee_name") or "Ali",
				"ids": {"post": p["name"]},
			}
		)
	for a in found["unplanned"]:
		at = base.wall(a.get("posted_at"))
		rows.append(
			{
				"key": f"unplanned:{a['name']}",
				"level": "warn",
				"text": words.line("sig.unplanned", platform=a.get("platform"), kind=a.get("kind"), when=words.dm_at(at)),
				"owner": "Ali",
				"ids": {"actual": a["name"]},
			}
		)
	for a, p, off in found["late"]:
		at = base.wall(a.get("posted_at"))
		slot = calendar_drift._plan_dt(facts_loader_day(p, moments), p["slot_time"])
		mins = int((at - slot).total_seconds() // 60)
		rows.append(
			{
				"key": f"late:{a['post']}",
				"level": "warn",
				"text": words.line(
					"sig.late" if mins > 0 else "sig.early", title=p.get("title") or a["post"], mins=words.count_minutes(abs(mins))
				),
				"owner": p.get("assignee_name") or "Ali",
				"ids": {"post": a["post"], "actual": a["name"]},
			}
		)
	return rows


def facts_loader_day(post, moments):
	from jarz_social.services.studio import calendar_facts

	return calendar_facts.post_day(post, dict(moments or {}))


def load(now: datetime, th: Mapping[str, int]) -> tuple[list[dict], list[dict]]:
	since = (now - timedelta(days=th["drift_days"])).isoformat(sep=" ")
	post_fields = ["name", "title", "status", "slot_time", "studio_channel", "assignee", "studio_piece", "moment"]
	posts = [
		dict(p)
		for p in frappe.get_all(
			"Social Post",
			filters={"status": ["in", list(PLANNED)], "studio_channel": ["is", "set"], "slot_time": [">=", (now - timedelta(days=th["drift_days"] + 60)).isoformat(sep=" ")]},
			fields=post_fields,
			limit_page_length=0,
		)
	]
	actuals = [
		dict(a)
		for a in frappe.get_all(
			"Studio Actual",
			filters={"posted_at": [">=", since]},
			fields=["name", "platform", "kind", "posted_at", "post", "match"],
			limit_page_length=0,
		)
	]
	linked = {a["post"] for a in actuals if a.get("post")} - {p["name"] for p in posts}
	for p in frappe.get_all("Social Post", filters={"name": ["in", list(linked) or ["-"]]}, fields=post_fields, limit_page_length=0):
		posts.append(dict(p))
	names = {r["name"]: r for r in frappe.get_all("Studio Person", filters={"name": ["in", [p["assignee"] for p in posts if p.get("assignee")] or ["-"]]}, fields=["name", "full_name"], limit_page_length=0)}
	for p in posts:
		p["assignee_name"] = (names.get(p.get("assignee")) or {}).get("full_name")
	return posts, actuals


def _run(ctx: base.Ctx) -> None:
	th = thresholds()
	posts, actuals = load(ctx.now, th)
	moments = {m["name"]: m for m in frappe.get_all("Studio Moment", filters={"name": ["in", [p["moment"] for p in posts if p.get("moment")] or ["-"]]}, fields=["name", "effective_date", "date"], limit_page_length=0)}
	rows = decide(posts, actuals, ctx.now, th, moments)
	ctx.count("found", len(rows))
	base.write_signals(SRC, rows, ctx.today, ctx)


SPEC = base.JobSpec("reconcile", "Planned versus posted", 60, True, _run, "50 * * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
