"""``calendar.changes`` (API_CONTRACT 3.7): what changed on the calendar in the last days.

The old Calendar answered ``st/changes`` and ``st/recent`` and listed the moved and skipped items. What the site keeps:
``Social Post`` tracks changes, so every save of a post leaves a core ``Version`` row (``data.changed`` is a list of
``[field, old, new]``). From those rows: a post moved (``slot_time`` from an old slot to a new one), marked won't post
(``status`` became Cancelled; the reason is ``skip_reason`` of the same save, else the post's own), put back (``status``
left Cancelled). A post added is a ``Social Post`` created in the window. Nothing new is written for this.

Rows are newest first, at most ``LIMIT``. Each carries the ``PostSummary`` of the post (so the app opens it) and a short
line worded in the reader's language. Queries: the Version rows, the posts created, the posts shown (and what
``Loader.post_summaries`` reads for them), however many rows.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from jarz_social.services.studio import words
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.timefmt import iso_dt, now_iso, parse_dt
from jarz_social.services.studio.wire import post as post_wire

DEFAULT_DAYS, MAX_DAYS, LIMIT = 7, 30, 200

# A Version row keeps a changed datetime as the site formats it ("29-11-2026 13:00:00" on a dd-mm-yyyy site), not ISO.
_SITE_FORMATS = {
	"dd-mm-yyyy": "%d-%m-%Y",
	"mm-dd-yyyy": "%m-%d-%Y",
	"yyyy-mm-dd": "%Y-%m-%d",
	"dd/mm/yyyy": "%d/%m/%Y",
	"mm/dd/yyyy": "%m/%d/%Y",
	"dd.mm.yyyy": "%d.%m.%Y",
}


def _site_date_format() -> str:
	try:
		import frappe

		return frappe.db.get_single_value("System Settings", "date_format") or "dd-mm-yyyy"
	except Exception:
		return "dd-mm-yyyy"


def version_dt(value, date_format: str | None = None):
	"""A datetime kept in a Version row: ISO, or the site's own date format with a time. ``None`` when it cannot be
	read (one unreadable row never fails the whole list)."""
	if value in (None, ""):
		return None
	try:
		return parse_dt(value)
	except (ValueError, TypeError):
		pass
	text = str(value).strip()
	fmt = _SITE_FORMATS.get(date_format or _site_date_format(), "%d-%m-%Y")
	for tail in (" %H:%M:%S.%f", " %H:%M:%S", " %H:%M", ""):
		try:
			return datetime.strptime(text, fmt + tail)
		except ValueError:
			continue
	return None


def _days(value) -> int:
	if value in (None, ""):
		return DEFAULT_DAYS
	try:
		n = int(value)
	except (TypeError, ValueError):
		raise StudioValidationError("days must be a number from 1 to 30.", field="days") from None
	if not 1 <= n <= MAX_DAYS:
		raise StudioValidationError("days must be a number from 1 to 30.", field="days")
	return n


def _events(version, date_format: str | None = None) -> list[dict]:
	"""What one saved version of a post says happened to it."""
	try:
		changed = {c[0]: (c[1], c[2]) for c in json.loads(version.get("data") or "{}").get("changed") or [] if len(c) >= 3}
	except (ValueError, TypeError, AttributeError):
		return []
	out = []
	if "status" in changed:
		old, new = changed["status"]
		if new == "Cancelled" and old != "Cancelled":
			out.append({"kind": "wont_post", "reason": (changed.get("skip_reason") or (None, None))[1]})
		elif old == "Cancelled" and new != "Cancelled":
			out.append({"kind": "put_back"})
	if "slot_time" in changed:
		old, new = version_dt(changed["slot_time"][0], date_format), version_dt(changed["slot_time"][1], date_format)
		if old and new and old != new:
			out.append({"kind": "moved", "old_slot": old, "new_slot": new})
	return out


def changes(days=None) -> dict:
	n = _days(days)
	loader = Loader(memo=True)
	now = loader.now
	since = now - timedelta(days=n)
	versions = get_all(
		"Version",
		filters={"ref_doctype": "Social Post", "creation": [">=", since]},
		fields=["docname", "creation", "owner", "data"],
		order_by="creation desc",
	)
	date_format = _site_date_format() if versions else None
	events = [(v, e) for v in versions for e in _events(v, date_format)]
	created = get_all(
		"Social Post",
		# a post the import brought from the old Studio is not "added" by anyone; it would fill the list
		filters=[["studio_channel", "is", "set"], ["creation", ">=", since], ["legacy_id", "is", "not set"]],
		fields=[*post_wire.POST_FIELDS, "creation", "owner", "skip_reason"],
	)
	names = sorted({v["docname"] for v, _ in events} | {p["name"] for p in created})
	rows = {
		r["name"]: r
		for r in (
			get_all("Social Post", filters={"name": ["in", names]}, fields=[*post_wire.POST_FIELDS, "skip_reason"])
			if names
			else []
		)
		if r.get("studio_channel")
	}
	items = []
	for v, e in events:
		if v["docname"] in rows:
			items.append((v.get("creation"), v["docname"], v.get("owner"), e))
	for p in created:
		items.append((p.get("creation"), p["name"], p.get("owner"), {"kind": "added", "new_slot": parse_dt(p.get("slot_time"))}))
	items.sort(key=lambda i: (str(i[0]), i[1]), reverse=True)
	items = items[:LIMIT]
	shown = sorted({i[1] for i in items})
	summaries = {r["name"]: s for r, s in zip((rows[k] for k in shown), loader.post_summaries([rows[k] for k in shown]), strict=True)}
	out = []
	for at, name, owner, e in items:
		reason = e.get("reason") or rows[name].get("skip_reason") if e["kind"] == "wont_post" else None
		out.append(
			{
				"id": f"{name}:{e['kind']}:{str(at)}",
				"kind": e["kind"],
				"post": summaries[name],
				"old_slot": iso_dt(e.get("old_slot")),
				"new_slot": iso_dt(e.get("new_slot")),
				"reason": reason or None,
				"by": loader.people.user(owner),
				"at": iso_dt(at),
				"text": _text(e, reason, now),
			}
		)
	return {"since": iso_dt(since), "items": out, "server_time": now_iso()}


def _text(e, reason, now):
	kind = e["kind"]
	if kind == "moved":
		return words.line("cal.moved", old=words.when(e["old_slot"], now), new=words.when(e["new_slot"], now))
	if kind == "wont_post":
		return words.line("cal.wont_post", reason=reason) if reason else words.line("cal.wont_post_plain")
	if kind == "put_back":
		return words.line("cal.put_back")
	return words.line("cal.added", when=words.when(e["new_slot"], now) if e.get("new_slot") else "")
