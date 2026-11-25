"""Rule and RuleValue (API_CONTRACT 2.13). DB: Studio Rule + child ``dated_values`` (wire: ``values``)."""

from __future__ import annotations

from jarz_social.services.studio.common import to_date
from jarz_social.services.studio.wire._fmt import iso_date, text_or_none
from jarz_social.services.studio.wire.actions import actions_for


def current(default_value, dated_rows, on):
	"""``(value, value_since)``: the newest non-archived row dated on or before ``on``, else the default."""
	on = to_date(on)
	best = None
	for r in dated_rows or ():
		if r.get("archived"):
			continue
		vf = to_date(r.get("valid_from"))
		if vf is None or vf > on:
			continue
		if best is None or vf > best[0]:
			best = (vf, r.get("value"))
	if best is None:
		return float(default_value or 0), None
	return float(best[1] or 0), best[0].isoformat()


def rule_value(row) -> dict:
	return {
		"valid_from": iso_date(row.get("valid_from")),
		"value": float(row.get("value") or 0),
		"note": text_or_none(row.get("note")),
		"archived": bool(row.get("archived")),
	}


def rule(row, dated_rows, on, roles=()) -> dict:
	value, since = current(row.get("default_value"), dated_rows, on)
	ordered = sorted(dated_rows or (), key=lambda r: str(iso_date(r.get("valid_from"))), reverse=True)
	return {
		"key": row.get("rule_key") or row.get("name"),
		"unit": text_or_none(row.get("unit")),
		"meaning": row.get("meaning") or "",
		"default_value": float(row.get("default_value") or 0),
		"value": value,
		"value_since": since,
		"source": text_or_none(row.get("source")),
		"values": [rule_value(r) for r in ordered],
		"actions": actions_for("Rule", roles, row),
	}
