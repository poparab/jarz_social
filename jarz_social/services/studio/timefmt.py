"""Wire formats for times (API_CONTRACT 1.2): datetimes with the Cairo offset, ISO dates, ``HH:MM`` times.

Frappe stores naive datetimes in the site time zone, which is Africa/Cairo; the offset is added here and
nowhere else.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from datetime import time as dtime

CAIRO = "Africa/Cairo"


def _tz():
	try:
		from zoneinfo import ZoneInfo

		return ZoneInfo(CAIRO)
	except Exception:  # no tz database on this machine: Egypt is +02:00 in winter
		return timezone(timedelta(hours=2))


def cairo_naive(dt: datetime) -> datetime:
	"""An aware datetime in Cairo wall time without the tzinfo (what Frappe stores); a naive one is unchanged."""
	return dt if dt.tzinfo is None else dt.astimezone(_tz()).replace(tzinfo=None)


def parse_dt(value) -> datetime | None:
	"""A datetime, or an ISO string with or without offset, as naive Cairo time."""
	if value in (None, ""):
		return None
	if isinstance(value, datetime):
		return cairo_naive(value)
	if isinstance(value, date):
		return datetime(value.year, value.month, value.day)
	return cairo_naive(datetime.fromisoformat(str(value).strip().replace("Z", "+00:00")))


def iso_dt(value) -> str | None:
	"""``2026-11-25T14:05:00+02:00`` or None."""
	dt = parse_dt(value)
	if dt is None:
		return None
	return dt.replace(microsecond=0, tzinfo=_tz()).isoformat()


def iso_date(value) -> str | None:
	if value in (None, ""):
		return None
	if isinstance(value, datetime):
		return value.date().isoformat()
	if isinstance(value, date):
		return value.isoformat()
	return str(value)[:10]


def hhmm(value) -> str | None:
	"""``09:00`` from a time, a timedelta (what Frappe returns for Time columns) or ``09:00:00`` text."""
	if value in (None, ""):
		return None
	if isinstance(value, timedelta):
		secs = int(value.total_seconds()) % 86400
		return f"{secs // 3600:02d}:{secs % 3600 // 60:02d}"
	if isinstance(value, dtime):
		return f"{value.hour:02d}:{value.minute:02d}"
	text = str(value).strip()
	parts = text.split(":")
	return f"{int(parts[0]):02d}:{int(parts[1]):02d}" if len(parts) >= 2 else text


def now_iso() -> str:
	return iso_dt(datetime.now(_tz()))
