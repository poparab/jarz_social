"""Studio Scorecard rules (DATA_MODEL 9.3). Pure functions, called from the controller.

The nightly build (``build(week)``, a later package) will live in this module too.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from jarz_social.services.studio.actor import is_founder, is_service
from jarz_social.services.studio.common import to_date

SUNDAY = 6  # datetime.weekday(): Monday 0 ... Sunday 6
STATUSES = ("Filling", "Ready", "Reviewed")

# Filled by the system (orders, ads, posts): a person never edits them, a person adds a line instead.
SYSTEM_FIELDS = (
	"week_end",
	"orders",
	"tagged_order_share",
	"ad_spend",
	"ad_purchases",
	"cost_per_purchase",
	"cpm",
	"cost_per_tagged_order",
	"cost_per_new_customer",
	"frequency_max",
	"new_creatives",
	"young_ad_spend_share",
	"hold3_avg",
	"watch_avg_s",
	"gate_pixel",
	"gate_holdout",
	"gate_new_customer_cost",
	"gate_frequency",
	"gate_whatsapp",
	"gates_held_weeks",
	"pieces_posted",
)
# Entered by a person.
PERSON_FIELDS = (
	"whatsapp_first_reply_min",
	"lines",
	"status",
	"review_notes",
	"actions_agreed",
	"reviewed_by",
	"reviewed_at",
)
# A Studio Creator edits only the hand-added lines.
CREATOR_FIELDS = ("lines",)


def is_sunday(week_start) -> bool:
	d = to_date(week_start)
	return d is not None and d.weekday() == SUNDAY


def week_end_for(week_start) -> date:
	return to_date(week_start) + timedelta(days=6)


def name_for(week_start) -> str:
	"""The document name the naming rule SC-{week_start} produces."""
	return f"SC-{to_date(week_start).isoformat()}"


def check_week(week_start) -> str | None:
	if to_date(week_start) is None:
		return "A scorecard needs the week start."
	if not is_sunday(week_start):
		return "The week must start on a Sunday."
	return None


def disallowed_changes(changed, roles) -> list[str]:
	"""Fields in ``changed`` that an actor with ``roles`` may not edit.

	Service and System Manager write the system numbers. A Founder or Marketing Lead edits the
	person fields only; a Creator only the hand-added lines; anyone else nothing.
	"""
	changed = set(changed or ())
	if is_service(roles):
		return []
	have = set(roles or ())
	if is_founder(roles) or "Studio Marketing Lead" in have:
		allowed = set(PERSON_FIELDS)
	elif "Studio Creator" in have:
		allowed = set(CREATOR_FIELDS)
	else:
		allowed = set()
	return sorted(changed - allowed)


def check_review(values: dict) -> list[str]:
	errors = []
	if values.get("status") not in STATUSES:
		errors.append("Unknown scorecard status.")
	if values.get("status") == "Reviewed" and not values.get("reviewed_by"):
		errors.append("Reviewed needs the person who reviewed it.")
	return errors


def check_review_actor(old_status, new_status, roles) -> str | None:
	"""Only the Founder or Marketing Lead moves a scorecard to Reviewed (12.6)."""
	if new_status == "Reviewed" and old_status != "Reviewed":
		have = set(roles or ())
		if not (is_founder(roles) or "Studio Marketing Lead" in have):
			return "Only the founder or the marketing lead can mark a scorecard Reviewed."
	return None


def line_violations(before, after, roles) -> list[str]:
	"""A person never adds, edits or removes a system line; only the service does."""
	if is_service(roles):
		return []

	def sig(rows):
		return sorted(
			(str(r.get("label") or ""), str(r.get("value") or ""), str(r.get("added_by") or ""))
			for r in rows or []
			if r.get("source") == "system"
		)

	if sig(before) != sig(after):
		return ["System lines are filled by the system; add a line of your own instead."]
	return []


def gates_all_held(values: dict) -> bool:
	"""True when all five gate Checks are set (input of gates_held_weeks, section 10)."""
	return all(
		values.get(k)
		for k in ("gate_pixel", "gate_holdout", "gate_new_customer_cost", "gate_frequency", "gate_whatsapp")
	)
