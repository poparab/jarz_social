"""Trial-reel graduation: rank each ISO week's trial reels and flag the top N.

Manual graduation (`trial_params.graduation_strategy = "MANUAL"`): this module only flags and
alerts; the person graduates in the Instagram app and ticks "Graduated done".
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import frappe
from frappe.utils import get_datetime, now_datetime

GRADUATE = "Graduate"
NOT_SELECTED = "Not selected"
ACTIVE_STATUSES = ("Scheduled", "Publishing")  # a reel still on its way holds the week open


# ---------------------------------------------------------------------------
# Pure
# ---------------------------------------------------------------------------

def _sort_key(row: dict) -> tuple:
	return (
		-float(row.get("shares_per_reach") or 0),
		-float(row.get("shares") or 0),
		-float(row.get("reach") or 0),
		str(row.get("name") or ""),
	)


def rank_week(rows: list[dict], top_n: int) -> list[dict]:
	"""Rank one week's rows by shares_per_reach, tie-break shares then reach.

	Returns copies of the rows sorted best first with ``graduation_rank`` (1-based) and
	``graduation_flag`` (Graduate for the top ``top_n``, Not selected for the rest).
	"""
	top_n = max(int(top_n or 0), 0)
	ranked = []
	for i, row in enumerate(sorted(rows, key=_sort_key), start=1):
		out = dict(row)
		out["graduation_rank"] = i
		out["graduation_flag"] = GRADUATE if i <= top_n else NOT_SELECTED
		ranked.append(out)
	return ranked


def iso_week_key(slot_time) -> tuple[int, int]:
	iso = get_datetime(slot_time).isocalendar()
	return (iso[0], iso[1])


def group_by_week(rows: list[dict]) -> dict[tuple[int, int], list[dict]]:
	weeks: dict[tuple[int, int], list[dict]] = {}
	for row in rows:
		weeks.setdefault(iso_week_key(row["slot_time"]), []).append(row)
	return weeks


def build_alert(week: tuple[int, int], ranked: list[dict]) -> tuple[str, str]:
	subject = f"Trial reels: graduate these ({week[0]}-W{week[1]:02d})"
	lines = []
	for r in ranked:
		if r.get("graduation_flag") != GRADUATE:
			continue
		lines.append(
			f"{r['graduation_rank']}. {r.get('title') or r['name']} - "
			f"{r.get('permalink') or 'no link'} - shares/reach {float(r.get('shares_per_reach') or 0):.2f}%"
		)
	lines.append("")
	lines.append("Graduate these in the Instagram app, then tick Graduated done")
	return subject, "\n".join(lines)


# ---------------------------------------------------------------------------
# Frappe-facing
# ---------------------------------------------------------------------------

def _metric_by_post(names: list[str]) -> dict[str, dict]:
	"""Per post: its 7d Post Results metrics, else the latest pull, else {} (caller falls back)."""
	if not names:
		return {}
	results = frappe.get_all(
		"Post Results",
		filters={"social_post": ["in", names]},
		fields=["social_post", "age_bucket", "shares_per_reach", "shares", "reach", "pulled_at"],
		order_by="pulled_at asc",
		limit_page_length=0,
	)
	chosen: dict[str, dict] = {}
	for r in results:
		cur = chosen.get(r["social_post"])
		if r.get("age_bucket") == "7d" or cur is None or cur.get("age_bucket") != "7d":
			chosen[r["social_post"]] = r  # ascending order: later rows overwrite, 7d is sticky
	return chosen


def run_daily() -> list[str]:
	"""Scheduler entry (09:00). Returns the names of the posts flagged in this run."""
	settings = frappe.get_single("Social Account Settings")
	grad_day = int(settings.get("graduation_day") or 7)
	top_n = int(settings.get("graduation_top_n") or 2)
	now = get_datetime(now_datetime())
	cutoff = now - timedelta(days=grad_day)

	reels = frappe.get_all(
		"Social Post",
		filters={
			"post_type": "Reel",
			"trial_reel": 1,
			"status": ["in", ("Published", *ACTIVE_STATUSES)],
		},
		fields=[
			"name", "title", "slot_time", "status", "published_at", "ig_permalink", "graduation_flag",
			"shares_per_reach", "shares", "reach",
		],
		limit_page_length=0,
	)
	flagged: list[str] = []
	for week, rows in group_by_week(reels).items():
		# Rank only when every trial reel of the week has aged in, so a Wednesday reel is not
		# ranked on its own just because Monday's matured first.
		if any(r["status"] in ACTIVE_STATUSES for r in rows):
			continue
		if any(r["published_at"] is None or get_datetime(r["published_at"]) > cutoff for r in rows):
			continue
		todo = [r for r in rows if not r.get("graduation_flag")]
		if not todo:
			continue
		metrics = _metric_by_post([r["name"] for r in todo])
		candidates = []
		for r in todo:
			m = metrics.get(r["name"]) or r
			candidates.append(
				{
					"name": r["name"],
					"title": r["title"],
					"permalink": r.get("ig_permalink"),
					"shares_per_reach": m.get("shares_per_reach") or 0,
					"shares": m.get("shares") or 0,
					"reach": m.get("reach") or 0,
				}
			)
		ranked = rank_week(candidates, top_n)
		for r in ranked:
			frappe.db.set_value(
				"Social Post",
				r["name"],
				{"graduation_flag": r["graduation_flag"], "graduation_rank": r["graduation_rank"]},
				update_modified=False,
			)
			flagged.append(r["name"])
		frappe.db.commit()
		if any(r["graduation_flag"] == GRADUATE for r in ranked):
			_alert(week, ranked)
	return flagged


def _alert(week, ranked) -> None:
	try:
		from jarz_social.services.alerts import send_alert

		subject, message = build_alert(week, ranked)
		send_alert(subject, message)
	except Exception:
		frappe.log_error(title="Social graduation alert failed")
