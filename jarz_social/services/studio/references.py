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
def validate_competitor(competitor_group, market, status, removed_why) -> None:
	if competitor_group not in ("eg-dessert", "eg-cafe", "oom"):
		frappe.throw("Competitor group must be eg-dessert, eg-cafe or oom.")
	if status not in ("Active", "Removed"):
		frappe.throw("Competitor status must be Active or Removed.")
	if status == "Removed" and blank(removed_why):
		frappe.throw("Removing a competitor needs 'Why removed'.")


# ---------------------------------------------------------------- reference
def remake_rule(competitor_group, market, has_competitor, current=None):
	"""Recomputed on save: ok for an out-of-market competitor, learn for any other competitor,
	learn for an Egyptian reference with no competitor; otherwise the current value stays."""
	if has_competitor:
		return "ok" if competitor_group == OOM_GROUP else "learn"
	if market == "EG":
		return "learn"
	return current or ""


def resolve_status(status, made_count, note_count, previous=None, roles=(), privileged=False) -> str:
	"""The status to store, or a refusal.

	Moves are free in any direction. ``made`` rows force ``Remade`` unless the status is
	``Dropped``; ``Remade`` needs at least one ``made`` row; ``Dropped`` needs a note; creators
	cannot set ``Dropped`` (permission table 7.2).
	"""
	if status not in REFERENCE_STATUSES:
		frappe.throw("Reference status must be one of " + ", ".join(REFERENCE_STATUSES) + ".")
	if made_count and status != "Dropped":
		status = "Remade"
	if status == "Remade" and not made_count:
		frappe.throw("A reference can only be Remade once it has a 'Made as' row.")
	if status == "Dropped":
		if not note_count:
			frappe.throw("Dropping a reference needs a note saying why.")
		if (
			previous != "Dropped"
			and not privileged
			and not set(roles or ()).intersection(STAFF_ROLES)
		):
			frappe.throw("Only the Founder or Marketing Lead can drop a reference.", frappe.PermissionError)
	return status


def validate_ranges(ref) -> None:
	for field, (lo, hi) in RANGES.items():
		v = ref.get(field)
		if blank(v) or v == 0:
			continue
		if not lo <= int(v) <= hi:
			frappe.throw(f"{field} must be between {lo} and {hi}.")


def validate_metrics(raw) -> None:
	"""``metrics_json`` is empty or a JSON object whose values are numbers."""
	if blank(raw):
		return
	try:
		data = json.loads(raw) if isinstance(raw, str) else raw
	except ValueError:
		frappe.throw("Metrics must be valid JSON.")
	if not isinstance(data, dict):
		frappe.throw("Metrics must be a JSON object of numbers.")
	for k, v in data.items():
		if isinstance(v, bool) or not isinstance(v, (int, float)):
			frappe.throw(f"Metric {k} must be a number (allowed names: {', '.join(METRIC_KEYS)}).")


def validate_made_rows(rows) -> None:
	"""Each 'Made as' row names exactly one of a Version or an Asset."""
	for r in rows or []:
		get = r.get if hasattr(r, "get") else (lambda k, r=r: getattr(r, k, None))
		if not exactly_one(get("version"), get("asset")):
			frappe.throw("Each 'Made as' row needs exactly one of Version or Asset.")
