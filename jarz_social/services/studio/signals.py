"""Studio Signal rules (DATA_MODEL 9.6): a warning written by a server job.

The name is ``{signal_date}:{section}:{src}:{signal_key}``, so a job that writes the same signal again
updates the row instead of duplicating it.
"""

from __future__ import annotations

from datetime import date, datetime

SECTIONS = ("paid", "signals", "ai", "budget")
LEVELS = ("action", "warn", "stop", "red", "bad", "info", "ok")
STOP_SIGN_LEVELS = ("stop", "red", "bad", "warn")  # show as stop signs on Today
IDENTITY = ("signal_date", "section", "src", "signal_key")


def _iso(d) -> str:
	if isinstance(d, datetime):
		return d.date().isoformat()
	if isinstance(d, date):
		return d.isoformat()
	return str(d or "").strip()[:10]


def clean(v) -> str:
	return " ".join(str(v or "").split())


def signal_name(signal_date, section, src, key) -> str:
	"""The document name for a signal. Whitespace is collapsed so a re-run builds the same name."""
	return f"{_iso(signal_date)}:{clean(section)}:{clean(src)}:{clean(key)}"


def is_stop_sign(level) -> bool:
	return level in STOP_SIGN_LEVELS


def evaluate(values: dict) -> list[str]:
	errors = []
	if values.get("section") not in SECTIONS:
		errors.append("Section must be one of: " + ", ".join(SECTIONS) + ".")
	if values.get("level") not in LEVELS:
		errors.append("Level must be one of: " + ", ".join(LEVELS) + ".")
	for k, label in (("signal_date", "Date"), ("src", "Source job"), ("signal_key", "Key"), ("text", "Text")):
		if not clean(values.get(k)):
			errors.append(f"{label} is required.")
	return errors


def upsert(values: dict) -> tuple[str, bool]:
	"""Write a signal: update the row with the same name, else insert. Returns (name, created)."""
	import frappe

	name = signal_name(*(values.get(k) for k in IDENTITY))
	if frappe.db.exists("Studio Signal", name):
		doc = frappe.get_doc("Studio Signal", name)
		doc.update({k: v for k, v in values.items() if k not in IDENTITY})
		doc.save()
		return name, False
	doc = frappe.get_doc({**values, "doctype": "Studio Signal"})
	doc.insert()
	return doc.name, True
