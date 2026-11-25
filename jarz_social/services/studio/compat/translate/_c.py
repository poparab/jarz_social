"""Small helpers every translator uses."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

try:
	from zoneinfo import ZoneInfo

	_CAIRO = ZoneInfo("Africa/Cairo")
except Exception:  # no tz database: Egypt winter time
	_CAIRO = timezone(timedelta(hours=2))


def key_of(v):
	"""A link value: a name, or a migration ``Ref`` (its ``key`` is the old id)."""
	return getattr(v, "key", v) if v not in (None, "") else None


def nz(v) -> str:
	"""The old API used empty text, not null, for most text columns."""
	return "" if v is None else str(v)


def num(v):
	return v if v is not None else None


def as_dt(v) -> datetime | None:
	if v in (None, ""):
		return None
	if isinstance(v, datetime):
		return v
	if isinstance(v, date):
		return datetime(v.year, v.month, v.day)
	s = str(v).strip().replace("Z", "+00:00").replace(" ", "T", 1)
	try:
		d = datetime.fromisoformat(s)
	except ValueError:
		return None
	return d.astimezone(_CAIRO).replace(tzinfo=None) if d.tzinfo else d


def utc(v) -> str:
	"""``2026-11-08T16:03:24+00:00`` from a Cairo wall-time value (the old API stamped UTC)."""
	d = as_dt(v)
	if d is None:
		return ""
	return d.replace(tzinfo=_CAIRO).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def cairo_iso(v) -> str:
	"""``2026-11-10T19:32:29+02:00``: how the old API stored the time a post went out (the script sent the offset)."""
	d = as_dt(v)
	if d is None:
		return ""
	return d.replace(tzinfo=_CAIRO).isoformat(timespec="seconds")


def utc_z(v) -> str:
	"""``2026-11-24T01:13:59Z``: how library items stamped ``created``."""
	return utc(v).replace("+00:00", "Z")


def old_int(v):
	"""Old integer ids were stored as text by the importer."""
	return int(v) if v is not None and str(v).isdigit() else v


def day(v) -> str:
	d = as_dt(v)
	return d.date().isoformat() if d else ""


def hhmm(v) -> str:
	if v in (None, ""):
		return ""
	if isinstance(v, timedelta):
		s = int(v.total_seconds())
		return f"{s // 3600:02d}:{s % 3600 // 60:02d}"
	if hasattr(v, "hour"):
		return f"{v.hour:02d}:{v.minute:02d}"
	return str(v)[:5]


def clock(v):
	"""The reverse: ``HH:MM`` for a Time column from old text."""
	return hhmm(v) or None


class IdentityIds:
	"""Every name is its own old id (a migration ``Ref`` already holds the old id)."""

	def old(self, doctype, name):
		return key_of(name)


class Ctx:
	"""What a translator needs besides the row: old-id lookups and person names. All pieces optional."""

	def __init__(self, ids=None, people=None, **extra):
		self.ids = ids or IdentityIds()
		self.people = people or {}  # person key -> full name
		self.__dict__.update(extra)

	def old(self, doctype, name):
		return self.ids.old(doctype, name)

	def owner(self, assignee, team):
		"""Old ``(owner, ownerName, team)``: a person key or the team name sits in ``owner``."""
		a, t = key_of(assignee), team or ""
		owner = a or t or ""
		name = self.people.get(a) if a else {"creators": "Creators", "claude": "Claude"}.get(t, "")
		return owner, name or "", t
