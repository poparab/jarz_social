"""Ad-fatigue detection from Social Ad Daily, run after every successful ads sync.

An ad is flagged when, over the last ``recent_days`` versus the ``baseline_days`` before them:
- the recent window spent at least ``min_spend``, AND
- the recent average frequency is at least ``min_frequency``, AND
- link CTR (plain CTR when the ad has no link clicks) dropped by ``ctr_drop_pct`` % or more,
  OR the cost per purchase (per message when there are no purchases) rose by 40 % or more.

Pure detection lives in ``detect``; ``run`` is the DB wrapper that stores the flag and alerts once
per ad when it NEWLY becomes fatigued (a still-fatigued ad is not re-announced every day).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import frappe
from frappe.utils import cint, flt

COST_RISE_PCT = 40.0
#: Fewer days of delivery than this in a window = not enough data to compare.
MIN_RECENT_DAYS = 2
MIN_BASELINE_DAYS = 3

DEFAULTS = {
	"fatigue_enabled": 1,
	"fatigue_recent_days": 3,
	"fatigue_baseline_days": 7,
	"fatigue_ctr_drop_pct": 25,
	"fatigue_min_frequency": 2.5,
	"fatigue_min_spend": 200,
}


# ---------------------------------------------------------------------------
# Pure
# ---------------------------------------------------------------------------


def _day(value) -> date | None:
	text = str(value or "")[:10]
	try:
		return date.fromisoformat(text)
	except ValueError:
		return None


def _sum(rows: list[dict], key: str) -> float:
	return sum(flt(r.get(key)) for r in rows)


def _ctr(rows: list[dict], use_link: bool) -> float:
	impressions = _sum(rows, "impressions")
	if impressions <= 0:
		return 0.0
	return _sum(rows, "link_clicks" if use_link else "clicks") / impressions * 100


def _frequency(rows: list[dict]) -> float:
	"""Mean of the daily frequency (impressions / reach when the day has no frequency value)."""
	values = []
	for r in rows:
		f = flt(r.get("frequency"))
		if f <= 0 and flt(r.get("reach")) > 0:
			f = flt(r.get("impressions")) / flt(r.get("reach"))
		if f > 0:
			values.append(f)
	return sum(values) / len(values) if values else 0.0


def _cost_per_result(rows: list[dict], key: str) -> float:
	results = _sum(rows, key)
	return _sum(rows, "spend") / results if results > 0 else 0.0


def _delivered(rows: list[dict]) -> list[dict]:
	return [r for r in rows if flt(r.get("impressions")) > 0 or flt(r.get("spend")) > 0]


def detect(
	daily_rows: list[dict],
	recent_days: int = 3,
	baseline_days: int = 7,
	ctr_drop_pct: float = 25,
	min_frequency: float = 2.5,
	min_spend: float = 200,
	currency: str = "EGP",
) -> tuple[bool, str]:
	"""Return ``(fatigued, reason)``; the reason is "" when not fatigued.

	The windows end on the newest day present in ``daily_rows``: the recent window is the
	``recent_days`` days up to and including it, the baseline the ``baseline_days`` before that.
	"""
	recent_days, baseline_days = max(cint(recent_days), 1), max(cint(baseline_days), 1)
	dated = [(d, r) for r in daily_rows or [] if (d := _day(r.get("date"))) is not None]
	if not dated:
		return False, ""
	end = max(d for d, _ in dated)
	recent_start = end - timedelta(days=recent_days - 1)
	base_start = recent_start - timedelta(days=baseline_days)
	recent = _delivered([r for d, r in dated if d >= recent_start])
	base = _delivered([r for d, r in dated if base_start <= d < recent_start])
	if len(recent) < min(MIN_RECENT_DAYS, recent_days) or len(base) < min(MIN_BASELINE_DAYS, baseline_days):
		return False, ""

	spend = _sum(recent, "spend")
	frequency = _frequency(recent)
	if spend < flt(min_spend) or frequency < flt(min_frequency):
		return False, ""

	reasons = []
	use_link = _sum(recent, "link_clicks") + _sum(base, "link_clicks") > 0
	ctr_recent, ctr_base = _ctr(recent, use_link), _ctr(base, use_link)
	if ctr_base > 0:
		drop = (ctr_base - ctr_recent) / ctr_base * 100
		if drop >= flt(ctr_drop_pct):
			label = "Link CTR" if use_link else "CTR"
			reasons.append(f"{label} {ctr_base:.1f}% → {ctr_recent:.1f}% (-{drop:.0f}%)")

	for key, label in (("purchases", "cost per purchase"), ("messaging_conversations", "cost per message")):
		if _sum(recent, key) + _sum(base, key) <= 0:
			continue  # no results of this kind at all: try the next kind
		cost_recent, cost_base = _cost_per_result(recent, key), _cost_per_result(base, key)
		if cost_recent > 0 and cost_base > 0:
			rise = (cost_recent - cost_base) / cost_base * 100
			if rise >= COST_RISE_PCT:
				reasons.append(
					f"rising {label} {cost_base:.0f} → {cost_recent:.0f} {currency} (+{rise:.0f}%)"
				)
		break  # purchases win; messages only when the ad has no purchases to compare
	if not reasons:
		return False, ""
	reasons.append(f"frequency {frequency:.1f}")
	reasons.append(f"last {recent_days} days: {spend:.0f} {currency}")
	return True, ", ".join(reasons)


def newly_fatigued(previous_flag: Any, flagged_now: bool) -> bool:
	return bool(flagged_now) and not cint(previous_flag)


def alert_text(items: list[dict]) -> tuple[str, str]:
	"""Subject and body for one combined alert; ``items``: ``{ad_name, reason, url}``."""
	n = len(items)
	subject = f"{n} ad{'s' if n != 1 else ''} showing fatigue"
	lines = [
		"These ads look worn out (falling CTR or rising cost with a high frequency). "
		"Consider a fresh creative or a new audience:",
		"",
	]
	for it in items:
		lines.append(f"- {it['ad_name']}: {it['reason']}")
		if it.get("url"):
			lines.append(f"  {it['url']}")
	return subject, "\n".join(lines)


# ---------------------------------------------------------------------------
# DB
# ---------------------------------------------------------------------------


def form_url(doctype: str, name: str) -> str:
	try:
		return frappe.utils.get_url_to_form(doctype, name)
	except Exception:
		return ""


def get_config(settings=None) -> dict:
	settings = settings or frappe.get_single("Social Account Settings")
	cfg = {}
	for key, default in DEFAULTS.items():
		value = settings.get(key)
		cfg[key] = default if value is None or value == "" else value
	cfg["currency"] = settings.get("currency") or "EGP"
	return cfg


def run() -> dict:
	"""Evaluate every live ad, store the flag, alert once per newly fatigued ad."""
	cfg = get_config()
	if not cint(cfg["fatigue_enabled"]):
		return {"status": "disabled"}
	recent_days, baseline_days = cint(cfg["fatigue_recent_days"]), cint(cfg["fatigue_baseline_days"])
	today = date.fromisoformat(frappe.utils.nowdate())
	live_since = (today - timedelta(days=max(recent_days, 1))).isoformat()

	ads = frappe.get_all(
		"Social Ad",
		fields=["name", "ad_name", "effective_status", "last_spend_date", "fatigue_flag"],
		limit_page_length=0,
	)
	candidates = [
		a
		for a in ads
		if a.get("effective_status") == "ACTIVE"
		or str(a.get("last_spend_date") or "")[:10] >= live_since
		or cint(a.get("fatigue_flag"))
	]
	if not candidates:
		return {"status": "ok", "checked": 0, "flagged": 0, "new": 0}

	since = (today - timedelta(days=recent_days + baseline_days + 2)).isoformat()
	rows = frappe.get_all(
		"Social Ad Daily",
		filters=[["ad_id", "in", [a["name"] for a in candidates]], ["date", ">=", since]],
		fields=[
			"ad_id",
			"date",
			"spend",
			"impressions",
			"reach",
			"frequency",
			"clicks",
			"link_clicks",
			"purchases",
			"messaging_conversations",
		],
		limit_page_length=0,
	)
	by_ad: dict[str, list[dict]] = {}
	for r in rows:
		by_ad.setdefault(str(r["ad_id"]), []).append(r)

	flagged = 0
	new_items: list[dict] = []
	now = frappe.utils.now_datetime()
	for ad in candidates:
		live = (
			ad.get("effective_status") == "ACTIVE" or str(ad.get("last_spend_date") or "")[:10] >= live_since
		)
		fatigued, reason = (False, "")
		if live:
			fatigued, reason = detect(
				by_ad.get(ad["name"], []),
				recent_days,
				baseline_days,
				flt(cfg["fatigue_ctr_drop_pct"]),
				flt(cfg["fatigue_min_frequency"]),
				flt(cfg["fatigue_min_spend"]),
				cfg["currency"],
			)
		was = cint(ad.get("fatigue_flag"))
		flagged += 1 if fatigued else 0
		if fatigued:
			values = {"fatigue_flag": 1, "fatigue_reason": reason}
			if not was:
				values["fatigue_detected_at"] = now
				new_items.append(
					{
						"ad_name": ad.get("ad_name") or ad["name"],
						"reason": reason,
						"url": form_url("Social Ad", ad["name"]),
					}
				)
			frappe.db.set_value("Social Ad", ad["name"], values, update_modified=False)
		elif was:
			frappe.db.set_value(
				"Social Ad",
				ad["name"],
				{"fatigue_flag": 0, "fatigue_reason": "", "fatigue_detected_at": None},
				update_modified=False,
			)
	frappe.db.commit()

	if new_items:
		from jarz_social.services.alerts import send_alert

		subject, body = alert_text(new_items)
		send_alert(subject, body)
	return {"status": "ok", "checked": len(candidates), "flagged": flagged, "new": len(new_items)}
