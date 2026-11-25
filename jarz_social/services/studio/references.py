"""References group rules (DATA_MODEL 7.1, 7.2, 12.6): competitor and reference validation."""

from __future__ import annotations

import json

import frappe

from jarz_social.services.studio.common import blank, exactly_one

REFERENCE_STATUSES = ("New", "Shortlisted", "For a shoot", "Remade", "Dropped")
OOM_GROUP = "oom"
# Intake upserts (references.upsert, a later package) never overwrite these.
PROTECTED_ON_UPSERT = ("status", "notes", "made", "added_by", "locked")
METRIC_KEYS = ("copies", "days", "engagement", "lift", "likes", "rank", "reach", "survivor", "usual", "views")
RANGES = {"format_no": (1, 14), "hook_no": (1, 12), "aware": (1, 5)}
CREATOR_FORBIDDEN_STATUS = "Dropped"
STAFF_ROLES = ("Studio Founder", "Studio Marketing Lead", "Studio Service", "System Manager")


# ---------------------------------------------------------------- competitor
def competitor_errors(competitor_group, market, status, removed_why, importing: bool = False) -> list[str]:
	if competitor_group not in ("eg-dessert", "eg-cafe", "oom"):
		return ["Competitor group must be eg-dessert, eg-cafe or oom."]
	if status not in ("Active", "Removed"):
		return ["Competitor status must be Active or Removed."]
	if status == "Removed" and blank(removed_why) and not importing:  # a required reason: not under import
		return ["Removing a competitor needs 'Why removed'."]
	return []


def validate_competitor(competitor_group, market, status, removed_why, importing: bool = False) -> None:
	for e in competitor_errors(competitor_group, market, status, removed_why, importing)[:1]:
		frappe.throw(e)


# ---------------------------------------------------------------- reference
def remake_rule(competitor_group, market, has_competitor, current=None):
	"""Recomputed on save: ok for an out-of-market competitor, learn for any other competitor,
	learn for an Egyptian reference with no competitor; otherwise the current value stays."""
	if has_competitor:
		return "ok" if competitor_group == OOM_GROUP else "learn"
	if market == "EG":
		return "learn"
	return current or ""


def status_check(status, made_count, note_count, previous=None, roles=(), privileged=False, importing=False):
	"""``(status to store, [(message, is_permission)])``. Under import a Dropped reference needs no note (a required
	note) and no role (who); the status value and the Remade-needs-a-made-row rule stay."""
	errors = []
	if status not in REFERENCE_STATUSES:
		return status, [("Reference status must be one of " + ", ".join(REFERENCE_STATUSES) + ".", False)]
	if made_count and status != "Dropped":
		status = "Remade"
	if status == "Remade" and not made_count and not importing:  # the old status is history; its made-as rows may be gone
		errors.append(("A reference can only be Remade once it has a 'Made as' row.", False))
	if status == "Dropped" and not importing:
		if not note_count:
			errors.append(("Dropping a reference needs a note saying why.", False))
		elif previous != "Dropped" and not privileged and not set(roles or ()).intersection(STAFF_ROLES):
			errors.append(("Only the Founder or Marketing Lead can drop a reference.", True))
	return status, errors


def resolve_status(status, made_count, note_count, previous=None, roles=(), privileged=False, importing=False) -> str:
	"""The status to store, or a refusal.

	Moves are free in any direction. ``made`` rows force ``Remade`` unless the status is
	``Dropped``; ``Remade`` needs at least one ``made`` row; ``Dropped`` needs a note; creators
	cannot set ``Dropped`` (permission table 7.2).
	"""
	status, errors = status_check(status, made_count, note_count, previous, roles, privileged, importing)
	for msg, is_permission in errors[:1]:
		if is_permission:
			frappe.throw(msg, frappe.PermissionError)
		frappe.throw(msg)
	return status


def ranges_errors(ref) -> list[str]:
	out = []
	for field, (lo, hi) in RANGES.items():
		v = ref.get(field)
		if blank(v) or v == 0:
			continue
		if not lo <= int(v) <= hi:
			out.append(f"{field} must be between {lo} and {hi}.")
	return out


def validate_ranges(ref) -> None:
	for e in ranges_errors(ref)[:1]:
		frappe.throw(e)


def metrics_errors(raw) -> list[str]:
	"""``metrics_json`` is empty or a JSON object whose values are numbers."""
	if blank(raw):
		return []
	try:
		data = json.loads(raw) if isinstance(raw, str) else raw
	except ValueError:
		return ["Metrics must be valid JSON."]
	if not isinstance(data, dict):
		return ["Metrics must be a JSON object of numbers."]
	for k, v in data.items():
		if isinstance(v, bool) or not isinstance(v, (int, float)):
			return [f"Metric {k} must be a number (allowed names: {', '.join(METRIC_KEYS)})."]
	return []


def validate_metrics(raw) -> None:
	for e in metrics_errors(raw)[:1]:
		frappe.throw(e)


def made_rows_errors(rows) -> list[str]:
	"""Each 'Made as' row names exactly one of a Version or an Asset."""
	for r in rows or []:
		get = r.get if hasattr(r, "get") else (lambda k, r=r: getattr(r, k, None))
		if not exactly_one(get("version"), get("asset")):
			return ["Each 'Made as' row needs exactly one of Version or Asset."]
	return []


def validate_made_rows(rows) -> None:
	for e in made_rows_errors(rows)[:1]:
		frappe.throw(e)
