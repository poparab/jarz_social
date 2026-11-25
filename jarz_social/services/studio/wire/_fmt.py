"""Small value formatters shared by the serializers."""

from __future__ import annotations

from jarz_social.services.studio.timefmt import hhmm, iso_date, iso_dt


def text_or_none(value):
	"""Blank text is ``null`` on the wire."""
	if value is None:
		return None
	text = str(value).strip()
	return text or None


def money(value):
	"""Integer EGP, or None when unknown."""
	return None if value is None else int(round(float(value)))


def lines(value) -> list[str]:
	"""A one-per-line Small Text field as a list."""
	return [ln.strip() for ln in str(value or "").splitlines() if ln.strip()]
