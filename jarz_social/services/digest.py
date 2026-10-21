"""Weekly digest: one short message with last week vs the week before, sent once per ISO week.

``weekly`` is scheduled daily; it only sends on ``weekly_digest_day`` and records the ISO week in
the cache so a second run (or a restart) the same week does nothing. The numbers come from the
same helpers the reports use (Creative Scorecard rows, Best Time to Post), so the digest and the
reports never disagree. Delivery is ``alerts.send_alert`` (email / desk notification / WhatsApp).
"""

from __future__ import annotations

from datetime import date, timedelta

import frappe
from frappe.utils import cint, flt

from jarz_social.services.fatigue import form_url

CACHE_KEY = "jarz_social_weekly_digest_sent"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
TOP_N = 5


# ---------------------------------------------------------------------------
# Pure
# ---------------------------------------------------------------------------


def iso_week_key(day: date) -> str:
	iso = day.isocalendar()
	return f"{iso[0]}-W{iso[1]:02d}"


def should_send(today: date, digest_day: str | None, last_sent_week: str | None) -> bool:
	"""True on the configured weekday (case-insensitive, default Monday) if this ISO week is unsent."""
	wanted = str(digest_day or "Monday").strip().lower()
	if wanted not in WEEKDAYS:
		wanted = "monday"
	return WEEKDAYS[today.weekday()] == wanted and str(last_sent_week or "") != iso_week_key(today)


def windows(today: date) -> tuple[tuple[date, date], tuple[date, date]]:
	"""(this, previous): the 7 days ending yesterday, and the 7 before those."""
	end = today - timedelta(days=1)
	this = (end - timedelta(days=6), end)
	prev = (this[0] - timedelta(days=7), this[0] - timedelta(days=1))
	return this, prev


def delta(now: float, before: float, pct: bool = True) -> str:
	"""' (+12%)' / ' (-5%)' / ' (new)' / '' for the week-over-week change."""
	if not before:
		return " (new)" if now else ""
	change = (now - before) / abs(before) * 100
	return f" ({change:+.0f}%)" if pct else ""


def split_best_worst(rows: list[dict], n: int = TOP_N) -> tuple[list[dict], list[dict]]:
	"""Top ``n`` and bottom ``n`` by score (rows come best first); a row is never in both."""
	top = rows[:n]
	rest = rows[len(top) :]
	return top, list(reversed(rest[-n:]))


def build_message(d: dict) -> tuple[str, str]:
	"""Subject and plain-text body from the gathered figures ``d`` (see ``gather``)."""
	cur, prev, cc = d["cur"], d["prev"], d.get("currency", "EGP")
	lines = [f"Week {d['label']} versus the week before.", ""]
	lines += [
		f"Posts published: {cur['posts']}{delta(cur['posts'], prev['posts'])}",
		f"Organic reach: {cur['reach']:,.0f}{delta(cur['reach'], prev['reach'])}",
		f"Ad spend: {cur['spend']:,.0f} {cc}{delta(cur['spend'], prev['spend'])}",
		f"Orders from social (ERP): {cur['orders']:,.0f}{delta(cur['orders'], prev['orders'])}",
		f"Revenue from social (ERP): {cur['revenue']:,.0f} {cc}{delta(cur['revenue'], prev['revenue'])}",
		"Cost per order: "
		+ (
			f"{cur['cost_per_order']:,.0f} {cc}{delta(cur['cost_per_order'], prev['cost_per_order'])}"
			if cur["cost_per_order"]
			else "n/a"
		),
	]

	def creative_lines(title, items):
		if not items:
			return
		lines.extend(["", title])
		for r in items:
			lines.append(f"- {r['title'] or r['post']} (score {r['score']:.0f}): {r['url']}")

	creative_lines("Best creatives", d["top"])
	creative_lines("Weakest creatives", d["bottom"])
	if d.get("best_time"):
		lines.extend(["", f"Best time to post (last 90 days): {d['best_time']}"])
	if d["graduate"]:
		lines.extend(
			[
				"",
				"Trial reels waiting to be graduated (do it in the Instagram app, then tick Graduated done):",
			]
		)
		lines += [f"- {r['title'] or r['name']}: {r['url']}" for r in d["graduate"]]
	if d["fatigued"]:
		lines.extend(["", "Fatigued ads (refresh the creative or the audience):"])
		lines += [f"- {r['ad_name']}: {r['reason']} {r['url']}" for r in d["fatigued"]]
	if d["failed"]:
		lines.extend(
			["", "Failed posts this week (open the post, read the error, fix it and schedule again):"]
		)
		lines += [f"- {r['title'] or r['name']}: {r['error']} {r['url']}" for r in d["failed"]]
	if not (d["graduate"] or d["fatigued"] or d["failed"]):
		lines.extend(["", "Nothing needs attention."])
	return f"Weekly digest {d['label']}", "\n".join(lines)


# ---------------------------------------------------------------------------
# DB
# ---------------------------------------------------------------------------


def _has(doctype: str, column: str) -> bool:
	try:
		return bool(frappe.db.has_column(doctype, column))
	except Exception:
		return False


def _window_totals(window: tuple[date, date]) -> dict:
	start, end = window[0].isoformat(), window[1].isoformat()
	fields = ["name", "reach"] + [
		f for f in ("attributed_orders", "attributed_revenue") if _has("Social Post", f)
	]
	posts = frappe.get_all(
		"Social Post",
		filters=[["status", "=", "Published"], ["published_at", "between", [start, end + " 23:59:59"]]],
		fields=fields,
		limit_page_length=0,
	)
	spend = sum(
		flt(r.get("spend"))
		for r in frappe.get_all(
			"Social Ad Daily",
			filters=[["date", "between", [start, end]]],
			fields=["spend"],
			limit_page_length=0,
		)
	)
	orders = sum(flt(p.get("attributed_orders")) for p in posts)
	return {
		"posts": len(posts),
		"reach": sum(flt(p.get("reach")) for p in posts),
		"spend": spend,
		"orders": orders,
		"revenue": sum(flt(p.get("attributed_revenue")) for p in posts),
		"cost_per_order": spend / orders if orders else 0.0,
	}


def _best_time(today: date) -> str:
	try:
		from jarz_social.jarz_social.report.best_time_to_post import best_time_to_post

		filters = {
			"from_date": (today - timedelta(days=90)).isoformat(),
			"to_date": today.isoformat(),
			"metric": "Shares / reach",
			"min_posts": 2,
		}
		data = best_time_to_post.execute(filters)[1]
		if not data:
			return ""
		best = max(data, key=lambda r: flt(r["median_spr"]))
		return f"{best['weekday']} {best['hour']} (median shares/reach {flt(best['median_spr']):.2f}%, {best['posts']} posts)"
	except Exception:
		return ""


def gather(today: date) -> dict:
	from jarz_social.jarz_social.report.creative_scorecard import creative_scorecard

	this, prev = windows(today)
	rows = creative_scorecard.get_rows({"from_date": this[0].isoformat(), "to_date": this[1].isoformat()})
	for r in rows:
		r["url"] = form_url("Social Post", r["post"])
	top, bottom = split_best_worst(rows)

	graduate = frappe.get_all(
		"Social Post",
		filters={"graduation_flag": "Graduate", "graduated_done": 0},
		fields=["name", "title"],
		limit_page_length=20,
	)
	for r in graduate:
		r["url"] = form_url("Social Post", r["name"])

	fatigued = []
	if _has("Social Ad", "fatigue_flag"):
		fatigued = frappe.get_all(
			"Social Ad",
			filters={"fatigue_flag": 1},
			fields=["name", "ad_name", "fatigue_reason"],
			limit_page_length=20,
		)
		for r in fatigued:
			r["reason"] = r.get("fatigue_reason") or ""
			r["url"] = form_url("Social Ad", r["name"])

	week_start = this[0].isoformat()
	failed = {
		p["name"]: {
			"name": p["name"],
			"title": p.get("title"),
			"error": (p.get("last_error") or "").strip()[:200],
		}
		for p in frappe.get_all(
			"Social Post",
			filters=[["status", "=", "Failed"], ["modified", ">=", week_start]],
			fields=["name", "title", "last_error"],
			limit_page_length=20,
		)
	}
	logs = frappe.get_all(
		"Publish Log",
		filters=[["ok", "=", 0], ["creation", ">=", week_start]],
		fields=["social_post", "step", "error_code", "response"],
		order_by="creation desc",
		limit_page_length=50,
	)
	for log in logs:
		name = log.get("social_post")
		if name and name not in failed:
			title = frappe.db.get_value("Social Post", name, "title")
			detail = f"{log.get('step') or 'step'} {log.get('error_code') or ''}".strip()
			failed[name] = {"name": name, "title": title, "error": detail}
	for r in failed.values():
		r["url"] = form_url("Social Post", r["name"])

	return {
		"label": iso_week_key(this[0]),
		"currency": frappe.db.get_single_value("Social Account Settings", "currency") or "EGP",
		"cur": _window_totals(this),
		"prev": _window_totals(prev),
		"top": top,
		"bottom": bottom,
		"best_time": _best_time(today),
		"graduate": graduate,
		"fatigued": fatigued,
		"failed": list(failed.values())[:10],
	}


def weekly() -> dict | None:
	"""Scheduler entry (daily, 09:30 Cairo). Sends the digest on the configured day, once per week."""
	settings = frappe.get_single("Social Account Settings")
	enabled = settings.get("weekly_digest_enabled")
	if enabled is not None and enabled != "" and not cint(enabled):
		return None
	today = date.fromisoformat(frappe.utils.nowdate())
	try:
		last = frappe.cache().get_value(CACHE_KEY)
	except Exception:
		last = None
	if not should_send(today, settings.get("weekly_digest_day"), last if isinstance(last, str) else None):
		return None
	try:
		subject, body = build_message(gather(today))
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Jarz Social weekly digest")
		return {"status": "error"}
	from jarz_social.services.alerts import send_alert

	send_alert(subject, body)
	try:
		frappe.cache().set_value(CACHE_KEY, iso_week_key(today))
	except Exception:
		pass
	return {"status": "sent", "week": iso_week_key(today)}
