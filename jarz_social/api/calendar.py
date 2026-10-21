"""Week calendar API for Social Post (feature 5 of the post scheduler plan).

`build_week` is a plain function (no frappe, no database) so it can be unit tested
without a site. `get_week` and `move_post` are the thin whitelisted wrappers.
"""

import datetime as _dt

import frappe
from frappe import _

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DEFAULT_FIRST_DAY = "Saturday"  # Egypt
LOCKED_STATUSES = ("Publishing", "Published")
APPROVED_STATUSES = ("Scheduled",)

POST_FIELDS = [
	"name",
	"title",
	"post_type",
	"slot_time",
	"status",
	"trial_reel",
	"post_to_facebook",
	"post_to_instagram",
	"graduation_flag",
	"ig_permalink",
	"last_error",
]


# --------------------------------------------------------------------------- pure helpers


def _to_date(value):
	if isinstance(value, _dt.datetime):
		return value.date()
	if isinstance(value, _dt.date):
		return value
	return _dt.date.fromisoformat(str(value)[:10])


def _to_datetime(value):
	if isinstance(value, _dt.datetime):
		return value
	if isinstance(value, _dt.date):
		return _dt.datetime.combine(value, _dt.time())
	text = str(value).strip().replace("T", " ")
	if len(text) == 10:
		text += " 00:00:00"
	return _dt.datetime.fromisoformat(text)


def _hhmm(value):
	"""Normalise a Frappe Time (timedelta / time / 'H:MM:SS' string) to 'HH:MM'."""
	if value in (None, ""):
		return ""
	if isinstance(value, _dt.timedelta):
		total = int(value.total_seconds())
		return f"{total // 3600 % 24:02d}:{total % 3600 // 60:02d}"
	if isinstance(value, _dt.time | _dt.datetime):
		return f"{value.hour:02d}:{value.minute:02d}"
	parts = str(value).strip().split(":")
	return f"{int(parts[0]) % 24:02d}:{int(parts[1]) if len(parts) > 1 else 0:02d}"


def week_start_for(any_date, first_day=DEFAULT_FIRST_DAY):
	"""First day of the week containing `any_date`, given the first weekday name."""
	first_idx = WEEKDAYS.index(first_day) if first_day in WEEKDAYS else WEEKDAYS.index(DEFAULT_FIRST_DAY)
	d = _to_date(any_date)
	return d - _dt.timedelta(days=(d.weekday() - first_idx) % 7)


def build_week(slots, posts, start_date):
	"""Lay posts out on the fixed slots of the 7 days starting at `start_date`.

	slots: iterable of dicts {weekday, slot_time, slot_kind, label}.
	posts: iterable of dicts with at least name and slot_time (datetime or string).
	Returns:
	  days   - 7 {date, weekday}
	  times  - sorted unique 'HH:MM' across all slots
	  slots  - concrete {key, date, time, weekday, kind, label} for every day that has the slot
	  cells  - {key: [post, ...]} posts that sit exactly on a slot (key = 'YYYY-MM-DD HH:MM')
	  other  - {date: [post, ...]} posts outside any slot, sorted by time
	Each returned post gets `date`, `time` (HH:MM) and `in_slot`.
	"""
	start = _to_date(start_date)
	days = []
	for i in range(7):
		d = start + _dt.timedelta(days=i)
		days.append({"date": d.isoformat(), "weekday": WEEKDAYS[d.weekday()]})
	day_dates = {d["date"] for d in days}

	by_weekday = {}
	for s in slots or []:
		t = _hhmm(s.get("slot_time"))
		wd = s.get("weekday")
		if not t or wd not in WEEKDAYS:
			continue
		by_weekday.setdefault(wd, {})[t] = s

	concrete, times = [], set()
	for d in days:
		for t, s in by_weekday.get(d["weekday"], {}).items():
			times.add(t)
			concrete.append(
				{
					"key": f"{d['date']} {t}",
					"date": d["date"],
					"time": t,
					"weekday": d["weekday"],
					"kind": s.get("slot_kind") or "",
					"label": s.get("label") or s.get("slot_kind") or "",
				}
			)
	concrete.sort(key=lambda x: (x["time"], x["date"]))
	slot_keys = {s["key"] for s in concrete}

	cells, other = {}, {}
	ordered = sorted(
		(p for p in posts or [] if p.get("slot_time")),
		key=lambda p: (_to_datetime(p["slot_time"]), str(p.get("name"))),
	)
	for p in ordered:
		dt = _to_datetime(p["slot_time"])
		date_s = dt.date().isoformat()
		if date_s not in day_dates:
			continue
		time_s = f"{dt.hour:02d}:{dt.minute:02d}"
		key = f"{date_s} {time_s}"
		post = dict(p)
		post["slot_time"] = dt.strftime("%Y-%m-%d %H:%M:%S")
		post["date"], post["time"] = date_s, time_s
		post["in_slot"] = key in slot_keys
		if post["in_slot"]:
			cells.setdefault(key, []).append(post)
		else:
			other.setdefault(date_s, []).append(post)

	return {
		"start": days[0]["date"],
		"end": days[-1]["date"],
		"days": days,
		"times": sorted(times),
		"slots": concrete,
		"cells": cells,
		"other": other,
	}


def is_sent_back(old_status, new_status):
	return old_status in APPROVED_STATUSES and new_status == "Draft"


# --------------------------------------------------------------------------- whitelisted API


def _first_day_of_week():
	try:
		value = frappe.db.get_single_value("System Settings", "first_day_of_the_week")
	except Exception:
		value = None
	return value if value in WEEKDAYS else DEFAULT_FIRST_DAY


@frappe.whitelist()
def get_week(start_date=None):
	"""Slots from Social Account Settings plus the posts of the week containing start_date."""
	if not frappe.has_permission("Social Post", "read"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	first_day = _first_day_of_week()
	start = week_start_for(start_date or frappe.utils.nowdate(), first_day)
	end = start + _dt.timedelta(days=7)

	settings = frappe.get_cached_doc("Social Account Settings")
	slots = [
		{
			"weekday": r.weekday,
			"slot_time": r.slot_time,
			"slot_kind": r.slot_kind,
			"label": r.label,
		}
		for r in (settings.get("slots") or [])
	]

	posts = frappe.get_list(
		"Social Post",
		filters=[
			["slot_time", ">=", f"{start.isoformat()} 00:00:00"],
			["slot_time", "<", f"{end.isoformat()} 00:00:00"],
			["status", "!=", "Cancelled"],
		],
		fields=POST_FIELDS,
		order_by="slot_time asc",
		limit_page_length=500,
	)

	week = build_week(slots, posts, start)
	week["first_day"] = first_day
	week["can_write"] = bool(frappe.has_permission("Social Post", "write"))
	week["can_create"] = bool(frappe.has_permission("Social Post", "create"))
	return week


@frappe.whitelist()
def move_post(name, new_slot_time):
	"""Move a post to another slot via doc.save() so the approval gate runs.

	Returns {name, status, old_status, sent_back, slot_time}. `sent_back` is True when an
	approved/scheduled post went back to Draft because its content hash changed.
	"""
	doc = frappe.get_doc("Social Post", name)
	if not doc.has_permission("write"):
		frappe.throw(_("Not permitted to move this post"), frappe.PermissionError)
	if doc.status in LOCKED_STATUSES:
		frappe.throw(_("A post that is publishing or published cannot be moved"))
	if doc.status == "Cancelled":
		frappe.throw(_("A cancelled post cannot be moved"))

	try:
		target = _to_datetime(frappe.utils.get_datetime(new_slot_time))
	except Exception:
		frappe.throw(_("Invalid slot time"))

	old_status = doc.status
	doc.slot_time = target.strftime("%Y-%m-%d %H:%M:%S")
	doc.save()
	doc.reload()

	return {
		"name": doc.name,
		"status": doc.status,
		"old_status": old_status,
		"sent_back": is_sent_back(old_status, doc.status),
		"slot_time": str(doc.slot_time),
	}
