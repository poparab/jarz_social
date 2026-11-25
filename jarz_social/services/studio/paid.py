"""Paid group rules (DATA_MODEL 8.1, 8.2, 12.5): Studio Round and Studio Ad.

Named ``paid`` (not ``ads``): ``services/studio/ads.py`` is the later package that holds ``match``.
Ad numbers are never stored on Studio Ad; they are read from Social Ad Daily through ``social_ad``.
"""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe.utils import getdate

from jarz_social.services.studio.common import blank

AD_STATES = ("", "Queued", "Testing", "Winner", "One more round", "Off", "In scale")
QUEUED = "Queued"
# A version may have one ad in the queue or running; Off and blank do not count.
ACTIVE_STATES = ("Queued", "Testing", "Winner", "One more round", "In scale")
SCALE_STATES = ("Winner", "In scale")
# Any field whose name looks like a metric must not exist on Studio Ad.
FORBIDDEN_NUMBER_FIELDS = (
	"spend", "cpa", "ctr", "frequency", "hold3", "impressions", "purchases", "purchase_value", "reach", "clicks", "roas",
)


# ---------------------------------------------------------------- round
def round_errors(round_code, launch_date) -> list[str]:
	if blank(round_code):
		return ["A round needs a code."]
	if blank(launch_date):
		return ["A round needs a launch date."]
	return []


def validate_round(round_code, launch_date) -> None:
	for e in round_errors(round_code, launch_date)[:1]:
		frappe.throw(e)


def read_dates(launch_date, d4_offset, d7_offset) -> dict:
	"""Derived, never stored: d4 / d7 = launch date + the rule offsets (``read_d4_offset`` / ``read_d7_offset``
	resolved on the launch date by the caller)."""
	d = getdate(launch_date)
	return {"d4": d + timedelta(days=int(d4_offset)), "d7": d + timedelta(days=int(d7_offset))}


# ---------------------------------------------------------------- ad
def validate_state_value(state) -> None:
	if (state or "") not in AD_STATES:
		frappe.throw("Ad state must be blank, Queued, Testing, Winner, One more round, Off or In scale.")


def validate_version_belongs(piece, version_piece) -> None:
	"""When piece and version are both set, the version must belong to that piece."""
	if not blank(piece) and not blank(version_piece) and piece != version_piece:
		frappe.throw(f"Version belongs to {version_piece}, not to {piece}.")


def state_errors(new_state, round_code, round_launch_date) -> list[str]:
	"""A state other than Queued needs a round and the round a launch date."""
	if (new_state or "") not in AD_STATES:
		return ["Ad state must be blank, Queued, Testing, Winner, One more round, Off or In scale."]
	if new_state and new_state != QUEUED and (blank(round_code) or blank(round_launch_date)):
		return ["An ad needs a round with a date before it gets a state."]
	return []


def state_change(old_state, new_state, round_code, round_launch_date, cbo_on, today, now, queue_rank=None, importing=False) -> dict:
	"""Rules at every state change (12.5). Returns the field updates for the ad.

	A state other than Queued needs a round and the round a launch date; ``queue_rank`` is cleared
	whenever the state is not Queued. Entering ``Winner`` or ``In scale`` from
	another state stamps ``cbo_on`` with today once. ``state_set_at`` is stamped on any change.
	No ordering of states is enforced.
	"""
	old_state, new_state = old_state or "", new_state or ""
	validate_state_value(new_state)
	if not importing and new_state and new_state != QUEUED and (blank(round_code) or blank(round_launch_date)):
		frappe.throw("An ad needs a round with a date before it gets a state.")
	out = {}
	if new_state != QUEUED and not blank(queue_rank):
		out["queue_rank"] = None  # the rank only means something while the ad is queued
	if new_state != old_state:
		out["state_set_at"] = now
		if new_state in SCALE_STATES and old_state not in SCALE_STATES and blank(cbo_on):
			out["cbo_on"] = today
	return out


def queue_errors(state, version, round_code) -> list[str]:
	"""A queued ad is waiting for a round: it needs a version and has no round yet."""
	if (state or "") != QUEUED:
		return []
	out = []
	if blank(version):
		out.append("A queued ad needs a version.")
	if not blank(round_code):
		out.append("A queued ad has no round yet; it gets one when it leaves the queue.")
	return out


def one_active_ad_errors(state, version, other_states) -> list[str]:
	"""One version has at most one ad that is Queued or running (``other_states``: the states of the
	version's other ads)."""
	if blank(version) or (state or "") not in ACTIVE_STATES:
		return []
	if any((o or "") in ACTIVE_STATES for o in other_states or ()):
		return ["This version already has an ad that is queued or running."]
	return []


def forbidden_number_fields(fieldnames) -> list:
	"""Fieldnames that would store ad numbers on Studio Ad (must be empty)."""
	return [f for f in fieldnames if f in FORBIDDEN_NUMBER_FIELDS]


# ---------------------------------------------------------------- the WIN / AGAIN / RETIRE rule (paid-rules.md)
THREE_LINES = 3  # an ad is cut before day 7 at 3 times the line with no purchase (paid-rules.md)
RULE_KEYS = (
	"fast_pass_min_purchases", "fast_pass_max_cpp", "winner_min_purchases", "winner_max_cpp", "again_max_cpp",
	"one_more_max_spend", "cpp_line_30d", "retire_cpp", "retire_min_spend",
)  # fmt: skip

WIN, AGAIN, RETIRE = "WIN", "AGAIN", "RETIRE"


def _egp(value) -> str:
	return f"{int(round(value)):,}"


def verdict_call(state, numbers, d7, today, rules) -> tuple[str | None, str | None, str | None]:
	"""``(call, text, level)`` for one ad. ``call`` is WIN, AGAIN, RETIRE or None; ``text`` and ``level``
	(info, warn, stop) fill the hint; all three None when the rules have nothing to say.

	Order: retire (any running ad) > cut before day 7 > fast pass > day-7 read (test states only). Edges follow
	paid-rules.md: "at least" and "at or under" include the number, "above" and "under" do not.
	"""
	if (state or "") in ("Off", QUEUED) or not numbers:
		return None, None, None
	spend, buys = numbers["spend"], numbers["purchases"]
	cpa = spend / buys if buys else None
	line = f"{buys} purchase{'s' if buys != 1 else ''}" + (f" at {_egp(cpa)} EGP" if cpa else "")
	spend_txt = f"{_egp(spend)} EGP spent"
	if spend >= rules["retire_min_spend"] and (cpa is None or cpa > rules["retire_cpp"]):
		return (
			RETIRE,
			f"RETIRE: {line}, {spend_txt}. Rule: retire above {_egp(rules['retire_cpp'])} EGP a purchase "
			f"over at least {_egp(rules['retire_min_spend'])} EGP.",
			"stop",
		)
	if (state or "") in SCALE_STATES:
		return None, None, None
	before_d7 = d7 is not None and today < d7
	if before_d7 and buys == 0 and spend >= THREE_LINES * rules["cpp_line_30d"]:
		return (
			RETIRE,
			f"RETIRE: {spend_txt} with no purchase. Rule: cut before day 7 at 3 times the line "
			f"({_egp(rules['cpp_line_30d'])} EGP).",
			"stop",
		)
	if buys >= rules["fast_pass_min_purchases"] and cpa <= rules["fast_pass_max_cpp"]:
		return (
			WIN,
			f"WIN: {line}. Fast pass: {int(rules['fast_pass_min_purchases'])} purchases at "
			f"{_egp(rules['fast_pass_max_cpp'])} EGP or less moves it into WIN as a new ad set.",
			"info",
		)
	if before_d7:
		return (
			None,
			f"{line}, {spend_txt}. Day 7 sets the winner: {int(rules['winner_min_purchases'])} purchases at "
			f"{_egp(rules['winner_max_cpp'])} EGP or less.",
			"info",
		)
	if buys >= rules["winner_min_purchases"] and cpa <= rules["winner_max_cpp"]:
		return WIN, f"WIN: {line}. Day-7 winner: {int(rules['winner_min_purchases'])} purchases at {_egp(rules['winner_max_cpp'])} EGP or less.", "info"  # fmt: skip
	if spend < rules["one_more_max_spend"]:
		return (
			AGAIN,
			f"AGAIN: {line}, {spend_txt}. Under {_egp(rules['one_more_max_spend'])} EGP is not tested yet: one more round, never off.",
			"warn",
		)
	if buys >= 1 and cpa <= rules["again_max_cpp"]:
		return (
			AGAIN,
			f"AGAIN: {line}. Not a winner, at or under {_egp(rules['again_max_cpp'])} EGP: one more round.",
			"warn",
		)
	return (
		RETIRE,
		f"RETIRE: {line}, {spend_txt}. Day 7, not a winner and above {_egp(rules['again_max_cpp'])} EGP or no purchase: off.",
		"stop",
	)
