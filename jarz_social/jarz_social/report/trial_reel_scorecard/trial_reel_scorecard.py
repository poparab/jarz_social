"""Trial Reel Scorecard: one row per trial reel, per week, with ranking, graduation and paid results.

Ad spend and ROAS come from the Social Post paid fields (written by the ads sync). Purchases and
ROAS are Meta-reported (7-day click + 1-day view) and over-credit.
"""

from __future__ import annotations

from datetime import date, timedelta

import frappe
from frappe.utils import get_datetime


def week_start(value) -> date:
	d = get_datetime(value).date()
	return d - timedelta(days=d.weekday())


def get_columns() -> list[dict]:
	return [
		{"label": "Week", "fieldname": "week", "fieldtype": "Data", "width": 90},
		{"label": "Post", "fieldname": "post", "fieldtype": "Link", "options": "Social Post", "width": 130},
		{"label": "Title", "fieldname": "title", "fieldtype": "Data", "width": 180},
		{"label": "Permalink", "fieldname": "permalink", "fieldtype": "Data", "width": 160},
		{"label": "Reach", "fieldname": "reach", "fieldtype": "Int", "width": 80},
		{"label": "Shares", "fieldname": "shares", "fieldtype": "Int", "width": 80},
		{"label": "Saves", "fieldname": "saves", "fieldtype": "Int", "width": 80},
		{"label": "Shares / reach %", "fieldname": "shares_per_reach", "fieldtype": "Float", "precision": 2, "width": 110},
		{"label": "Rank", "fieldname": "graduation_rank", "fieldtype": "Int", "width": 60},
		{"label": "Flag", "fieldname": "graduation_flag", "fieldtype": "Data", "width": 100},
		{"label": "Graduated done", "fieldname": "graduated_done", "fieldtype": "Check", "width": 90},
		{"label": "Sent to paid", "fieldname": "sent_to_paid", "fieldtype": "Check", "width": 90},
		{"label": "Ad spend", "fieldname": "ad_spend", "fieldtype": "Currency", "width": 100},
		{"label": "ROAS (Meta-reported)", "fieldname": "ad_roas", "fieldtype": "Float", "precision": 2, "width": 120},
	]


def build_rows(posts: list[dict]) -> list[dict]:
	rows = []
	for p in posts:
		iso = get_datetime(p["slot_time"]).isocalendar()
		rows.append(
			{
				"week": f"{iso[0]}-W{iso[1]:02d}",
				"post": p["name"],
				"title": p.get("title"),
				"permalink": p.get("ig_permalink"),
				"reach": p.get("reach") or 0,
				"shares": p.get("shares") or 0,
				"saves": p.get("saves") or 0,
				"shares_per_reach": p.get("shares_per_reach") or 0,
				"graduation_rank": p.get("graduation_rank") or 0,
				"graduation_flag": p.get("graduation_flag") or "",
				"graduated_done": p.get("graduated_done") or 0,
				"sent_to_paid": p.get("sent_to_paid") or 0,
				"ad_spend": p.get("ad_spend") or 0,
				"ad_roas": p.get("ad_roas") or 0,
			}
		)
	return rows


def execute(filters=None):
	filters = frappe._dict(filters or {})
	conditions = {"post_type": "Reel", "trial_reel": 1, "status": "Published"}
	start = week_start(filters.from_week) if filters.get("from_week") else None
	end = (week_start(filters.to_week) + timedelta(days=7)) if filters.get("to_week") else None
	if start and end:
		conditions["slot_time"] = ["between", [start, end - timedelta(seconds=1)]]
	elif start:
		conditions["slot_time"] = [">=", start]
	elif end:
		conditions["slot_time"] = ["<", end]
	if filters.get("flag"):
		conditions["graduation_flag"] = "" if filters.flag == "Unflagged" else filters.flag

	posts = frappe.get_all(
		"Social Post",
		filters=conditions,
		fields=[
			"name", "title", "slot_time", "ig_permalink", "reach", "shares", "saves", "shares_per_reach",
			"graduation_rank", "graduation_flag", "graduated_done", "sent_to_paid", "ad_spend", "ad_roas",
		],
		order_by="slot_time desc",
		limit_page_length=0,
	)
	data = build_rows(posts)
	chart = {
		"data": {
			"labels": [r["title"] or r["post"] for r in data[:20]],
			"datasets": [{"name": "Shares / reach %", "values": [r["shares_per_reach"] for r in data[:20]]}],
		},
		"type": "bar",
	}
	return get_columns(), data, None, chart
