"""Sunday scorecard fill (SYSTEM_DESIGN 9 C5: the system fills the scorecard; DATA_MODEL 9.3).

Runs every morning and works on the last COMPLETED week (Sunday to Saturday). It fills only the numbers the system
can read from Social Ad Daily, Social Ad, Post Results and the posts, and leaves everything else to people:

* filled here: ``orders`` (website orders, read from ERPNext), ``ad_spend``, ``ad_purchases``, ``cost_per_purchase``, ``cpm``, ``frequency_max``,
  ``new_creatives``, ``young_ad_spend_share``, ``hold3_avg``, ``watch_avg_s``, ``pieces_posted``,
  ``gates_held_weeks``, plus two system lines (reads filed, posts that did not go out).
* left alone: ``tagged_order_share``, ``cost_per_tagged_order``, ``cost_per_new_customer`` and the five gate Checks.
  They need the WooCommerce order attribution (paid tag, first-ever order) and the chat sessions, which this app cannot
  read; Abdelrahman's measurement reaches the card through ``service.scorecard_set`` and this job never overwrites it.
  Also left alone: ``whatsapp_first_reply_min`` (a person) and every review field.
* ``orders`` is the old dashboard's definition (``scripts/ads-dashboard/erp_daily_pull.py``): Sales Invoices with
  ``docstatus = 1`` and a WooCommerce order id, by posting date in the week. It includes orders staff entered from chats.
  A site without the ``woo_order_id`` column leaves it empty for ``service.scorecard_set``.

Idempotent per week: a missing scorecard is created ``Ready``; a ``Filling`` one is refreshed and set ``Ready``;
a ``Ready`` one is refreshed only when a number changed; a ``Reviewed`` one is never touched. Lines added by hand
are kept. The founder and the lead are told once, when the card first becomes ``Ready``. It writes records and
notifies, so it does NOT run in Shadow.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import lifecycle, lifecycle_facts, notify, readings, scorecard
from jarz_social.services.studio.common import to_date
from jarz_social.services.studio.jobs import base

YOUNG_AD_DAYS = 14
SYSTEM_NUMBERS = (
	"orders", "ad_spend", "ad_purchases", "cost_per_purchase", "cpm", "frequency_max", "new_creatives",
	"young_ad_spend_share", "hold3_avg", "watch_avg_s", "pieces_posted", "gates_held_weeks",
)  # fmt: skip
LINE_READS = "72-hour reads filed"
LINE_MISSED = "Planned posts that did not go out"
LINE_HOLD = "3-second hold average"
NOT_AVAILABLE = "not available from the API"


def last_completed_week(today: date) -> date:
	"""The Sunday that starts the most recent week that has ended (a Saturday or earlier)."""
	this_sunday = today - timedelta(days=(today.weekday() + 1) % 7)
	return this_sunday - timedelta(days=7)


def _num(v) -> float:
	try:
		return float(v or 0)
	except (TypeError, ValueError):
		return 0.0


def _div(a: float, b: float, digits: int = 2) -> float | None:
	return round(a / b, digits) if b else None


def held_weeks(this_gates_held: bool, week_start: date, previous: Iterable[Mapping[str, Any]]) -> int:
	"""Consecutive weeks up to and including this one where all five gates held (DATA_MODEL 10)."""
	if not this_gates_held:
		return 0
	by_week = {to_date(r["week_start"]): scorecard.gates_all_held(r) for r in previous}
	n, week = 1, week_start - timedelta(days=7)
	while by_week.get(week):
		n += 1
		week -= timedelta(days=7)
	return n


def compute(
	week_start: date,
	daily: Iterable[Mapping[str, Any]],
	ad_first_day: Mapping[str, date],
	reads: Iterable[Mapping[str, Any]],
	published: Iterable[Mapping[str, Any]],
	missed: int,
	previous: Iterable[Mapping[str, Any]] = (),
	current_gates: Mapping[str, Any] | None = None,
	orders: int | None = None,
) -> dict:
	"""The week's numbers from plain rows. ``daily``: Social Ad Daily rows (``ad_id``, ``date``, ``spend``,
	``impressions``, ``purchases``, ``frequency``). ``ad_first_day``: ``ad_id`` to the day it first spent.
	``reads``: 72h Post Results rows filed in the week. ``published``: posts published in the week with their
	``studio_piece``. Returns ``{"values": {...}, "lines": [(label, value)]}``; a number with no data is ``None``."""
	daily = [d for d in daily]
	spend = sum(_num(d.get("spend")) for d in daily)
	impressions = sum(_num(d.get("impressions")) for d in daily)
	purchases = int(sum(_num(d.get("purchases")) for d in daily))
	young = 0.0
	for d in daily:
		first = ad_first_day.get(d.get("ad_id"))
		day = to_date(d.get("date"))
		if first is not None and day is not None and (day - first).days < YOUNG_AD_DAYS:
			young += _num(d.get("spend"))
	new = sum(1 for ad, first in ad_first_day.items() if week_start <= first <= week_start + timedelta(days=6))
	holds = [h for h in (r["hold3_pct"] if r.get("hold3_pct") is not None else readings.hold3_from_skip_rate(r.get("skip_rate")) for r in reads) if h is not None]
	holds = [_num(h) for h in holds]
	watch = [_num(r["avg_watch_time_ms"]) / 1000.0 for r in reads if r.get("avg_watch_time_ms")]
	values = {
		"orders": orders,
		"ad_spend": round(spend, 2),
		"ad_purchases": purchases,
		"cost_per_purchase": _div(spend, purchases),
		"cpm": _div(spend * 1000.0, impressions),
		"frequency_max": max((_num(d.get("frequency")) for d in daily), default=None),
		"new_creatives": new,
		"young_ad_spend_share": round(young / spend * 100.0, 1) if spend else None,
		"hold3_avg": round(sum(holds) / len(holds), 1) if holds else None,
		"watch_avg_s": round(sum(watch) / len(watch), 1) if watch else None,
		"pieces_posted": len({p.get("studio_piece") for p in published if p.get("studio_piece")}),
	}
	gates = current_gates or {}
	values["gates_held_weeks"] = held_weeks(scorecard.gates_all_held(gates), week_start, previous) if gates else 0
	reads = list(reads)
	lines = [(LINE_READS, str(len(reads))), (LINE_MISSED, str(int(missed)))]
	if values["hold3_avg"] is None:
		lines.append((LINE_HOLD, NOT_AVAILABLE))  # no entered hold to average: a person fills it, nothing is guessed
	return {"values": values, "lines": lines}


def plan(existing: Mapping[str, Any] | None, built: Mapping[str, Any]) -> dict:
	"""What to do with the week's card: ``{action: create|update|skip, set: {...}, tell: bool}``."""
	values = dict(built["values"])
	if existing is None:
		return {"action": "create", "set": {**values, "status": "Ready"}, "tell": True}
	status = existing.get("status")
	if status == "Reviewed":
		return {"action": "skip", "set": {}, "tell": False}
	changed = {k: v for k, v in values.items() if v != existing.get(k) and not (v is None and existing.get(k) in (None, 0, ""))}
	if values.get("orders") is None:
		changed.pop("orders", None)  # ERPNext could not say: never wipe a number that service.scorecard_set filled
	if status == "Filling":
		return {"action": "update", "set": {**changed, "status": "Ready"}, "tell": True}
	lines_old = {(ln.get("label"), ln.get("value")) for ln in existing.get("lines") or () if ln.get("source") == "system"}
	if not changed and lines_old == set(built["lines"]):
		return {"action": "skip", "set": {}, "tell": False}
	return {"action": "update", "set": changed, "tell": False}


# ------------------------------------------------------------------ facts and runner


def count_orders(week_start: date) -> int | None:
	"""Website orders of the week (the old dashboard's definition), or ``None`` when ERPNext cannot say."""
	end = week_start + timedelta(days=6)
	try:
		if not frappe.db.has_column("Sales Invoice", "woo_order_id"):
			return None
		return int(
			frappe.db.count(
				"Sales Invoice",
				filters={"docstatus": 1, "woo_order_id": ["is", "set"], "posting_date": ["between", [week_start.isoformat(), end.isoformat()]]},
			)
			or 0
		)
	except Exception:
		return None


def load(week_start: date) -> dict:
	end = week_start + timedelta(days=6)
	span = [["date", ">=", week_start.isoformat()], ["date", "<=", end.isoformat()]]
	daily = [dict(r) for r in frappe.get_all(
		"Social Ad Daily", filters=span, fields=["ad_id", "date", "spend", "impressions", "purchases", "frequency"], limit_page_length=0
	)]
	ads = {a["ad_id"]: a for a in frappe.get_all(
		"Social Ad", filters={"ad_id": ["in", list({d["ad_id"] for d in daily}) or ["-"]]},
		fields=["ad_id", "first_spend_date", "created_time"], limit_page_length=0,
	)}
	first_day = {}
	for ad_id, a in ads.items():
		day = to_date(a.get("first_spend_date")) or to_date(a.get("created_time"))
		if day:
			first_day[ad_id] = day
	new_ads = frappe.get_all(
		"Social Ad", filters={"first_spend_date": ["between", [week_start.isoformat(), end.isoformat()]]}, fields=["ad_id", "first_spend_date"], limit_page_length=0
	)
	first_day.update({a["ad_id"]: to_date(a["first_spend_date"]) for a in new_ads if a.get("first_spend_date")})
	reads = [dict(r) for r in frappe.get_all(
		"Post Results",
		filters={"age_bucket": "72h", "pulled_at": ["between", [week_start.isoformat(), (end + timedelta(days=1)).isoformat()]]},
		fields=["hold3_pct", "skip_rate", "avg_watch_time_ms"], limit_page_length=0,
	)]
	published = [dict(r) for r in frappe.get_all(
		"Social Post",
		filters={"status": "Published", "published_at": ["between", [week_start.isoformat(), (end + timedelta(days=1)).isoformat()]]},
		fields=["name", "studio_piece"], limit_page_length=0,
	)]
	missed = frappe.db.count(
		"Social Post",
		filters={"status": ["in", ["Failed", "Draft", "Checked", "Scheduled"]], "studio_piece": ["is", "set"], "slot_time": ["between", [week_start.isoformat(), (end + timedelta(days=1)).isoformat()]]},
	)
	previous = [dict(r) for r in frappe.get_all(
		"Studio Scorecard", filters={"week_start": ["<", week_start.isoformat()]},
		fields=["week_start", "gate_pixel", "gate_holdout", "gate_new_customer_cost", "gate_frequency", "gate_whatsapp"],
		order_by="week_start desc", limit_page_length=12,
	)]
	return {"daily": daily, "first_day": first_day, "reads": reads, "published": published, "missed": int(missed or 0), "previous": previous, "orders": count_orders(week_start)}


def _existing(week_start: date) -> dict | None:
	rows = frappe.get_all("Studio Scorecard", filters={"week_start": week_start.isoformat()}, fields=["name", "status", *SYSTEM_NUMBERS, "gate_pixel", "gate_holdout", "gate_new_customer_cost", "gate_frequency", "gate_whatsapp"], limit_page_length=1)
	if not rows:
		return None
	row = dict(rows[0])
	row["lines"] = [
		dict(x) for x in frappe.get_all(
			"Studio Scorecard Line", filters={"parent": row["name"], "parenttype": "Studio Scorecard"},
			fields=["label", "value", "source", "added_by", "at"], parent_doctype="Studio Scorecard", order_by="idx asc", limit_page_length=0,
		)
	]
	return row


def _apply(week_start: date, built: Mapping[str, Any], p: Mapping[str, Any], existing: Mapping[str, Any] | None, now: datetime) -> str:
	with lifecycle.service_flag():
		if existing is None:
			doc = frappe.get_doc({"doctype": "Studio Scorecard", "week_start": week_start, "week_end": scorecard.week_end_for(week_start)})
		else:
			doc = frappe.get_doc("Studio Scorecard", existing["name"])
		for k, v in p["set"].items():
			doc.set(k, v)
		# system lines are replaced; lines a person added stay
		keep = [dict(r) for r in (existing or {}).get("lines") or () if r.get("source") != "system"]
		system = [{"label": label, "value": value, "source": "system", "at": now} for label, value in built["lines"]]
		doc.set("lines", keep + system)
		if existing is None:
			doc.insert(ignore_permissions=True)
		else:
			doc.save(ignore_permissions=True)
	return doc.name


def _tell(week_start: date, name: str) -> None:
	users = base.unique(lifecycle_facts.users_with_role(actors.FOUNDER) + lifecycle_facts.users_with_role(actors.LEAD))
	notify.notify(
		"scorecard_ready",
		users,
		f"The scorecard for the week of {week_start.isoformat()} is ready to review",
		"The system filled the numbers it can read. Add what it cannot and review it.",
		("Studio Scorecard", name),
		f"/results?week={week_start.isoformat()}",
	)


def _run(ctx: base.Ctx) -> None:
	week = last_completed_week(ctx.today)
	existing = _existing(week)
	if existing is not None and existing.get("status") == "Reviewed":
		ctx.count("reviewed")
		return
	facts = load(week)
	gates = {k: (existing or {}).get(k) for k in ("gate_pixel", "gate_holdout", "gate_new_customer_cost", "gate_frequency", "gate_whatsapp")}
	built = compute(week, facts["daily"], facts["first_day"], facts["reads"], facts["published"], facts["missed"], facts["previous"], gates if existing else None, facts["orders"])
	p = plan(existing, built)
	if p["action"] == "skip":
		ctx.count("unchanged")
		return
	name = ctx.item(f"scorecard {week}", _apply, week, built, p, existing, ctx.now)
	if not name:
		return
	ctx.count("created" if p["action"] == "create" else "updated")
	if p["tell"]:
		ctx.item(f"tell {name}", _tell, week, name)
		ctx.count("told")


SPEC = base.JobSpec("scorecard_fill", "Sunday scorecard fill", 1440, False, _run, "40 6 * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
