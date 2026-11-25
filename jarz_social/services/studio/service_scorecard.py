"""``service.scorecard_set``: the measured numbers of a week's scorecard that no server job can read.

The scorecard is filled by the system (DATA_MODEL 9.3). ``jobs/scorecard_fill`` fills what the app can read (ad
numbers, posts, reads, website orders). The rest needs the WooCommerce order attribution, the chat sessions and the
founder's own gate readings, which only Abdelrahman's measurement (Claude's routine, as ``studio-bot``) has:
``tagged_order_share``, ``cost_per_tagged_order``, ``cost_per_new_customer``, ``whatsapp_first_reply_min``, the five gate
Checks, and ``orders`` when ERPNext cannot be read. A person cannot edit these (the controller refuses), so without
this door they stay empty for ever. A week that does not have a card yet gets one, ``Filling``; a ``Reviewed`` week is
never changed. ``gates_held_weeks`` is recomputed from the gates after the write. The nightly job never overwrites
what is written here.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import scorecard as rules
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.errors import StudioValidationError

DOCTYPE = "Studio Scorecard"
NUMBERS = {
	"orders": (int, 0, None),
	"tagged_order_share": (float, 0, 100),
	"cost_per_tagged_order": (float, 0, None),
	"cost_per_new_customer": (float, 0, None),
	"whatsapp_first_reply_min": (float, 0, None),
}
GATES = ("gate_pixel", "gate_holdout", "gate_new_customer_cost", "gate_frequency", "gate_whatsapp")
ALLOWED = tuple(NUMBERS) + GATES


def clean(values) -> dict:
	"""The validated ``{field: value}``; a number sent as null clears it. Unknown fields and bad numbers are refused."""
	if not isinstance(values, dict) or not values:
		raise StudioValidationError("values is needed: the numbers to set for the week.", field="values")
	unknown = sorted(set(values) - set(ALLOWED))
	if unknown:
		raise StudioValidationError("These cannot be set here: " + ", ".join(unknown) + ".", field="values")
	out = {}
	for key, value in values.items():
		if key in GATES:
			if not isinstance(value, (bool, int)) or isinstance(value, int) and value not in (0, 1):
				raise StudioValidationError(f"{key} is true or false.", field=key)
			out[key] = 1 if value else 0
			continue
		kind, low, high = NUMBERS[key]
		if value is None or (isinstance(value, str) and blank(value)):
			out[key] = None
			continue
		try:
			number = kind(float(value)) if kind is int else float(value)
		except (TypeError, ValueError):
			raise StudioValidationError(f"{key} must be a number.", field=key) from None
		if isinstance(value, float) and kind is int and value != number:
			raise StudioValidationError(f"{key} must be a whole number.", field=key)
		if number < low or (high is not None and number > high):
			raise StudioValidationError(f"{key} must be between {low} and {high if high is not None else 'any size'}.", field=key)
		out[key] = number
	return out


def scorecard_set(week_start, values) -> dict:
	"""Write the measured numbers of ``week_start`` (a Sunday) and return the scorecard as ``results.scorecard`` does."""
	from jarz_social.services.studio import results
	from jarz_social.services.studio.jobs import scorecard_fill

	day = to_date(week_start)
	if day is None:
		raise StudioValidationError("week_start is needed.", field="week_start")
	problem = rules.check_week(day)
	if problem:
		raise StudioValidationError(problem, field="week_start")
	numbers = clean(values)
	rows = frappe.get_all(DOCTYPE, filters={"week_start": day.isoformat()}, fields=["name", "status"], limit_page_length=1)
	if rows and rows[0].get("status") == "Reviewed":
		raise StudioValidationError("That week is already reviewed. Add a line of your own instead.", field="week_start")
	if rows:
		doc = frappe.get_doc(DOCTYPE, rows[0]["name"])
	else:
		doc = frappe.get_doc({"doctype": DOCTYPE, "week_start": day, "week_end": rules.week_end_for(day), "status": "Filling"})
	for key, value in numbers.items():
		doc.set(key, value)
	if any(k in numbers for k in GATES):
		previous = [
			dict(r)
			for r in frappe.get_all(
				DOCTYPE,
				filters={"week_start": ["<", day.isoformat()]},
				fields=["week_start", *GATES],
				order_by="week_start desc",
				limit_page_length=12,
			)
		]
		held = rules.gates_all_held({g: doc.get(g) for g in GATES})
		doc.set("gates_held_weeks", scorecard_fill.held_weeks(held, day, previous))
	doc.insert(ignore_permissions=True) if doc.is_new() else doc.save(ignore_permissions=True)
	return results.scorecard(day)
