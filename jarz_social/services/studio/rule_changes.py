"""Rule values changed in the last days, for the Founder's and the Lead's Today (the old ``checks.py`` info line for a
rule row added in the last 7 days).

What the site really keeps: ``Studio Rule`` tracks changes, so every save that adds a dated value leaves a core
``Version`` row (``data.added`` holds the new ``dated_values`` row). The old value is the value that was in force the
day before the new one starts: the newest earlier non-archived row, else the rule's default. Values are only added or
archived, never edited in place (``rules.check_rule_rows``), so ``added`` is the whole story. The lines are worded by
``today_rules`` at read time (``words`` ``today.rule_*``), so they come out in the reader's language.

Two queries when nothing changed (one when there is no change at all), four when something did.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.common import to_date
from jarz_social.services.studio.load import get_all
from jarz_social.services.studio.lookups import bulk

DAYS = 7
TABLE = "dated_values"


def _added(raw) -> list[dict]:
	"""The dated rows a Version says were added to a rule."""
	try:
		data = json.loads(raw or "{}")
	except ValueError:
		return []
	rows = []
	for entry in data.get("added") or []:
		if len(entry) >= 2 and entry[0] == TABLE and isinstance(entry[1], dict):
			rows.append(entry[1])
	return rows


def recent(now: datetime, days: int = DAYS) -> list[dict]:
	"""``[{"rule", "unit", "old", "new", "valid_from", "at", "by"}]``, newest change first."""
	versions = get_all(
		"Version",
		filters={"ref_doctype": "Studio Rule", "creation": [">=", now - timedelta(days=days)]},
		fields=["docname", "creation", "owner", "data"],
		order_by="creation desc",
	)
	found = [(v, row) for v in versions for row in _added(v.get("data")) if not row.get("archived")]
	if not found:
		return []
	names = sorted({v["docname"] for v, _ in found})
	heads = bulk("Studio Rule", names, ["rule_key", "unit", "default_value"])
	values = get_all(
		"Studio Rule Value",
		filters={"parent": ["in", names], "parenttype": "Studio Rule", "archived": 0},
		fields=["parent", "valid_from", "value"],
		parent_doctype="Studio Rule",
	)
	out = []
	for v, row in found:
		head = heads.get(v["docname"])
		start = to_date(row.get("valid_from"))
		if head is None or start is None:
			continue
		earlier = [r for r in values if r["parent"] == v["docname"] and to_date(r.get("valid_from")) < start]
		old = rule_service.resolve_value(head.get("default_value"), earlier, start - timedelta(days=1))
		new = row.get("value")
		if _number(old) == _number(new):
			continue
		out.append(
			{
				"rule": head.get("rule_key") or v["docname"],
				"unit": (head.get("unit") or "").strip(),
				"old": _number(old),
				"new": _number(new),
				"valid_from": start,
				"at": v.get("creation"),
				"by": v.get("owner"),
			}
		)
	return out


def _number(value) -> float:
	try:
		return float(value)
	except (TypeError, ValueError):
		return 0.0


def label(key: str) -> str:
	"""A rule's key as a label: ``test_round_weekday`` is ``Test round weekday`` (the rule's name in the table)."""
	text = str(key or "").replace("_", " ").strip()
	return text[:1].upper() + text[1:]


def amount(value: float, unit: str) -> str:
	"""``5``, ``2.5`` or ``500 EGP``: whole numbers without a decimal, the unit after it."""
	text = f"{value:g}"
	return f"{text} {unit}" if unit else text


def day_of(value) -> date:
	return to_date(value)
