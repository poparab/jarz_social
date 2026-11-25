"""Used and reused too soon (port of the old ``scripts/today/used_check.py``).

The old job matched pictures by hash against Instagram and ads and wrote a ``used`` mark into the Review Room. In
the Studio the links are rows: a Version Frame posted, a Version that holds the asset's media, a Social Post of that
version. So this job reads those links and writes warnings for Today (src ``jobs-used``; the day's rows replaced
on every run). It marks nothing used by itself:

* ``soon``   an asset used twice less than ``check_repeat_days`` days apart (default 14)
* ``count``  an asset whose stored ``used_count`` differs from the uses found
* ``mark``   an asset still marked New although it has been used
* ``piece``  the same piece posted twice in one channel family (feed, trial, tiktok) less than ``check_repeat_days``
             apart (DATA_MODEL 11, R6)

Only computes and writes signals, so it runs in Shadow too.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import calendar_checks, words
from jarz_social.services.studio.jobs import base

SRC = "jobs-used"
DEFAULT_MIN_DAYS = 14


def _gaps(days: list[date], min_days: int) -> list[tuple[date, date]]:
	days = sorted(days)
	return [(a, b) for a, b in zip(days, days[1:]) if (b - a).days < min_days]


def decide_assets(assets: Iterable[Mapping[str, Any]], min_days: int) -> list[dict]:
	"""``assets``: ``name, title, status, used_count, uses`` (``uses``: the dates the asset was used)."""
	rows = []
	for a in assets:
		uses = [base.wall(u).date() for u in a.get("uses") or () if u]
		title = a.get("title") or a["name"]
		close = _gaps(uses, min_days)
		if close:
			first, second = close[0]
			rows.append({"key": f"soon:{a['name']}", "level": "warn", "owner": "Ali", "ids": {"asset": a["name"]},
				"text": words.line("sig.used_soon", title=title, first=first.isoformat(), second=second.isoformat(), days=words.count_days(min_days))})  # fmt: skip
		if int(a.get("used_count") or 0) != len(uses):
			rows.append({"key": f"count:{a['name']}", "level": "info", "owner": "Claude", "ids": {"asset": a["name"]},
				"text": words.line("sig.used_count", title=title, stored=int(a.get("used_count") or 0), found=len(uses))})  # fmt: skip
		if uses and a.get("status") == "New":
			rows.append({"key": f"mark:{a['name']}", "level": "warn", "owner": "Ali", "ids": {"asset": a["name"]},
				"text": words.line("sig.used_mark", title=title)})  # fmt: skip
	return rows


def decide_pieces(posts: Iterable[Mapping[str, Any]], min_days: int) -> list[dict]:
	"""``posts``: ``name, studio_piece, studio_channel, status, slot_time, piece_title``. The rule itself is
	``calendar_checks.repeat_pairs`` (R6); this only shapes the rows in and the warnings out."""
	items = []
	for p in posts:
		slot = base.wall(p.get("slot_time"))
		if not slot or not p.get("studio_piece") or p.get("status") == "Cancelled":
			continue
		items.append({"piece": p["studio_piece"], "channel": p.get("studio_channel"), "date": slot.date().isoformat(), "title": p.get("piece_title")})
	rows, seen = [], set()
	for family, a, b, _gap in calendar_checks.repeat_pairs(items, min_days):
		if (a["piece"], family) in seen:
			continue
		seen.add((a["piece"], family))
		title = a.get("title") or a["piece"]
		rows.append({"key": f"piece:{a['piece']}:{family}", "level": "warn", "owner": "Ali", "ids": {"piece": a["piece"]},
			"text": words.line("sig.used_piece", title=title, family=family, first=a["date"], second=b["date"], days=words.count_days(min_days))})  # fmt: skip
	return rows


# ------------------------------------------------------------------ facts and runner


def load_assets(today: date) -> list[dict]:
	assets = [
		dict(a)
		for a in frappe.get_all(
			"Studio Asset", filters={"archived": 0, "hidden": 0}, fields=["name", "title", "status", "used_count", "media"], limit_page_length=0
		)
	]
	uses: dict = {a["name"]: [] for a in assets}
	for f in frappe.get_all(
		"Studio Version Frame",
		filters={"parenttype": "Studio Version", "status": "posted", "asset": ["in", list(uses) or ["-"]]},
		fields=["asset", "set_at"],
		parent_doctype="Studio Version",
		limit_page_length=0,
	):
		if f.get("set_at"):
			uses[f["asset"]].append(f["set_at"])
	by_media = {a["media"]: a["name"] for a in assets if a.get("media")}
	vm = frappe.get_all(
		"Studio Version Media",
		filters={"parenttype": "Studio Version", "media": ["in", list(by_media) or ["-"]]},
		fields=["parent", "media"],
		parent_doctype="Studio Version",
		limit_page_length=0,
	)
	versions = [r["parent"] for r in vm]
	slots: dict = {}
	for p in frappe.get_all(
		"Social Post", filters={"studio_version": ["in", versions or ["-"]], "status": ["!=", "Cancelled"]}, fields=["studio_version", "slot_time"], limit_page_length=0
	):
		if p.get("slot_time"):
			slots.setdefault(p["studio_version"], []).append(p["slot_time"])
	created = {v["name"]: v["creation"] for v in frappe.get_all("Studio Version", filters={"name": ["in", versions or ["-"]]}, fields=["name", "creation"], limit_page_length=0)}
	for r in vm:
		when = min(slots[r["parent"]]) if slots.get(r["parent"]) else created.get(r["parent"])
		if when:
			uses[by_media[r["media"]]].append(when)
	return [{**a, "uses": uses[a["name"]]} for a in assets]


def load_posts(today: date) -> list[dict]:
	since = (today - timedelta(days=60)).isoformat()
	posts = [
		dict(p)
		for p in frappe.get_all(
			"Social Post",
			filters={"studio_piece": ["is", "set"], "status": ["!=", "Cancelled"], "slot_time": [">=", since]},
			fields=["name", "studio_piece", "studio_channel", "status", "slot_time"],
			limit_page_length=0,
		)
	]
	titles = {p["name"]: p.get("title") for p in frappe.get_all("Studio Piece", filters={"name": ["in", list({p["studio_piece"] for p in posts}) or ["-"]]}, fields=["name", "title"], limit_page_length=0)}
	for p in posts:
		p["piece_title"] = titles.get(p["studio_piece"])
	return posts


def _run(ctx: base.Ctx) -> None:
	min_days = int(base.rule("check_repeat_days"))
	rows = decide_assets(load_assets(ctx.today), min_days) + decide_pieces(load_posts(ctx.today), min_days)
	ctx.count("found", len(rows))
	base.write_signals(SRC, rows, ctx.today, ctx)


SPEC = base.JobSpec("used_check", "Used and reused too soon", 1440, True, _run, "15 5 * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
