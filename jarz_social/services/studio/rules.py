"""Studio Rule: dated values (section 3.3).

``get_rule`` resolves one key: among non-archived dated rows with ``valid_from <= on`` the newest
``valid_from`` wins; with none, the rule's ``default_value``.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import frappe

from jarz_social.services.studio import actor
from jarz_social.services.studio.common import to_date

SEED_FILE = Path(__file__).resolve().parents[2].joinpath("jarz_studio", "seed", "rules.json")
# Units whose values are whole numbers; everything else (EGP, %, x ...) is a float.
INT_UNITS = {"ads", "purchases", "days", "hours", "hour", "weekday", "points"}
BOOL_UNITS = {"0/1"}

_fallback_cache: dict = {}
_TABLE = "*"  # cache key of the whole rule table, once ``preload`` has read it


def today_cairo() -> date:
	try:
		from zoneinfo import ZoneInfo

		return datetime.now(ZoneInfo("Africa/Cairo")).date()
	except Exception:
		return date.fromisoformat(str(frappe.utils.nowdate())[:10])


def typed(value, unit):
	"""Return ``value`` typed by the rule's unit: int for counts and days, bool for 0/1, else float."""
	if value is None:
		return None
	u = (unit or "").strip()
	if u in BOOL_UNITS:
		return bool(float(value))
	if u in INT_UNITS:
		return int(round(float(value)))
	return float(value)


def coerce_number(value) -> float:
	"""A rule value must be numeric; raise ValueError otherwise (bool and blanks are refused)."""
	if isinstance(value, bool) or value is None or (isinstance(value, str) and not value.strip()):
		raise ValueError("A rule value must be a number.")
	try:
		return float(value)
	except (TypeError, ValueError):
		raise ValueError("A rule value must be a number.") from None


def resolve_value(default_value, rows, on):
	"""Pure resolution rule. ``rows``: dicts with valid_from, value, archived."""
	on = to_date(on)
	best = None
	for r in rows or ():
		if r.get("archived"):
			continue
		vf = to_date(r.get("valid_from"))
		if vf is None or vf > on:
			continue
		if best is None or vf > best[0]:
			best = (vf, r.get("value"))
	return best[1] if best else default_value


def _cache() -> dict:
	local = getattr(frappe, "local", None)
	if local is None:
		return _fallback_cache
	c = getattr(local, "studio_rule_cache", None)
	if c is None:
		c = {}
		try:
			local.studio_rule_cache = c
		except Exception:
			return _fallback_cache
	return c


def clear_cache() -> None:
	_fallback_cache.clear()
	local = getattr(frappe, "local", None)
	if local is not None:
		try:
			local.studio_rule_cache = {}
		except Exception:
			pass


def get_rule(key: str, on_date=None):
	"""The value of rule ``key`` on ``on_date`` (default today in Cairo), typed by the rule's unit."""
	on = to_date(on_date) or today_cairo()
	cache = _cache()
	ck = (key, on.isoformat())
	if ck in cache:
		return cache[ck]
	if _from_table(cache, key, on):
		return cache[ck]
	rule = frappe.db.get_value("Studio Rule", key, ["default_value", "unit"], as_dict=True)
	if not rule:
		frappe.throw(f"Unknown rule {key}: add it to the Studio rules first.", frappe.ValidationError)
	rows = frappe.get_all(
		"Studio Rule Value",
		filters={"parent": key, "parenttype": "Studio Rule", "archived": 0},
		fields=["valid_from", "value", "archived"],
		parent_doctype="Studio Rule",
		order_by="valid_from desc",
	)
	out = typed(resolve_value(rule.get("default_value"), rows, on), rule.get("unit"))
	cache[ck] = out
	return out


def get_many(keys, on_date=None) -> dict:
	"""``{key: value}`` for several rules in TWO queries (heads, then dated values), filling the same per-request
	cache ``get_rule`` uses. A key that is not a rule raises like ``get_rule``."""
	on = to_date(on_date) or today_cairo()
	cache = _cache()
	need = [k for k in dict.fromkeys(keys) if (k, on.isoformat()) not in cache and not _from_table(cache, k, on)]
	if need:
		heads = {
			r["name"]: r
			for r in frappe.get_all("Studio Rule", filters={"name": ["in", need]}, fields=["name", "default_value", "unit"], limit_page_length=0)
		}
		missing = [k for k in need if k not in heads]
		if missing:
			frappe.throw(f"Unknown rule {', '.join(missing)}: add it to the Studio rules first.", frappe.ValidationError)
		values = frappe.get_all(
			"Studio Rule Value",
			filters={"parent": ["in", need], "parenttype": "Studio Rule", "archived": 0},
			fields=["parent", "valid_from", "value", "archived"],
			parent_doctype="Studio Rule",
			order_by="valid_from desc",
			limit_page_length=0,
		)
		for k in need:
			mine = [v for v in values if v["parent"] == k]
			cache[(k, on.isoformat())] = typed(resolve_value(heads[k].get("default_value"), mine, on), heads[k].get("unit"))
	return {k: cache[(k, on.isoformat())] for k in keys}


def preload() -> None:
	"""Read the whole rule table (heads, then dated values: TWO queries) into the per-request cache, once. Every
	``get_rule`` / ``get_many`` after it, for any day, is answered from memory. The read endpoints that touch many
	rules call it first; a caller that reads one rule keeps the single-rule path."""
	cache = _cache()
	if _TABLE in cache:
		return
	heads = frappe.get_all("Studio Rule", fields=["name", "default_value", "unit"], limit_page_length=0)
	values = frappe.get_all(
		"Studio Rule Value",
		filters={"parenttype": "Studio Rule", "archived": 0},
		fields=["parent", "valid_from", "value", "archived"],
		parent_doctype="Studio Rule",
		order_by="valid_from desc",
		limit_page_length=0,
	)
	by_rule: dict[str, list] = {}
	for v in values:
		by_rule.setdefault(v["parent"], []).append(v)
	cache[_TABLE] = {h["name"]: (h.get("default_value"), h.get("unit"), by_rule.get(h["name"], [])) for h in heads}


def _from_table(cache, key, on):
	"""Rule ``key`` on day ``on`` from the preloaded table into the cache; False when there is no table or no such rule."""
	table = cache.get(_TABLE)
	if table is None or key not in table:
		return False
	default, unit, rows = table[key]
	cache[(key, on.isoformat())] = typed(resolve_value(default, rows, on), unit)
	return True


def set_rule(key: str, value, valid_from, note: str = ""):
	"""Append a dated value to rule ``key``. Founder, or the Studio Service for a current-or-later date.

	The controller refuses a duplicate date, and refuses a date older than the newest one unless the
	user is the Founder.
	"""
	actor.assert_role("Studio Founder", "Studio Service")
	try:
		number = coerce_number(value)
	except ValueError as e:
		frappe.throw(str(e), frappe.ValidationError)
	vf = to_date(valid_from)
	if vf is None:
		frappe.throw("A new rule value needs a 'valid from' date.", frappe.ValidationError)
	doc = frappe.get_doc("Studio Rule", key)
	doc.append("dated_values", {"valid_from": vf, "value": number, "note": note or "", "archived": 0})
	doc.save(ignore_permissions=True)
	clear_cache()
	return get_rule(key, vf)


def _norm(v):
	if v in (None, ""):
		return None
	if isinstance(v, (date, datetime)):
		return to_date(v).isoformat()
	if isinstance(v, bool):
		return int(v)
	try:
		return float(v)
	except (TypeError, ValueError):
		return str(v).strip()


def check_rule_rows(rows, old_rows, is_founder: bool) -> list[str]:
	"""Refusals for a rule save. ``rows`` / ``old_rows``: dicts with name, valid_from, value, note, archived.

	``old_rows`` is the saved state (empty for a new rule).
	"""
	out = []
	old = {r["name"]: r for r in (old_rows or ()) if r.get("name")}
	new_names = {r.get("name") for r in rows or () if r.get("name")}
	if any(n not in new_names for n in old):
		out.append("A dated value is never deleted: archive it instead.")
	seen = set()
	for r in rows or ():
		try:
			coerce_number(r.get("value"))
		except ValueError:
			out.append("A rule value must be a number.")
		vf = to_date(r.get("valid_from"))
		if vf is None:
			out.append("Every dated value needs a 'valid from' date.")
			continue
		if not r.get("archived"):
			if vf in seen:
				out.append(f"Two active values share the date {vf.isoformat()}.")
			seen.add(vf)
	if is_founder:
		return out
	newest = max(
		(to_date(r.get("valid_from")) for r in old.values() if not r.get("archived") and r.get("valid_from")),
		default=None,
	)
	for r in rows or ():
		prev = old.get(r.get("name")) if r.get("name") else None
		vf = to_date(r.get("valid_from"))
		if prev is not None:
			if any(_norm(prev.get(f)) != _norm(r.get(f)) for f in ("valid_from", "value", "note", "archived")):
				out.append("Only the Founder can edit or archive an existing dated value; add a new one instead.")
				break
		elif newest and vf and not r.get("archived") and vf < newest:
			out.append(f"A value dated before the newest one ({newest.isoformat()}) can be added only by the Founder.")
			break
	return out


# ---- seed ------------------------------------------------------------------------------------


def load_seed() -> list[dict]:
	return json.loads(SEED_FILE.read_text(encoding="utf-8"))


def seed_rules() -> dict:
	"""Idempotent: create each missing Studio Rule from rules.json; never touches an existing one."""
	created, existing = [], []
	for r in load_seed():
		if frappe.db.exists("Studio Rule", r["rule_key"]):
			existing.append(r["rule_key"])
			continue
		doc = frappe.get_doc(
			{
				"doctype": "Studio Rule",
				"rule_key": r["rule_key"],
				"unit": r["unit"],
				"meaning": r["meaning"],
				"default_value": r["default_value"],
				"source": r.get("source") or "",
			}
		)
		doc.insert(ignore_permissions=True)
		created.append(r["rule_key"])
	return {"created": created, "existing": existing}
