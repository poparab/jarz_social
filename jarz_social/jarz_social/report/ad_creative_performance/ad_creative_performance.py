"""Ad Creative Performance - per ad over a date range, from Social Ad Daily (read-only)."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, nowdate

from jarz_social.services.ads_insights import aggregate_by_ad

MESSAGE = (
	"Purchases and ROAS are what Meta attributes (7-day click + 1-day view). "
	"Meta credits almost every web order to ads, so treat them as relative, not as sales."
)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	to_date = filters.to_date or nowdate()
	from_date = filters.from_date or add_days(to_date, -30)
	min_spend = flt(filters.min_spend_for_chart) if filters.min_spend_for_chart not in (None, "") else 200.0

	ad_filters = {}
	if filters.campaign:
		ad_filters["campaign_name"] = ["like", f"%{filters.campaign}%"]
	if cint(filters.only_matched):
		ad_filters["social_post"] = ["!=", ""]
	ads = {
		a["name"]: a
		for a in frappe.get_all(
			"Social Ad",
			filters=ad_filters,
			fields=["name", "ad_name", "campaign_name", "thumbnail_url", "social_post"],
			limit_page_length=0,
		)
	}
	if not ads:
		return get_columns(), [], MESSAGE, None

	daily = frappe.get_all(
		"Social Ad Daily",
		filters=[["date", "between", [from_date, to_date]], ["ad_id", "in", list(ads)]],
		fields=[
			"ad_id", "date", "spend", "impressions", "reach", "clicks", "link_clicks",
			"video_plays_3s", "thruplays", "purchases", "purchase_value", "messaging_conversations",
		],
		limit_page_length=0,
	)
	totals = aggregate_by_ad(daily)

	posts = {}
	post_names = [a["social_post"] for a in ads.values() if a["social_post"]]
	if post_names:
		posts = {
			p["name"]: p
			for p in frappe.get_all(
				"Social Post",
				filters={"name": ["in", post_names]},
				fields=["name", "post_type", "trial_reel", "graduation_flag", "graduated_done"],
				limit_page_length=0,
			)
		}

	rows = []
	for ad_id, t in totals.items():
		ad = ads[ad_id]
		post = posts.get(ad["social_post"]) or {}
		rows.append(
			{
				"thumbnail": ad["thumbnail_url"],
				"ad_name": ad["ad_name"] or ad_id,
				"campaign_name": ad["campaign_name"],
				"social_post": ad["social_post"],
				"post_type": post.get("post_type"),
				"graduated": _graduated(post),
				"spend": t["spend"],
				"impressions": t["impressions"],
				"reach": t["reach"],
				"frequency": t["frequency"],
				"ctr": t["ctr"],
				"cpm": t["cpm"],
				"cpc": t["cpc"],
				"hook_rate": t["hook_rate"],
				"hold_rate": t["hold_rate"],
				"thruplays": t["thruplays"],
				"purchases": t["purchases"],
				"cost_per_purchase": t["cost_per_purchase"],
				"purchase_value": t["purchase_value"],
				"roas": t["roas"],
				"messaging_conversations": t["messaging_conversations"],
				"cost_per_message": t["cost_per_message"],
			}
		)
	rows.sort(key=lambda r: r["spend"], reverse=True)
	return get_columns(), rows, MESSAGE, get_chart(rows, min_spend)


def _graduated(post: dict) -> str:
	if not post or not cint(post.get("trial_reel")):
		return ""
	if cint(post.get("graduated_done")):
		return _("Graduated")
	if post.get("graduation_flag") == "Graduate":
		return _("Flagged to graduate")
	return _("Trial")


def get_chart(rows: list[dict], min_spend: float):
	"""Top 10 by Meta-reported ROAS among ads that spent at least `min_spend`."""
	top = sorted(
		(r for r in rows if r["spend"] >= min_spend and r["purchase_value"] > 0),
		key=lambda r: r["roas"],
		reverse=True,
	)[:10]
	if not top:
		return None
	return {
		"data": {
			"labels": [(r["ad_name"] or "")[:28] for r in top],
			"datasets": [{"name": _("ROAS (Meta-reported)"), "values": [round(r["roas"], 2) for r in top]}],
		},
		"type": "bar",
	}


def get_columns():
	def c(label, fieldname, fieldtype="Data", width=100, options=None):
		col = {"label": _(label), "fieldname": fieldname, "fieldtype": fieldtype, "width": width}
		if options:
			col["options"] = options
		return col

	return [
		c("Creative", "thumbnail", "Data", 70),
		c("Ad", "ad_name", "Data", 220),
		c("Campaign", "campaign_name", "Data", 160),
		c("Post", "social_post", "Link", 130, "Social Post"),
		c("Post Type", "post_type", "Data", 80),
		c("Trial Reel", "graduated", "Data", 130),
		c("Spend", "spend", "Currency", 100),
		c("Impressions", "impressions", "Int", 100),
		c("Reach (sum of daily)", "reach", "Int", 110),
		c("Frequency", "frequency", "Float", 80),
		c("CTR %", "ctr", "Percent", 80),
		c("CPM", "cpm", "Currency", 90),
		c("CPC", "cpc", "Currency", 90),
		c("Hook Rate %", "hook_rate", "Percent", 90),
		c("Hold Rate %", "hold_rate", "Percent", 90),
		c("ThruPlays", "thruplays", "Int", 90),
		c("Purchases (Meta-reported)", "purchases", "Int", 120),
		c("Cost / Purchase", "cost_per_purchase", "Currency", 110),
		c("Purchase Value (Meta-reported)", "purchase_value", "Currency", 130),
		c("ROAS (Meta-reported)", "roas", "Float", 110),
		c("Messaging Conversations", "messaging_conversations", "Int", 120),
		c("Cost / Message", "cost_per_message", "Currency", 100),
	]
