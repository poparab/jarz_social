"""Studio Requirement: which piece data is required, from which stage (founder decision, 19 Dec 2026).

A requirement row says: from stage S on, a piece (of this format, of this use; blank = all) must have field F. ``Block``
refuses the move into S (and an edit that empties F once the piece is at S or later); ``Warn`` only shows on Today (the daily
completeness check). A row applies to its stage AND every later stage. Rows are dated (``valid_from``), never deleted
(``archived``), like the Studio Rule values.

Pure: the functions take plain dicts and rows. ``load_rows`` is the loader (one read per request, cached like
``rules.preload``); it is the only part that touches the site.

Fields (``FIELDS``) and what each one means:

* ``persona``, ``situation``, ``layer``: the label is set (not blank).
* ``level``: the awareness level is set (1 to 5; 0 or blank is not set).
* ``flavours``: at least one flavour row. A piece with ``no_flavour`` never needs it.
* ``title_ar``: the Arabic title is not blank.
* ``script``: the piece has a script opening or at least one script line (``gate.has_script``).
* ``caption``: a live post of the piece (the post the gate reads) has a caption, or, for a Paid only piece with no
  organic post, the ad copy is filled (``gate.gate_caption``). Only judged when the posts are known (``posts`` is not None);
  it is never judged on an edit, because a caption lives on the post, not on the piece.

``format`` and ``use`` stay required for the move into Script as before (``gate.requirement_problems``): the rows filter on them, so they are structure, not a row.
Parked, Rejected and archived pieces are exempt.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from jarz_social.services.studio import content, words
from jarz_social.services.studio.common import blank, to_date

STAGES = content.STAGES
FIELDS = ("persona", "situation", "layer", "level", "flavours", "title_ar", "script", "caption")
LABEL_FIELDS = ("persona", "situation", "layer", "level", "flavours")  # judged by content.missing_labels
STRUCTURE_FIELDS = ("format", "use")  # always needed to move into Script (the row filters read them)
MODES = ("Warn", "Block")
SCOPE_FROM = "From this stage on"  # cumulative: the stage and every later one (the default)
SCOPE_ENTER = "Only entering this stage"  # checked on the move INTO the stage only, never later, never on an edit
SCOPES = (SCOPE_FROM, SCOPE_ENTER)
WARN, BLOCK = MODES
LABELS_CODE = "labels_missing"
REQUIREMENT_CODE = "requirement_missing"
STRUCTURE_FROM = "Script"

# What the table held before it existed: the old hard-coded Idea to Script label check. ``requirements.json`` is the seed
# and also the fallback (a site that has not been migrated, or a table never seeded).
SEED_FILE = Path(__file__).resolve().parents[2].joinpath("jarz_studio", "seed", "requirements.json")


def _seed_rows() -> tuple[dict, ...]:
	rows = json.loads(SEED_FILE.read_text(encoding="utf-8"))
	for r in rows:
		r["valid_from"] = to_date(r["valid_from"])
	return tuple(rows)


DEFAULT_ROWS: tuple[dict, ...] = _seed_rows()

ROW_FIELDS = ["name", "stage", "format", "use", "field", "mode", "scope", "valid_from", "note", "archived"]


# ------------------------------------------------------------------ pure: what a piece is missing


def _today() -> date:
	try:
		from zoneinfo import ZoneInfo

		return datetime.now(ZoneInfo("Africa/Cairo")).date()
	except Exception:  # pragma: no cover
		return date.today()


def _names(piece: Mapping[str, Any]) -> list:
	out = []
	for r in piece.get("flavours") or ():
		out.append(r.get("flavour") if hasattr(r, "get") else r)
	return [n for n in out if not blank(n)]


def exempt(piece: Mapping[str, Any], stage: str | None = None) -> bool:
	"""Parked, Rejected and archived pieces are never asked for anything."""
	return bool(piece.get("archived") or piece.get("parked") or content.REJECTED in (stage, piece.get("stage")))


def is_missing(field: str, piece: Mapping[str, Any], posts=None) -> bool:
	"""True when ``piece`` lacks ``field`` (see the module note for what each field means). ``caption`` with unknown posts is False."""
	if field in LABEL_FIELDS or field in STRUCTURE_FIELDS:
		p = dict(piece)
		p["flavours"] = [{"flavour": n} for n in _names(piece)]
		return field in content.missing_labels(p)
	if field == "title_ar":
		return blank(piece.get("title_ar"))
	if field == "script":
		from jarz_social.services.studio import gate

		return not gate.has_script(piece)
	if field == "caption":
		if posts is None:
			return False
		from jarz_social.services.studio import gate

		return blank(gate.gate_caption(piece, posts)[1])
	return False


def applies(row: Mapping[str, Any], stage: str, fmt: str | None, use: str | None, on, entering: bool = False) -> bool:
	"""The row is in force for a piece of this format and use at ``stage`` on day ``on``. A row of scope "Only entering this
	stage" is in force only when ``entering`` (the move into its stage); a cumulative row is in force at its stage and later."""
	if row.get("archived") or stage not in STAGES or row.get("stage") not in STAGES:
		return False
	vf = to_date(row.get("valid_from"))
	if vf is None or vf > to_date(on):
		return False
	if row.get("scope") == SCOPE_ENTER:
		if not entering or row["stage"] != stage:
			return False
	elif STAGES.index(row["stage"]) > STAGES.index(stage):
		return False
	if not blank(row.get("format")) and row["format"] != fmt:
		return False
	if not blank(row.get("use")) and row["use"] != use:
		return False
	return row.get("field") in FIELDS and row.get("mode") in MODES


def required_fields(piece: Mapping[str, Any], stage: str, rows: Iterable[Mapping[str, Any]] | None, on=None, entering: bool = False) -> dict[str, str]:
	"""``{field: mode}`` the piece must have at ``stage`` on day ``on``; Block wins where two rows ask for one field.
	``entering``: the move into ``stage`` is being judged, so the "Only entering this stage" rows count too."""
	if exempt(piece, stage) or stage not in STAGES:
		return {}
	rows = DEFAULT_ROWS if rows is None else rows
	on = to_date(on) or _today()
	out: dict[str, str] = {}
	for r in rows:
		if not applies(r, stage, piece.get("format"), piece.get("use"), on, entering):
			continue
		f = r["field"]
		if f == "flavours" and piece.get("no_flavour"):
			continue
		if out.get(f) != BLOCK:
			out[f] = r["mode"]
	return out


def missing(piece: Mapping[str, Any], stage: str, rows: Iterable[Mapping[str, Any]] | None, on=None, posts=None, entering: bool = False) -> list[dict]:
	"""What the piece lacks of what is required at ``stage``: ``[{field, mode, code, message}]`` in the order of ``FIELDS``.
	``code`` is ``labels_missing`` for the label fields (the old code) and ``requirement_missing`` for the rest."""
	req = required_fields(piece, stage, rows, on, entering)
	out = []
	for f in FIELDS:
		if f in req and is_missing(f, piece, posts):
			out.append(
				{
					"field": f,
					"mode": req[f],
					"code": LABELS_CODE if f in LABEL_FIELDS else REQUIREMENT_CODE,
					"message": words.line("gate.requirement_missing", field=words.term("reqfield", f)),
				}
			)
	return out


def blocking(piece, stage, rows, on=None, posts=None, entering: bool = False) -> list[dict]:
	return [m for m in missing(piece, stage, rows, on, posts, entering) if m["mode"] == BLOCK]


def made_worse(before: Mapping[str, Any], after: Mapping[str, Any], stage: str, rows, on=None) -> list[str]:
	"""Cumulative Block fields required at ``stage`` that the edit EMPTIED (an "Only entering" row never counts on an edit): present before, missing after. A field that was already
	missing and stays missing does not count, so an edit never fails because the piece was already incomplete. ``caption``
	is a post field and is never judged here."""
	req = required_fields(after, stage, rows, on)
	return [
		f
		for f in FIELDS
		if req.get(f) == BLOCK and f != "caption" and not is_missing(f, before) and is_missing(f, after)
	]


# ------------------------------------------------------------------ pure: a row's own rules


def _norm(v):
	if v == SCOPE_FROM:
		return None
	return None if v in (None, "") else (to_date(v).isoformat() if isinstance(v, (date, datetime)) else v)


def row_key(row: Mapping[str, Any]) -> tuple:
	return (row.get("stage"), row.get("format") or None, row.get("use") or None, row.get("field"), row.get("scope") or SCOPE_FROM)


def row_errors(row: Mapping[str, Any], others: Iterable[Mapping[str, Any]] = ()) -> list[str]:
	"""Refusals for one requirement row. ``others``: the other saved rows (a second active row for the same
	stage, format, use and field is refused)."""
	out = []
	if row.get("stage") not in STAGES:
		out.append("The stage must be one of: " + ", ".join(STAGES) + ".")
	if row.get("field") not in FIELDS:
		out.append("The field must be one of: " + ", ".join(FIELDS) + ".")
	if row.get("mode") not in MODES:
		out.append("The mode must be Warn or Block.")
	if not blank(row.get("scope")) and row["scope"] not in SCOPES:
		out.append("The scope must be one of: " + ", ".join(SCOPES) + ".")
	if not blank(row.get("format")) and row["format"] not in content.FORMATS:
		out.append("The format must be blank or one of: " + ", ".join(content.FORMATS) + ".")
	if not blank(row.get("use")) and row["use"] not in content.USES:
		out.append("The use must be blank or one of: " + ", ".join(content.USES) + ".")
	if to_date(row.get("valid_from")) is None:
		out.append("A requirement needs a 'valid from' date.")
	if not row.get("archived"):
		for o in others:
			if o.get("name") != row.get("name") and not o.get("archived") and row_key(o) == row_key(row):
				out.append("There is already an active requirement for this stage, format, use and field: archive it first.")
				break
	return out


def edit_errors(before: Mapping[str, Any] | None, after: Mapping[str, Any], is_founder: bool) -> list[str]:
	"""A saved row is never rewritten except by the Founder; anyone allowed to write may archive it or edit its note.
	(A new row needs no check here.)"""
	if before is None or is_founder:
		return []
	for f in ("stage", "format", "use", "field", "mode", "scope", "valid_from"):
		if _norm(before.get(f)) != _norm(after.get(f)):
			return ["Only the Founder can change an existing requirement; archive it and add a new one instead."]
	return []


def wire(row: Mapping[str, Any]) -> dict:
	"""A row as the API returns it."""
	vf = to_date(row.get("valid_from"))
	return {
		"id": row.get("name"),
		"from_stage": row.get("stage"),
		"format": row.get("format") or None,
		"use": row.get("use") or None,
		"field": row.get("field"),
		"mode": row.get("mode"),
		"scope": row.get("scope") or SCOPE_FROM,
		"valid_from": vf.isoformat() if vf else None,
		"note": row.get("note") or None,
		"archived": bool(row.get("archived")),
	}


# ------------------------------------------------------------------ loader, cache, seed

_fallback_cache: dict = {}
_ROWS = "rows"


def _cache() -> dict:
	import frappe

	local = getattr(frappe, "local", None)
	if local is None:
		return _fallback_cache
	c = getattr(local, "studio_requirement_cache", None)
	if c is None:
		c = {}
		try:
			local.studio_requirement_cache = c
		except Exception:
			return _fallback_cache
	return c


def clear_cache() -> None:
	import frappe

	_fallback_cache.clear()
	local = getattr(frappe, "local", None)
	if local is not None:
		try:
			local.studio_requirement_cache = {}
		except Exception:
			pass


def load_rows(refresh: bool = False) -> list[dict] | None:
	"""Every requirement row (archived ones too), read once per request. ``None`` when the table cannot be read or was never
	seeded (no rows at all): callers then use ``DEFAULT_ROWS``, the old behaviour, so a release without its migrate stays safe."""
	import frappe

	cache = _cache()
	if not refresh and _ROWS in cache:
		return cache[_ROWS]
	try:
		rows = [dict(r) for r in frappe.get_all("Studio Requirement", fields=ROW_FIELDS, limit_page_length=0)]
	except Exception:
		return None
	cache[_ROWS] = rows or None
	return cache[_ROWS]


def rows_or_default(rows=None) -> list[dict]:
	"""``rows`` if given, else the table, else the seed list."""
	if rows is not None:
		return list(rows)
	return list(load_rows() or DEFAULT_ROWS)


def seed_requirements() -> dict:
	"""Idempotent: add each ``DEFAULT_ROWS`` row whose (stage, format, use, field) has no row yet, archived or not.
	Never touches an existing row. Runs from ``after_migrate``."""
	import frappe

	have = {row_key(r) for r in frappe.get_all("Studio Requirement", fields=ROW_FIELDS, limit_page_length=0)}
	created, existing = [], []
	for r in DEFAULT_ROWS:
		if row_key(r) in have:
			existing.append(r["field"])
			continue
		doc = frappe.get_doc({"doctype": "Studio Requirement", **{k: v for k, v in r.items() if v is not None}})
		doc.insert(ignore_permissions=True)
		created.append(r["field"])
	clear_cache()
	return {"created": created, "existing": existing}
