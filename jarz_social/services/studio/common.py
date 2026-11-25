"""Value helpers shared by the Studio rule modules and controllers (blank, dates, null, one-of, refuse)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any


def blank(value: Any) -> bool:
	"""True for None, empty or whitespace-only text (0 and False are not blank)."""
	if value is None:
		return True
	if isinstance(value, str):
		return not value.strip()
	return False


def to_date(value: Any) -> date | None:
	if blank(value):
		return None
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	return date.fromisoformat(str(value)[:10])


def null_if_blank(value: Any):
	"""Unique nullable columns must hold NULL, never an empty string."""
	return None if blank(value) else value


def blank_to_none(value: Any):
	"""Like ``null_if_blank`` for text, but also strips it (legacy_id and other keys)."""
	if value is None:
		return None
	value = str(value).strip()
	return value or None


def exactly_one(*values: Any) -> bool:
	"""True when exactly one of ``values`` is filled in."""
	return sum(1 for v in values if not blank(v)) == 1


def refuse(errors) -> None:
	"""Throw every problem in one message (controllers call this with a rule module's list)."""
	if errors:
		import frappe

		frappe.throw("<br>".join(errors), frappe.ValidationError)
