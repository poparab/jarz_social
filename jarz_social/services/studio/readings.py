"""Studio Creative Reading rules (section 4.9): one current reading per file, a new reading replaces it."""

from __future__ import annotations

import json
from typing import Any, Mapping

import frappe

from jarz_social.services.studio.ratings import target_errors, target_of
from jarz_social.services.studio.common import blank

READING = "Studio Creative Reading"
# fieldname -> what each list item must be
JSON_FIELDS = {"prices_json": "number", "claims_json": "string", "date_words_json": "string"}


def reading_name(version: str | None, asset: str | None) -> str:
	t = target_of(version, asset)
	if t is None:
		raise ValueError("a reading has exactly one target")
	return f"{t[1]}::read"


def json_list_errors(field: str, raw: Any) -> list[str]:
	"""Empty is fine; otherwise a JSON list of numbers (prices) or strings (claims, date words)."""
	if blank(raw):
		return []
	try:
		data = json.loads(raw) if isinstance(raw, str) else raw
	except ValueError:
		return [f"{field} is not valid JSON."]
	want = JSON_FIELDS[field]
	if not isinstance(data, list):
		return [f"{field} must be a list."]
	for item in data:
		if want == "number" and (isinstance(item, bool) or not isinstance(item, (int, float))):
			return [f"{field} must be a list of numbers."]
		if want == "string" and not isinstance(item, str):
			return [f"{field} must be a list of text."]
	return []


def reading_errors(doc: Mapping[str, Any]) -> list[str]:
	out = target_errors(doc.get("version"), doc.get("asset"))
	for f in JSON_FIELDS:
		out += json_list_errors(f, doc.get(f))
	if (doc.get("label") or "") not in ("", "old", "new"):
		out.append("The jar label is old or new.")
	return out


def save_reading(field: str, target: str, values: dict[str, Any]) -> str:
	"""Write the reading of a target: a new reading overwrites the existing row (history is track_changes)."""
	version, asset = (target, None) if field == "version" else (None, target)
	name = reading_name(version, asset)
	if frappe.db.exists(READING, name):
		doc = frappe.get_doc(READING, name)
		doc.update(values)
		doc.save()
	else:
		doc = frappe.get_doc({"doctype": READING, field: target, **values})
		doc.insert()
	return doc.name


def hold3_from_skip_rate(skip_rate) -> float | None:
	"""The 3-second hold (a percentage, 1 decimal) = ``100 - reels_skip_rate``; None when the API gave no skip rate.

	Source: the live system, ``scripts/ig-publish/ig_trial.py`` (``METRICS`` asks for ``reels_skip_rate``; the 72-hour
	read is filed with ``hold3 = round(100 - reels_skip_rate, 1)``). This is the only place the definition lives."""
	if skip_rate in (None, ""):
		return None
	try:
		return round(100 - float(skip_rate), 1)
	except (TypeError, ValueError):
		return None
