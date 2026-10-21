"""Best Time to Post: weekday x hour of slot_time against the median 7d reach and shares/reach."""

from __future__ import annotations

from statistics import median

import frappe
from frappe.utils import get_datetime

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def get_columns() -> list[dict]:
	return [
		{"label": "Weekday", "fieldname": "weekday", "fieldtype": "Data", "width": 110},
		{"label": "Hour", "fieldname": "hour", "fieldtype": "Data", "width": 70},
		{"label": "Posts", "fieldname": "posts", "fieldtype": "Int", "width": 70},
		{"label": "Median reach (7d)", "fieldname": "median_reach", "fieldtype": "Float", "precision": 0, "width": 130},
		{"label": "Median shares / reach % (7d)", "fieldname": "median_spr", "fieldtype": "Float", "precision": 2, "width": 170},
	]


def aggregate(rows: list[dict], min_posts: int = 1) -> list[dict]:
	"""rows: ``{slot_time, reach, shares_per_reach}`` (one per post, 7d result). Heat table rows."""
	cells: dict[tuple[int, int], list[dict]] = {}
	for r in rows:
		dt = get_datetime(r["slot_time"])
		cells.setdefault((dt.weekday(), dt.hour), []).append(r)
	out = []
	for (wd, hr), items in sorted(cells.items()):
		if len(items) < min_posts:
			continue
		out.append(
			{
				"weekday": WEEKDAYS[wd],
				"hour": f"{hr:02d}:00",
				"posts": len(items),
				"median_reach": median([float(i.get("reach") or 0) for i in items]),
				"median_spr": round(median([float(i.get("shares_per_reach") or 0) for i in items]), 4),
			}
		)
	return out


def execute(filters=None):
	filters = frappe._dict(filters or {})
	conditions = {"status": "Published"}
	if filters.get("post_type"):
		conditions["post_type"] = filters.post_type
	if filters.get("from_date") and filters.get("to_date"):
		conditions["slot_time"] = ["between", [filters.from_date, filters.to_date + " 23:59:59"]]
	elif filters.get("from_date"):
		conditions["slot_time"] = [">=", filters.from_date]
	elif filters.get("to_date"):
		conditions["slot_time"] = ["<=", filters.to_date + " 23:59:59"]
	posts = frappe.get_all(
		"Social Post", filters=conditions, fields=["name", "slot_time"], limit_page_length=0
	)
	slot_by_post = {p["name"]: p["slot_time"] for p in posts}
	results = (
		frappe.get_all(
			"Post Results",
			filters={"social_post": ["in", list(slot_by_post)], "age_bucket": "7d"},
			fields=["social_post", "reach", "shares_per_reach"],
			limit_page_length=0,
		)
		if slot_by_post
		else []
	)
	rows = [{**r, "slot_time": slot_by_post[r["social_post"]]} for r in results]
	data = aggregate(rows, int(filters.get("min_posts") or 1))
	metric, label = ("median_spr", "Median shares / reach %") if filters.get("metric") == "Shares / reach" else (
		"median_reach",
		"Median reach",
	)
	top = sorted(data, key=lambda r: r[metric], reverse=True)[:12]
	chart = {
		"data": {
			"labels": [f"{r['weekday'][:3]} {r['hour']}" for r in top],
			"datasets": [{"name": label, "values": [r[metric] for r in top]}],
		},
		"type": "bar",
	}
	return get_columns(), data, None, chart
