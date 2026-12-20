"""Quiet hours and the daily digest (SYSTEM_DESIGN 7, DATA_MODEL 3.1 and 9.4, API_CONTRACT 1.10).

``notify.notify`` writes the in-app Notification Log row at once. This job decides, per row, whether the PUSH goes
out now, is held until the person's quiet hours end, or is folded into the person's one daily digest. The row
always stays in the in-app list.

``plan_delivery(pending, prefs, now)`` is pure. It returns:

* ``push``: rows to push now.
* ``hold``: rows inside the person's quiet hours, with ``release_at`` (naive Cairo time).
* ``digest``: one entry per person whose digest is due: the rows folded into it and a summary grouped by kind
  (``lines``: event, label, count, route). The runner writes it as a ``digest`` notification; that row then
  goes through the same quiet-hours rule.
* ``skip``: rows that get no push and are done: the person switched the event off, it is in-app only
  (``post_published``), it was already read, or it is older than ``STALE_HOURS``.

Quiet hours may cross midnight (22:00 to 07:00) and are read in Cairo wall time whatever zone ``now`` is in.
Pushes go through ``transport.push``; nothing here contacts a network. It notifies people, so it does NOT run
in Shadow.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import notify, words
from jarz_social.services.studio.jobs import base, transport
from jarz_social.services.studio.timefmt import hhmm

STALE_HOURS = 30
DEFAULT_DIGEST_TIME = time(8, 0)
IN_APP_ONLY = ("post_published",)  # API_CONTRACT 1.10: in the list, never pushed
DIGEST = "digest"
# The list screen a group of one kind opens (API_CONTRACT 1.9).
KIND_ROUTES = {
	"version_waiting": "/inbox/approve",
	"decision_waiting": "/inbox",
	"sent_back": "/pieces",
	"rated": "/pieces",
	"commented": "/pieces",
	"assigned": "/today",
	"shoot_tomorrow": "/shoots",
	"ready_to_post": "/calendar",
	"post_published": "/calendar",
	"post_failed": "/calendar",
	"post_blocked": "/calendar",
	"job_failed": "/today",
	"paid_due": "/paid",
	"read_due": "/today",
	"waited_too_long": "/today",
}
DIGEST_ROUTE = "/today"
LEDGER_PREFIX = "studio_delivery:"
LEDGER_TTL_S = 3 * 24 * 3600


# ------------------------------------------------------------------ pure planner


def parse_clock(value) -> time | None:
	"""``time`` from a time, a Frappe timedelta, ``HH:MM[:SS]`` text or None."""
	text = hhmm(value)
	if not text:
		return None
	h, m = text.split(":")[:2]
	return time(int(h), int(m))


def in_quiet(t: time, quiet_from: time | None, quiet_to: time | None) -> bool:
	"""Is the clock time inside the window? ``from`` is inclusive, ``to`` exclusive; the window may cross midnight;
	no window (either end missing, or both equal) is never quiet."""
	if quiet_from is None or quiet_to is None or quiet_from == quiet_to:
		return False
	if quiet_from < quiet_to:
		return quiet_from <= t < quiet_to
	return t >= quiet_from or t < quiet_to


def quiet_end(now: datetime, quiet_from: time, quiet_to: time) -> datetime:
	"""The next moment at or after ``now`` when the window closes."""
	end = datetime.combine(now.date(), quiet_to)
	if quiet_from < quiet_to:
		return end
	return end + timedelta(days=1) if now.time() >= quiet_from else end


def event_code(event: str) -> str:
	return notify.wire_event(event)[len(notify.WIRE_PREFIX) :]


def _toggle_on(toggles: Mapping[str, Any] | None, code: str) -> bool:
	return bool((toggles or {}).get(code, True))  # a missing code means on


def _label(code: str) -> str:
	return notify.CONTRACT_EVENTS[code][0]


def plan_delivery(pending: Iterable[Mapping[str, Any]], prefs: Mapping[str, Mapping[str, Any]], now) -> dict:
	"""Decide every pending notification. ``pending`` rows: ``name, user, event, created, read, title, route``.
	``prefs[user]``: ``quiet_from, quiet_to, digest_enabled, digest_time, toggles, digest_sent_on``."""
	now = base.wall(now)
	out: dict = {"push": [], "hold": [], "digest": [], "skip": []}
	foldable: dict[str, list] = {}

	for row in pending:
		p = prefs.get(row["user"], {})
		code = event_code(row["event"])
		created = base.wall(row.get("created"))
		if row.get("read") or (created and now - created > timedelta(hours=STALE_HOURS)):
			out["skip"].append({"name": row["name"], "why": "read" if row.get("read") else "stale"})
			continue
		if not _toggle_on(p.get("toggles"), code):
			out["skip"].append({"name": row["name"], "why": "switched off"})
			continue
		if code in IN_APP_ONLY:
			out["skip"].append({"name": row["name"], "why": "in-app only"})
			continue
		if p.get("digest_enabled") and code != DIGEST:
			foldable.setdefault(row["user"], []).append(row)
			continue
		qf, qt = parse_clock(p.get("quiet_from")), parse_clock(p.get("quiet_to"))
		if in_quiet(now.time(), qf, qt):
			out["hold"].append({**row, "release_at": quiet_end(now, qf, qt)})
		else:
			out["push"].append(dict(row))

	for user, rows in foldable.items():
		p = prefs.get(user, {})
		at = parse_clock(p.get("digest_time")) or DEFAULT_DIGEST_TIME
		sent_on = p.get("digest_sent_on")
		if now.time() < at or (sent_on and base.wall(sent_on).date() >= now.date()):
			continue  # not time yet, or today's digest is already out: these wait for the next one
		if not _toggle_on(p.get("toggles"), DIGEST):
			out["skip"] += [{"name": r["name"], "why": "digest switched off"} for r in rows]
			continue
		counts: dict[str, int] = {}
		for r in rows:
			code = event_code(r["event"])
			counts[code] = counts.get(code, 0) + 1
		lines = [
			{"event": c, "label": _label(c), "count": n, "route": KIND_ROUTES.get(c, DIGEST_ROUTE)}
			for c, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
		]
		out["digest"].append({"user": user, "names": [r["name"] for r in rows], "lines": lines, "route": DIGEST_ROUTE})
	return out


def digest_text(lines: list[dict]) -> tuple[str, str]:
	"""The title and body of a digest notification from its ``lines``."""
	total = sum(x["count"] for x in lines)
	title = words.line("note.digest", n=total)
	body = words.joined(
		[words.line("note.digest_line", count=x["count"], label=x["label"], route=x["route"]) for x in lines], sep="\n"
	)
	return title, body


# ------------------------------------------------------------------ facts and runner


def _ledger_key(name: str) -> str:
	return LEDGER_PREFIX + name


def _handled(name: str) -> bool:
	return bool(frappe.cache().get_value(_ledger_key(name)))


def _mark(name: str, state: str) -> None:
	"""Record that this notification was dealt with (pushed, digested, skipped). The durable record is the
	``studio_delivered_at`` Custom Field on the Notification Log row; the cache is only a speed-up."""
	frappe.db.set_value("Notification Log", name, "studio_delivered_at", frappe.utils.now_datetime(), update_modified=False)
	frappe.cache().set_value(_ledger_key(name), state, expires_in_sec=LEDGER_TTL_S)


def load_prefs(users: Iterable[str]) -> dict:
	users = [u for u in set(users) if u]
	if not users:
		return {}
	import json

	prefs: dict = {}
	for r in frappe.get_all(
		"Studio Person",
		filters={"user": ["in", users], "enabled": 1},
		fields=["user", "quiet_from", "quiet_to", "digest_enabled", "digest_time", "event_toggles_json"],
		limit_page_length=0,
	):
		try:
			toggles = json.loads(r.get("event_toggles_json") or "{}")
		except ValueError:
			toggles = {}
		prefs[r["user"]] = {
			"quiet_from": r.get("quiet_from"),
			"quiet_to": r.get("quiet_to"),
			"digest_enabled": bool(r.get("digest_enabled")),
			"digest_time": r.get("digest_time"),
			"toggles": toggles if isinstance(toggles, dict) else {},
		}
	for u in users:
		last = frappe.get_all(
			"Notification Log",
			filters={"for_user": u, "studio_event": notify.WIRE_PREFIX + DIGEST},
			fields=["creation"],
			order_by="creation desc",
			limit_page_length=1,
		)
		if u in prefs and last:
			prefs[u]["digest_sent_on"] = last[0]["creation"]
	return prefs


def load_pending(now: datetime) -> list[dict]:
	since = now - timedelta(hours=STALE_HOURS + 6)
	rows = frappe.get_all(
		"Notification Log",
		filters={"studio_event": ["is", "set"], "studio_delivered_at": ["is", "not set"], "creation": [">=", since]},
		fields=["name", "for_user", "studio_event", "creation", "read", "subject", "email_content", "link", "document_type", "document_name"],
		order_by="creation asc",
		limit_page_length=0,
	)
	return [
		{
			"name": r["name"],
			"user": r["for_user"],
			"event": r["studio_event"],
			"created": r["creation"],
			"read": r.get("read"),
			"title": r.get("subject") or "",
			"body": r.get("email_content") or "",
			"route": r.get("link") or DIGEST_ROUTE,
			"doctype": r.get("document_type") or "",
			"docname": r.get("document_name") or "",
		}
		for r in rows
		if not _handled(r["name"])
	]


def _push(row: Mapping[str, Any]) -> str:
	sent = transport.push(row["user"], transport.payload(row))
	_mark(row["name"], "pushed" if sent else "in-app only")
	return "pushed" if sent else "no transport"


def _write_digest(entry: Mapping[str, Any]) -> int:
	title, body = digest_text(entry["lines"])
	written = notify.notify(DIGEST, [entry["user"]], title, body, None, entry["route"])
	for name in entry["names"]:
		_mark(name, "digested")
	return len(written)


def _run(ctx: base.Ctx) -> None:
	pending = load_pending(ctx.now)
	plan = plan_delivery(pending, load_prefs(r["user"] for r in pending), ctx.now)
	for s in plan["skip"]:
		_mark(s["name"], s["why"])
	ctx.count("skipped", len(plan["skip"]))
	ctx.count("held", len(plan["hold"]))
	for row in plan["push"]:
		state = ctx.item(f"push {row['name']}", _push, row)
		if state == "pushed":
			ctx.count("pushed")
		elif state:
			ctx.count("in_app_only")
	for entry in plan["digest"]:
		ctx.count("digests", ctx.item(f"digest {entry['user']}", _write_digest, entry) or 0)


SPEC = base.JobSpec("delivery", "Quiet hours and digest", 10, False, _run, "*/10 * * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
