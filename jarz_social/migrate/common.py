"""Small pure helpers shared by every transform (no frappe import: the plan CLI runs without a site)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

try:  # the server has tzdata; a bare Windows python may not
	from zoneinfo import ZoneInfo

	CAIRO = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover
	CAIRO = timezone(timedelta(hours=2))

TEAMS = ("creators", "claude")


@dataclass(frozen=True)
class Ref:
	"""A link to another migrated record, by the old key. The importer swaps it for the document name."""

	doctype: str
	key: str

	def __repr__(self) -> str:
		return f"Ref({self.doctype!r}, {self.key!r})"


def ref(doctype: str, key: Any) -> Ref | None:
	k = text(key)
	return Ref(doctype, k) if k else None


class Problems:
	"""Collects ``{table, legacy_id, code, message}`` entries. Never raises."""

	def __init__(self) -> None:
		self.items: list[dict] = []

	def add(self, table: str, legacy_id: Any, code: str, message: str) -> None:
		self.items.append(
			{"table": table, "legacy_id": None if legacy_id is None else str(legacy_id), "code": code, "message": message}
		)


def text(v: Any) -> str:
	if v is None:
		return ""
	return v.strip() if isinstance(v, str) else str(v)


def blank(v: Any) -> bool:
	return v is None or (isinstance(v, str) and not v.strip())


def nn(v: Any) -> Any:
	"""None for blank text, else the value (so empty Data fields stay unset)."""
	return None if blank(v) else v


def jload(v: Any, default: Any = None) -> Any:
	"""Parse a JSON text column; a bad or empty value gives ``default`` (never raises)."""
	if isinstance(v, (dict, list)):
		return v
	if blank(v):
		return default
	try:
		return json.loads(v)
	except (TypeError, ValueError):
		return default


def jdump(v: Any) -> str:
	return json.dumps(v, ensure_ascii=False, sort_keys=True)


def cint(v: Any, default: int = 0) -> int:
	try:
		return int(float(v))
	except (TypeError, ValueError):
		return default


def num(v: Any) -> float | None:
	try:
		return None if v is None or v == "" else float(v)
	except (TypeError, ValueError):
		return None


# ---------------------------------------------------------------- dates and times (DATA_MODEL 0)

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")


def date_of(v: Any) -> str | None:
	"""``YYYY-MM-DD`` text, or None. A timestamp gives its Cairo date."""
	s = text(v)
	if not s:
		return None
	if _DATE.match(s):
		return s
	dt = cairo_dt(s)
	return dt[:10] if dt else None


def time_of(v: Any) -> str | None:
	"""``HH:MM:SS`` from an old ``HH:MM``; None when blank or not a time."""
	m = _TIME.match(text(v))
	if not m:
		return None
	h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
	if h > 23 or mi > 59:
		return None
	return f"{h:02d}:{mi:02d}:{s:02d}"


def cairo_dt(v: Any) -> str | None:
	"""Old ISO timestamp (UTC ``Z`` / ``+00:00`` / ``+02:00``, or naive local) to naive Cairo ``YYYY-MM-DD HH:MM:SS``."""
	s = text(v)
	if not s:
		return None
	s = s.replace("Z", "+00:00")
	if "T" not in s and " " in s:
		s = s.replace(" ", "T", 1)
	try:
		d = datetime.fromisoformat(s)
	except ValueError:
		return None
	if d.tzinfo is not None:
		d = d.astimezone(CAIRO).replace(tzinfo=None)
	return d.strftime("%Y-%m-%d %H:%M:%S")


def slot(date: Any, time: Any) -> str | None:
	"""A post slot: date + time in Cairo; no time means 12:00 (the old rule, DATA_MODEL 10 'Drift: missing')."""
	d = date_of(date)
	if not d:
		return None
	return f"{d} {time_of(time) or '12:00:00'}"


def stamps(row: dict, created: str = "created", updated: str = "updated") -> dict:
	"""The ``creation`` / ``modified`` of a record from the old timestamps (only when present)."""
	out = {}
	c, u = cairo_dt(row.get(created)), cairo_dt(row.get(updated))
	if c:
		out["creation"] = c
	if u or c:
		out["modified"] = u or c
	return out


# ---------------------------------------------------------------- owners


def owner_split(owner: Any, team: Any, people: Iterable[str]) -> tuple[Ref | None, str | None, str | None]:
	"""Old ``(owner, team)`` to ``(assignee Ref, assignee_team, problem text)``.

	``creators`` / ``claude`` (in either column) go to the team; a known person key is the assignee; an unknown key
	gives no assignee and a problem text.
	"""
	o, t = text(owner), text(team)
	team_out = t if t in TEAMS else None
	if o in TEAMS:
		return None, o, None
	if o and o in set(people):
		return Ref("Studio Person", o), team_out, None
	if o:
		return None, team_out, f"unknown person key {o!r}"
	return None, team_out, None


def clean(d: dict) -> dict:
	"""Drop keys whose value is None (an unset field)."""
	return {k: v for k, v in d.items() if v is not None}


def dedupe(seq: Iterable[Any]) -> list:
	seen, out = set(), []
	for x in seq:
		if x not in seen:
			seen.add(x)
			out.append(x)
	return out
