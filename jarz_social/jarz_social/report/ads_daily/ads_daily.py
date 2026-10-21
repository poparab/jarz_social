"""Ads Daily - one row per date: spend, purchases, ROAS, CTR, CPM (read-only)."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import add_days, nowdate

from jarz_social.services.ads_insights import rollup

MESSAGE = (
	"Purchases and ROAS are what Meta attributes (7-day click + 1-day view). "
	"Meta credits almost every web order to ads, so treat them as relative, not as sales."
)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	to_date = filters.to_date or nowdate()
	from_date = filters.from_date or add_days(to_date, -30)

	conditions = [["date", "between", [from_date, to_date]]]
	if filters.ad:
		conditions.append(["ad_id", "=", filters.ad])
	elif filters.campaign:
		ids = frappe.get_all(
			"Social Ad",
			filters={"campaign_name": ["like", f"%{filters.campaign}%"]},
			pluck="name",
			limit_page_length=0,
		)
		if not ids:
			return get_columns(), [], MESSAGE, None
		conditions.append(["ad_id", "in", ids])

	daily = frappe.get_all(
		"Social Ad Daily",
		filters=conditions,
		fields=[
			"ad_id", "date", "spend", "impressions", "reach", "clicks", "link_clicks",
			"video_plays_3s", "thruplays", "purchases", "purchase_value", "messaging_conversations",
		],
		limit_page_length=0,
	)
	by_date: dict[str, list[dict]] = {}
	for row in daily:
		by_date.setdefault(str(row["date"]), []).append(row)

	rows = []
	for d in sorted(by_date):
		t = rollup(by_date[d])
		rows.append(
			{
				"date": d,
				"spend": t["spend"],
				"impressions": t["impressions"],
				"purchases": t["purchases"],
				"purchase_value": t["purchase_value"],
				"roas": t["roas"],
				"ctr": t["ctr"],
				"cpm": t["cpm"],
			}
		)

	chart = None
	if rows:
		chart = {
			"data": {
				"labels": [r["date"] for r in rows],
				"datasets": [
					{"name": _("Spend"), "values": [round(r["spend"], 2) for r in rows]},
					{"name": _("Purchase value (Meta-reported)"), "values": [round(r["purchase_value"], 2) for r in rows]},
				],
			},
			"type": "line",
		}
	return get_columns(), rows, MESSAGE, chart


def get_columns():
	return [
		{"label": _("Date"), "fieldname": "date", "fieldtype": "Date", "width": 100},
		{"label": _("Spend"), "fieldname": "spend", "fieldtype": "Currency", "width": 110},
		{"label": _("Impressions"), "fieldname": "impressions", "fieldtype": "Int", "width": 100},
		{"label": _("Purchases (Meta-reported)"), "fieldname": "purchases", "fieldtype": "Int", "width": 130},
		{"label": _("Purchase Value (Meta-reported)"), "fieldname": "purchase_value", "fieldtype": "Currency", "width": 140},
		{"label": _("ROAS (Meta-reported)"), "fieldname": "roas", "fieldtype": "Float", "width": 120},
		{"label": _("CTR %"), "fieldname": "ctr", "fieldtype": "Percent", "width": 80},
		{"label": _("CPM"), "fieldname": "cpm", "fieldtype": "Currency", "width": 90},
	]
