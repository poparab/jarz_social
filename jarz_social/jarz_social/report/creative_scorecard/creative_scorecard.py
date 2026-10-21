"""Creative Scorecard: one row per published post with organic, paid (Meta) and ERP results side by side.

Meta purchases / ROAS are Meta-reported (7-day click + 1-day view) and over-credit; ERP orders,
revenue and cost per order come from the attribution fields (filled by the attribution job) and are
the numbers to trust. Columns that do not exist yet (campaign_tag, attribution) are guarded with
``frappe.db.has_column`` so the report works before that migration.

Combined score (0-100), see ``blend``:
- organic part: percentile rank of shares/reach and of saves/reach among the rows in view
- paid part (posts with spend only): percentile rank of cost per order, lower is better; a post
  that spent but got no ERP order scores 0 on it
- weights: no spend 60 % shares + 40 % saves; with spend 35 % shares + 25 % saves + 40 % cost
"""

from __future__ import annotations

import re

import frappe
from frappe.utils import add_days, flt, nowdate

HOOK_MAX = 80
_INVISIBLE = re.compile("[​-‏‪-‮⁦-⁩﻿]")

W_ORGANIC = (0.6, 0.4)  # shares/reach, saves/reach
W_PAID = (0.35, 0.25, 0.40)  # shares/reach, saves/reach, cost per order


# ---------------------------------------------------------------------------
# Pure
# ---------------------------------------------------------------------------


def hook_of(caption: str | None, limit: int = HOOK_MAX) -> str:
	"""First non-empty line of the caption, whitespace collapsed, cut to ``limit`` characters."""
	for line in str(caption or "").splitlines():
		line = " ".join(_INVISIBLE.sub("", line).split())
		if line:
			return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
	return ""


def percentile_rank(value: float, population: list[float]) -> float:
	"""0-100: share of the population below ``value``, ties counting half. One value ranks 50."""
	if not population:
		return 0.0
	below = sum(1 for v in population if v < value)
	equal = sum(1 for v in population if v == value)
	return (below + 0.5 * equal) / len(population) * 100


def blend(spr_pr: float, saves_pr: float, cost_pr: float | None) -> float:
	"""Weighted 0-100 score. ``cost_pr`` is None for a post without ad spend."""
	if cost_pr is None:
		return round(W_ORGANIC[0] * spr_pr + W_ORGANIC[1] * saves_pr, 1)
	return round(W_PAID[0] * spr_pr + W_PAID[1] * saves_pr + W_PAID[2] * cost_pr, 1)


def score_rows(rows: list[dict]) -> list[float]:
	"""Combined score per row (same order). Rows need shares_per_reach, saves_rate, paid_spend, cost_per_order."""
	spr = [flt(r.get("shares_per_reach")) for r in rows]
	saves = [flt(r.get("saves_rate")) for r in rows]
	costs = [flt(r.get("cost_per_order")) for r in rows if flt(r.get("cost_per_order")) > 0]
	out = []
	for r, s, v in zip(rows, spr, saves, strict=True):
		cost_pr = None
		if flt(r.get("paid_spend")) > 0:
			cost = flt(r.get("cost_per_order"))
			cost_pr = 100 - percentile_rank(cost, costs) if cost > 0 else 0.0
		out.append(blend(percentile_rank(s, spr), percentile_rank(v, saves), cost_pr))
	return out


def build_rows(posts: list[dict], ads_by_post: dict[str, dict]) -> list[dict]:
	"""Merge posts with their summed Social Ad totals and add the score; best first."""
	rows = []
	for p in posts:
		ad = ads_by_post.get(p["name"]) or {}
		reach, spend = flt(p.get("reach")), flt(p.get("ad_spend")) or flt(ad.get("spend"))
		orders = flt(p.get("attributed_orders"))
		impressions = flt(ad.get("impressions"))
		rows.append(
			{
				"post": p["name"],
				"title": p.get("title"),
				"published_at": p.get("published_at"),
				"post_type": p.get("post_type"),
				"hook": hook_of(p.get("caption")),
				"trial_reel": 1 if p.get("trial_reel") else 0,
				"reach": int(reach),
				"views": int(flt(p.get("views"))),
				"shares": int(flt(p.get("shares"))),
				"saves": int(flt(p.get("saves"))),
				"shares_per_reach": flt(p.get("shares_per_reach")),
				"saves_rate": round(flt(p.get("saves")) / reach * 100, 3) if reach else 0.0,
				"avg_watch_s": round(flt(p.get("avg_watch_time_ms")) / 1000, 1),
				"skip_rate": flt(p.get("skip_rate")),
				"paid_spend": spend,
				"ad_impressions": int(impressions),
				"ad_ctr": round(flt(ad.get("clicks")) / impressions * 100, 2) if impressions else 0.0,
				"ad_hook_rate": round(flt(ad.get("video_plays")) / impressions * 100, 2)
				if impressions
				else 0.0,
				"meta_purchases": int(flt(p.get("ad_purchases"))),
				"meta_roas": flt(p.get("ad_roas")),
				"erp_orders": int(orders),
				"erp_revenue": flt(p.get("attributed_revenue")),
				"cost_per_order": round(spend / orders, 2) if orders > 0 and spend > 0 else 0.0,
			}
		)
	for r, score in zip(rows, score_rows(rows), strict=True):
		r["score"] = score
	rows.sort(key=lambda r: (-r["score"], str(r["post"])))
	return rows


def total_row(rows: list[dict]) -> dict:
	"""Totals; ratios are recomputed from the sums, never averaged across rows."""
	spend = sum(r["paid_spend"] for r in rows)
	orders = sum(r["erp_orders"] for r in rows)
	impressions = sum(r["ad_impressions"] for r in rows)
	clicks = sum(r["ad_ctr"] / 100 * r["ad_impressions"] for r in rows)
	plays = sum(r["ad_hook_rate"] / 100 * r["ad_impressions"] for r in rows)
	value = sum(r["meta_roas"] * r["paid_spend"] for r in rows)
	return {
		"title": "Total",
		"reach": sum(r["reach"] for r in rows),
		"views": sum(r["views"] for r in rows),
		"shares": sum(r["shares"] for r in rows),
		"saves": sum(r["saves"] for r in rows),
		"paid_spend": spend,
		"ad_impressions": impressions,
		"ad_ctr": round(clicks / impressions * 100, 2) if impressions else 0.0,
		"ad_hook_rate": round(plays / impressions * 100, 2) if impressions else 0.0,
		"meta_purchases": sum(r["meta_purchases"] for r in rows),
		"meta_roas": round(value / spend, 2) if spend else 0.0,
		"erp_orders": orders,
		"erp_revenue": sum(r["erp_revenue"] for r in rows),
		"cost_per_order": round(spend / orders, 2) if orders else 0.0,
	}


def get_columns(currency: str = "EGP") -> list[dict]:
	money = {"fieldtype": "Currency", "options": currency, "width": 100}
	return [
		{"label": "Post", "fieldname": "post", "fieldtype": "Link", "options": "Social Post", "width": 120},
		{"label": "Title", "fieldname": "title", "fieldtype": "Data", "width": 170},
		{"label": "Published", "fieldname": "published_at", "fieldtype": "Datetime", "width": 140},
		{"label": "Type", "fieldname": "post_type", "fieldtype": "Data", "width": 80},
		{"label": "Hook", "fieldname": "hook", "fieldtype": "Data", "width": 220},
		{"label": "Trial reel", "fieldname": "trial_reel", "fieldtype": "Check", "width": 70},
		{"label": "Reach", "fieldname": "reach", "fieldtype": "Int", "width": 80},
		{"label": "Views", "fieldname": "views", "fieldtype": "Int", "width": 80},
		{"label": "Shares", "fieldname": "shares", "fieldtype": "Int", "width": 70},
		{"label": "Saves", "fieldname": "saves", "fieldtype": "Int", "width": 70},
		{
			"label": "Shares / reach %",
			"fieldname": "shares_per_reach",
			"fieldtype": "Float",
			"precision": 2,
			"width": 110,
		},
		{
			"label": "Avg watch (s)",
			"fieldname": "avg_watch_s",
			"fieldtype": "Float",
			"precision": 1,
			"width": 90,
		},
		{"label": "Skip rate %", "fieldname": "skip_rate", "fieldtype": "Float", "precision": 1, "width": 90},
		{"label": "Paid spend", "fieldname": "paid_spend", **money},
		{"label": "Ad impressions", "fieldname": "ad_impressions", "fieldtype": "Int", "width": 100},
		{"label": "Ad CTR %", "fieldname": "ad_ctr", "fieldtype": "Float", "precision": 2, "width": 80},
		{
			"label": "Ad hook rate %",
			"fieldname": "ad_hook_rate",
			"fieldtype": "Float",
			"precision": 2,
			"width": 100,
		},
		{"label": "Meta purchases", "fieldname": "meta_purchases", "fieldtype": "Int", "width": 100},
		{"label": "Meta ROAS", "fieldname": "meta_roas", "fieldtype": "Float", "precision": 2, "width": 90},
		{"label": "ERP orders", "fieldname": "erp_orders", "fieldtype": "Int", "width": 90},
		{"label": "ERP revenue", "fieldname": "erp_revenue", **money},
		{"label": "Cost / order (ERP)", "fieldname": "cost_per_order", **money},
		{"label": "Score (0-100)", "fieldname": "score", "fieldtype": "Float", "precision": 1, "width": 100},
	]


# ---------------------------------------------------------------------------
# DB
# ---------------------------------------------------------------------------

POST_FIELDS = [
	"name",
	"title",
	"published_at",
	"post_type",
	"caption",
	"trial_reel",
	"reach",
	"views",
	"shares",
	"saves",
	"shares_per_reach",
	"avg_watch_time_ms",
	"skip_rate",
	"ad_spend",
	"ad_purchases",
	"ad_roas",
]
OPTIONAL_POST_FIELDS = ["attributed_orders", "attributed_revenue", "campaign_tag"]


def _has(doctype: str, column: str) -> bool:
	try:
		return bool(frappe.db.has_column(doctype, column))
	except Exception:
		return False


def get_rows(filters) -> list[dict]:
	"""Scored rows (best first) for the filters; shared with the weekly digest."""
	filters = frappe._dict(filters or {})
	end = filters.get("to_date") or nowdate()
	start = filters.get("from_date") or add_days(end, -28)
	conditions: list = [
		["status", "=", "Published"],
		["published_at", "between", [str(start)[:10], str(end)[:10] + " 23:59:59"]],
	]
	if filters.get("post_type"):
		conditions.append(["post_type", "=", filters.post_type])
	if filters.get("only_with_paid"):
		conditions.append(["ad_spend", ">", 0])
	optional = [f for f in OPTIONAL_POST_FIELDS if _has("Social Post", f)]
	if filters.get("campaign_tag") and "campaign_tag" in optional:
		conditions.append(["campaign_tag", "like", f"%{filters.campaign_tag}%"])
	posts = frappe.get_all(
		"Social Post",
		filters=conditions,
		fields=POST_FIELDS + optional,
		order_by="published_at desc",
		limit_page_length=0,
	)
	if not posts:
		return []
	ads = frappe.get_all(
		"Social Ad",
		filters=[["social_post", "in", [p["name"] for p in posts]]],
		fields=["social_post", "spend", "impressions", "clicks", "video_plays"],
		limit_page_length=0,
	)
	ads_by_post: dict[str, dict] = {}
	for ad in ads:
		agg = ads_by_post.setdefault(
			ad["social_post"], {"spend": 0.0, "impressions": 0.0, "clicks": 0.0, "video_plays": 0.0}
		)
		for k in agg:
			agg[k] += flt(ad.get(k))
	return build_rows(posts, ads_by_post)


def execute(filters=None):
	currency = frappe.db.get_single_value("Social Account Settings", "currency") or "EGP"
	rows = get_rows(filters)
	if not rows:
		return get_columns(currency), []
	total = total_row(rows)
	top = rows[:10]
	chart = {
		"data": {
			"labels": [r["title"] or r["post"] for r in top],
			"datasets": [{"name": "Score", "values": [r["score"] for r in top]}],
		},
		"type": "bar",
	}
	summary = [
		{"label": "Posts", "value": len(rows), "datatype": "Int", "indicator": "Blue"},
		{"label": "Paid spend", "value": total["paid_spend"], "datatype": "Currency", "currency": currency},
		{"label": "Avg ad CTR %", "value": total["ad_ctr"], "datatype": "Float", "indicator": "Blue"},
		{"label": "ERP orders", "value": total["erp_orders"], "datatype": "Int", "indicator": "Green"},
		{
			"label": "Cost per order",
			"value": total["cost_per_order"],
			"datatype": "Currency",
			"currency": currency,
		},
	]
	return get_columns(currency), [*rows, total], None, chart, summary
