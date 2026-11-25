"""The media buyer's daily rulebook as a server job (the port of ``scripts/today/daily_run.py``).

Twice a day (08:00 and 20:00 Cairo, after the 06:15 ads sync) it reads the synced Meta numbers (``Social Ad``,
``Social Ad Daily``), the website orders of ERPNext and the Studio rules, applies the fixed rules of
``services/studio/paid_rulebook.py`` (test-round day-4 look and day-7 read, retire rules, the CBO's budget step sized by
cost per purchase, the cost per extra order, learning and frequency notes, stock) and writes the result as Studio
Signals for Today and the paid overview:

* ``jobs-paid``: sections ``paid`` and ``signals``; rows of the day are replaced on every run, a line whose cause is gone
  is resolved. The old evening run kept only the test pauses and the day-7 reads in ``paid``; so does the 20:00 run.
* ``jobs-paid-budget``: section ``budget``, written by the 08:00 run only (the evening run leaves it).
* ``jobs-paid-state``: one hidden row (resolved) per run holding the CBO budget last seen and the day of its last step,
  the memory the old script kept in ``state.json``.

It never changes a budget, pauses an ad or calls Meta; it only writes lines. It runs in Shadow too (it notifies nobody:
Today shows the lines to the founder and the lead; a failed run is reported by ``base.run_job`` in Live only).

What the server does not hold is said in one line each instead of guessed: the 7-day frequency, Mango stock (WooCommerce),
and the ad-set structure until the first ads sync after the structure fields were added (``Social Ad.campaign_budget`` ...).
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import frappe

from jarz_social.services.studio import paid_rulebook as rb
from jarz_social.services.studio import rules, words
from jarz_social.services.studio.common import to_date
from jarz_social.services.studio.jobs import base

SRC = "jobs-paid"
SRC_BUDGET = "jobs-paid-budget"
SRC_STATE = "jobs-paid-state"
EVENING_HOUR = 14  # a run from this hour on is the 20:00 one


def slot_of(now) -> str:
	return "20" if now.hour >= EVENING_HOUR else "08"


# ------------------------------------------------------------------ loading


def action_count(raw, *types) -> float:
	"""First matching action count of a ``raw_actions`` JSON (``{"actions": [...]}``)."""
	try:
		body = json.loads(raw) if isinstance(raw, str) and raw else (raw or {})
	except ValueError:
		return 0.0
	got = {a.get("action_type"): rb.f(a.get("value")) for a in (body.get("actions") or []) if isinstance(a, dict)}
	for t in types:
		if t in got:
			return got[t]
	return 0.0


def add_to_cart(raw) -> float:
	return action_count(raw, "omni_add_to_cart", "add_to_cart", "offsite_conversion.fb_pixel_add_to_cart")


def _dt_date(value) -> date | None:
	dt = base.wall(value)
	return dt.date() if dt else None


def load_orders(today: date, days: int):
	"""Website orders a day (the old ``E.SQL``: submitted Sales Invoices that carry a WooCommerce order id), or ``None``
	when ERPNext cannot say."""
	try:
		if not frappe.db.has_column("Sales Invoice", "woo_order_id"):
			return None
		out: dict[date, int] = {}
		for r in frappe.get_all(
			"Sales Invoice",
			filters={"docstatus": 1, "woo_order_id": ["is", "set"], "posting_date": [">=", (today - timedelta(days=days)).isoformat()]},
			fields=["posting_date"],
			limit_page_length=0,
		):
			d = to_date(r.get("posting_date"))
			if d:
				out[d] = out.get(d, 0) + 1
		return out
	except Exception:
		return None


def load_freq7():
	"""The 7-day frequency of each ad. The sync holds daily rows only and the 7-day frequency needs the unique reach of
	the week, so the server does not have it: ``None`` (the rulebook says so in one line)."""
	return None


def load_stock():
	"""Mango stock. The old script read WooCommerce stock status, which this app cannot read: ``None``."""
	return None


def load_facts(today: date, R) -> dict:
	since = today - timedelta(days=int(R.paid_lookback_days))
	ad_rows = frappe.get_all(
		"Social Ad",
		fields=[
			"ad_id", "ad_name", "effective_status", "campaign_id", "campaign_name", "adset_id", "adset_name",
			"campaign_status", "campaign_budget", "campaign_created_time", "adset_status", "adset_budget",
			"adset_min_spend", "adset_learning", "adset_start_time", "adset_created_time",
		],
		limit_page_length=0,
	)
	ads, campaigns, adsets = [], {}, {}
	structure = False
	for a in ad_rows:
		if not a.get("ad_id"):
			continue
		cid, sid = a.get("campaign_id") or "", a.get("adset_id") or ""
		ads.append({"id": a["ad_id"], "name": a.get("ad_name") or a["ad_id"], "adset_id": sid, "campaign_id": cid, "status": a.get("effective_status") or ""})
		if a.get("campaign_created_time") or a.get("adset_created_time"):
			structure = True
		if cid and cid not in campaigns:
			campaigns[cid] = {
				"id": cid, "name": a.get("campaign_name") or cid, "status": a.get("campaign_status") or "",
				"budget": rb.f(a.get("campaign_budget")), "created": _dt_date(a.get("campaign_created_time")),
			}
		if sid and sid not in adsets:
			adsets[sid] = {
				"id": sid, "name": a.get("adset_name") or sid, "campaign_id": cid, "status": a.get("adset_status") or "",
				"budget": rb.f(a.get("adset_budget")), "min_spend": rb.f(a.get("adset_min_spend")),
				"learning": a.get("adset_learning") or None, "start": _dt_date(a.get("adset_start_time")),
				"created": _dt_date(a.get("adset_created_time")),
			}
	by_ad = {a["id"]: a for a in ads}
	daily, account_spend, last_day = [], {}, None
	for r in frappe.get_all(
		"Social Ad Daily",
		filters=[["date", ">=", since.isoformat()]],
		fields=["ad_id", "date", "spend", "impressions", "link_clicks", "purchases", "messaging_conversations", "video_plays_3s", "raw_actions"],
		limit_page_length=0,
	):
		d = to_date(r.get("date"))
		if d is None:
			continue
		a = by_ad.get(r.get("ad_id")) or {}
		spend = rb.f(r.get("spend"))
		account_spend[d] = account_spend.get(d, 0.0) + spend
		last_day = d if last_day is None or d > last_day else last_day
		v3 = rb.f(r.get("video_plays_3s"))
		daily.append({
			"ad_id": r.get("ad_id"), "adset_id": a.get("adset_id", ""), "campaign_id": a.get("campaign_id", ""), "date": d,
			"spend": spend, "imp": rb.f(r.get("impressions")), "clicks": rb.f(r.get("link_clicks")),
			"p": rb.f(r.get("purchases")), "atc": add_to_cart(r.get("raw_actions")), "chat": rb.f(r.get("messaging_conversations")),
			"v3": v3, "plays": v3,
		})
	stale = []
	if last_day is None or last_day < today - timedelta(days=1):
		stale.append(words.line("pr.stale_ads", day=last_day.isoformat() if last_day else "-"))
	orders = load_orders(today, 2 * int(R.step_down_window_days) + 1)
	if orders is None:
		stale.append(words.line("pr.stale_orders"))
	return {
		"campaigns": list(campaigns.values()), "adsets": list(adsets.values()), "ads": ads, "daily": daily,
		"account_spend": account_spend, "orders": orders, "freq7": load_freq7(), "stock": load_stock(), "stale": stale,
		"structure": structure,
	}


def previous_state() -> dict | None:
	rows = frappe.get_all(
		"Studio Signal",
		filters={"src": SRC_STATE, "signal_key": "state"},
		fields=["ids_json", "signal_date"],
		order_by="signal_date desc",
		limit_page_length=1,
	)
	if not rows:
		return None
	try:
		body = json.loads(rows[0].get("ids_json") or "{}")
	except ValueError:
		return None
	return body if isinstance(body, dict) else None


# ------------------------------------------------------------------ writing


def write_state(today: date, state: dict) -> None:
	base.put_signal({
		"signal_date": today, "section": "signals", "src": SRC_STATE, "signal_key": "state", "level": "info",
		**base.text_values(words.line("pr.state")), "owner_name": "", "ids_json": json.dumps(state, ensure_ascii=False), "resolved": 1,
	})


def _run(ctx: base.Ctx) -> None:
	today = ctx.today
	R = rb.Rules(rules.get_many(rb.RULE_KEYS, today))
	facts = load_facts(today, R)
	slot = slot_of(ctx.now)
	main = rb.pick_campaigns(facts["campaigns"])["main"] if facts["structure"] else None
	state = None
	if main is not None:
		prev = previous_state()
		facts["last_step"] = rb.track_step(prev, main["id"], main["budget"], today)
		state = {"campaign": main["id"], "budget": main["budget"], "last_step": facts["last_step"].isoformat() if facts["last_step"] else None}
	out = rb.decide(today, R, facts, slot)
	ctx.count("paid", len(out["paid"]))
	ctx.count("signals", len(out["signals"]))
	base.write_signals(SRC, out["paid"] + out["signals"], today, ctx)
	if slot == "08":
		ctx.count("budget", len(out["budget"]))
		base.write_signals(SRC_BUDGET, out["budget"], today, ctx)
	ctx.count("closed", base.resolve_earlier((SRC, SRC_BUDGET), today))
	if state is not None:
		write_state(today, state)


SPEC = base.JobSpec("paid_rules", "Paid rulebook lines", 720, True, _run, "0 8,20 * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
