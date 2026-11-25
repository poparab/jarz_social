"""The one-time importer: the old Studio's SQLite export into the Studio DocTypes (DATA_MODEL 13).

    from jarz_social.migrate import import_sqlite
    import_sqlite.run("/path/to/export/2026-11-25", dry_run=True, legacy_media_prefix="review/legacy-<16 hex>")

Rules it keeps:

* upsert by ``legacy_id``: a re-run changes nothing; a changed source row updates the document;
* ``frappe.flags.in_import_studio`` is set for the whole run (controllers skip stage gates, immutability checks and
  notifications) and restored afterwards; the run is made as Administrator;
* it never calls ``notify`` and never enqueues a job; it writes only Studio DocTypes and the Social Post family rows the
  mapping names (Social Post, Post Results, Publish Log), plus core ``Comment`` for old score-0 votes;
* a dry run rolls back everything; a real run commits every ``batch_size`` writes;
* it refuses to run while ``Studio Settings.mode`` is Live unless ``force_live=True``;
* a link that cannot be resolved is left empty and listed with the old id; a bad document is listed and the run goes on;
* every row it creates, updates or adopts gets an import mark (``marks.py``: the row's ``modified`` when the run ended, and whether
  the row was only adopted), which is how ``prune.py`` later tells an untouched imported row from one a person saved.
"""

from __future__ import annotations

import datetime as _dt
from typing import Any, Iterable

import frappe

from jarz_social.migrate import marks, media_keys, preflight, transform
from jarz_social.migrate.common import Ref, blank
from jarz_social.migrate.source import Export
from jarz_social.services.studio import text as plain_text

SETTINGS = "Studio Settings"
LIST_CAP = 50  # example entries kept per list in the report

# status fields of a Social Post are written straight to the database after the insert, so the Social Post workflow
# (which only allows Draft on a new document) is not asked to validate a jump to Published or Cancelled.
DB_SET = {"Social Post": ("status", "workflow_state")}
# parents whose ``modified`` the child hooks bump (a rating locks its version ...): stamped again at the end.
RESTAMP = ("Studio Piece", "Studio Version", "Studio Asset")
NO_LEGACY_FIELD = ("Comment",)
# A row the app or an earlier run may already hold under another legacy id (or none): found by its natural key and adopted
# (its ``legacy_id`` is set, its values are updated). Never inserted blindly.
NATURAL_KEYS = preflight.NATURAL_UNIQUE
# Studio Rule: the old live values and their dated history replace the seed's value rows; the seed's own text stays
# unless it is empty (the old system's values are the truth, the seed's wording is the app's).
KEEP_IF_SET = {"Studio Rule": ("meaning", "unit", "source", "default_value")}
# Written once by the copy job: a re-run never overwrites them once set.
WRITE_ONCE = {"Studio Media": ("s3_key", "sha256", "bytes")}
# DocTypes named by script from their values: a row the app already made is found by the name it would get.
# Fields a controller derives on every save (a reference's ``remake`` comes from its competitor and market). An export with
# no value for one is not a reason to save: the derived value is the app's. A value the export does hold is compared as usual.
# A decision with no date on its page has no ``waiting_since`` to give; the controller fills it with the time it was first
# saved, and that stored time is the app's (the same rule as a reference's ``remake``).
DERIVED = {"Studio Reference": ("remake",), "Studio Decision": ("waiting_since",)}
NAMED = ("Studio Actual", "Studio Rating", "Studio Creative Reading", "Studio Version")


class ImportRefused(Exception):
	"""The importer will not start (Live mode, missing media prefix ...). Nothing was written."""


# ------------------------------------------------------------------ comparing


def _norm(v: Any) -> Any:
	if v is None or v is False:
		return ""
	if isinstance(v, _dt.datetime):
		return v.strftime("%Y-%m-%d %H:%M:%S")
	if isinstance(v, _dt.date):
		return v.isoformat()
	if isinstance(v, _dt.timedelta):
		s = int(v.total_seconds())
		return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
	if isinstance(v, bool):
		return int(v)
	if isinstance(v, (int, float)):
		return "" if v == 0 else float(v)
	if isinstance(v, str):
		s = v.strip()
		try:
			f = float(s)
			return "" if f == 0 and s.replace("0", "").replace(".", "") == "" else f
		except ValueError:
			return s
	return v


def same(a: Any, b: Any) -> bool:
	return _norm(a) == _norm(b)


def _rows_same(existing: Iterable[dict], new: list[dict]) -> bool:
	existing = list(existing or [])
	if len(existing) != len(new):
		return False
	for e, n in zip(existing, new):
		for k, v in n.items():
			if not same(e.get(k) if hasattr(e, "get") else getattr(e, k, None), v):
				return False
	return True


# ------------------------------------------------------------------ resolving links


class Resolver:
	"""Maps ``Ref(doctype, legacy key)`` to a document name, from the run so far and then from the database."""

	def __init__(self):
		self.names: dict[tuple[str, str], str | None] = {}
		self.unresolved: list[dict] = []

	def remember(self, doctype: str, legacy_id: str, name: str) -> None:
		self.names[(doctype, str(legacy_id))] = name

	def lookup(self, doctype: str, legacy_id: str) -> str | None:
		key = (doctype, str(legacy_id))
		if key not in self.names:
			self.names[key] = frappe.db.get_value(doctype, {"legacy_id": str(legacy_id)}, "name") or None
		return self.names[key]

	def resolve(self, value: Any, owner: str, owner_id: str, field: str) -> Any:
		if isinstance(value, Ref):
			name = self.lookup(value.doctype, value.key)
			if name is None:
				self.unresolved.append({"doctype": owner, "legacy_id": owner_id, "field": field, "links_to": f"{value.doctype} {value.key}"})
			return name
		if isinstance(value, list):
			out = []
			for i, row in enumerate(value):
				if isinstance(row, dict):
					r = {k: self.resolve(v, owner, owner_id, f"{field}[{i}].{k}") for k, v in row.items()}
					if any(isinstance(v, Ref) for v in row.values()) and any(
						isinstance(row[k], Ref) and r[k] is None for k in row
					):
						continue  # a child row whose link did not resolve is dropped (it would be a row pointing nowhere)
					out.append(r)
				else:
					out.append(row)
			return out
		return value


def order_self_refs(docs: list[dict]) -> list[dict]:
	"""Parents before children for a DocType that links to itself (Studio Moment.parent_moment). A cycle is broken."""
	by_id = {d["legacy_id"]: d for d in docs}
	out, state = [], {}

	def visit(d):
		st = state.get(d["legacy_id"])
		if st == 2:
			return
		if st == 1:  # cycle: the link is dropped
			for k, v in list(d.items()):
				if isinstance(v, Ref) and v.doctype == d["doctype"]:
					d[k] = None
			return
		state[d["legacy_id"]] = 1
		for v in list(d.values()):
			if isinstance(v, Ref) and v.doctype == d["doctype"] and v.key in by_id:
				visit(by_id[v.key])
		state[d["legacy_id"]] = 2
		out.append(d)

	for d in docs:
		visit(d)
	return out


# ------------------------------------------------------------------ the run


def _blank_report() -> dict:
	return {"created": 0, "updated": 0, "skipped": 0, "warnings": 0, "failed": 0, "adopted": 0}


def settings_mode() -> str | None:
	try:
		return frappe.get_cached_doc(SETTINGS).mode
	except Exception:
		return None


def _set_flag(name: str, value: Any) -> Any:
	prev = getattr(frappe.flags, name, None)
	setattr(frappe.flags, name, value)
	return prev


def _stamp(doctype: str, name: str, d: dict) -> None:
	vals = {k: d[k] for k in ("creation", "modified") if d.get(k)}
	if vals:
		frappe.db.set_value(doctype, name, vals, update_modified=False)


def _scripted_name(doctype: str, v: dict) -> str | None:
	try:
		if doctype == "Studio Actual":
			from jarz_social.services.studio import actual_rules

			return actual_rules.actual_name(v.get("platform"), v.get("ext_id"))
		if doctype == "Studio Rating":
			from jarz_social.services.studio import ratings

			return ratings.rating_name(v.get("version"), v.get("asset"), v.get("person"))
		if doctype == "Studio Creative Reading":
			from jarz_social.services.studio import readings

			return readings.reading_name(v.get("version"), v.get("asset"))
		if doctype == "Studio Version" and v.get("piece") and v.get("version_no"):
			from jarz_social.services.studio import versions

			return versions.version_name(v["piece"], v["version_no"])
	except Exception:
		return None
	return None


def _find_existing(doctype: str, d: dict, res: Resolver, values: dict) -> tuple[str | None, bool]:
	"""``(name, adopted)``: the document of this legacy id, else the one with the same natural key (adopted)."""
	if doctype in NO_LEGACY_FIELD:
		return (
			frappe.db.get_value(
				doctype,
				{"reference_doctype": values.get("reference_doctype"), "reference_name": values.get("reference_name"), "content": values.get("content")},
				"name",
			),
			False,
		)
	name = res.lookup(doctype, d["legacy_id"])
	if name:
		return name, False
	field = NATURAL_KEYS.get(doctype)
	if field and values.get(field):
		name = frappe.db.get_value(doctype, {field: values[field]}, "name")
		if not name and doctype == "Studio Flavour" and values.get("flavour_name"):
			name = frappe.db.get_value(doctype, {"flavour_name": values["flavour_name"]}, "name")
		if name:
			return name, True
	if doctype in NAMED:
		name = _scripted_name(doctype, values)
		if name and frappe.db.exists(doctype, name):
			return name, True
	return None, False


def _fields(doctype: str | None) -> dict:
	"""``fieldname -> DocField`` of a DocType; empty when there is no meta (a bare unit test)."""
	if not doctype:
		return {}
	try:
		return {f.fieldname: f for f in frappe.get_meta(doctype).fields}
	except Exception:
		return {}


def clean_text(doctype: str | None, values: dict) -> dict:
	"""Every plain-text field (and child row) written so Frappe's save keeps all its words (``services/studio/text.py``):
	the stored text then equals the incoming text, so the next run finds nothing to change."""
	fields = _fields(doctype)
	out = {}
	for k, v in values.items():
		df = fields.get(k)
		if isinstance(v, str):
			out[k] = v if df is not None and plain_text.exempt(df) else plain_text.plain(v)
		elif isinstance(v, list):
			child = df.options if df is not None and df.fieldtype == "Table" else None
			out[k] = [clean_text(child, r) if isinstance(r, dict) else r for r in v]
		else:
			out[k] = v
	return out


def _values(d: dict, res: Resolver) -> dict:
	"""The field values to write: links resolved, text made safe, importer-only keys (``_x``, ``creation``, ``modified``,
	``doctype``) out."""
	out = {}
	for k, v in d.items():
		if k in ("doctype", "creation", "modified") or k.startswith("_"):
			continue
		if k == "legacy_id" and d["doctype"] in NO_LEGACY_FIELD:
			continue
		out[k] = res.resolve(v, d["doctype"], str(d.get("legacy_id")), k)
	return clean_text(d["doctype"], out)


def _row_dict(r) -> dict:
	"""A child row as a plain dict: on a real site it is a Document (not iterable), in a unit test a dict."""
	return dict(r) if isinstance(r, dict) else dict(r.as_dict())


def _held(doc, k: str) -> Any:
	v = doc.get(k)
	return [_row_dict(r) for r in v] if isinstance(v, list) else v


def _apply(doc, doctype: str, values: dict) -> dict:
	"""Set every value that differs from what the document holds; ``{field: value it held}`` of what was set."""
	changed = {}
	for k, v in values.items():
		if k in DERIVED.get(doctype, ()) and blank(v):
			continue
		if k in KEEP_IF_SET.get(doctype, ()) and not blank(doc.get(k)) and k != "dated_values":
			continue  # the app's own wording and defaults stay; only the old values replace the seed's
		if k in WRITE_ONCE.get(doctype, ()) and not blank(doc.get(k)):
			continue
		if isinstance(v, list):
			if not _rows_same(doc.get(k), v):
				changed[k] = _held(doc, k)
				doc.set(k, v)
		elif not same(doc.get(k), v):
			changed[k] = _held(doc, k)
			doc.set(k, v)
	return changed


def _really_changed(doc, was: dict) -> bool:
	"""True when, after the save, some field holds something other than before. A controller that derives a field (a
	reference's ``remake``) gives back what it held, so the old value in the export cannot make every run an update."""
	for k, old in was.items():
		now = _held(doc, k)
		if not (_rows_same(old, now) if isinstance(now, list) else same(old, now)):
			return True
	return False


def _upsert(d: dict, res: Resolver, rep: dict, touched: list, adopted_rows: set | None = None) -> str:
	doctype = d["doctype"]
	values = _values(d, res)
	name, adopted = _find_existing(doctype, d, res, values)
	db_set = {k: values.pop(k) for k in DB_SET.get(doctype, ()) if k in values}
	if name is None:
		insert_vals = {**values, **{k: "Draft" for k in db_set}}  # a new Social Post starts at Draft (workflow rule)
		doc = frappe.get_doc({"doctype": doctype, **insert_vals})
		doc.flags.ignore_permissions = True
		doc.insert()
		name = doc.name
		res.remember(doctype, d["legacy_id"], name)
		# Insert fills defaults (a Select with no blank option takes its first one) and controllers derive values; the
		# old data is the truth, so settle those in this same run. A second run then finds nothing to change.
		if _apply(doc, doctype, values):
			doc.save()
		_stamp(doctype, name, d)
		_db_set(doctype, name, db_set, new=True)
		rep["created"] += 1
		touched.append((doctype, name, d))
		return "created"
	res.remember(doctype, d["legacy_id"], name)
	doc = frappe.get_doc(doctype, name)
	if adopted:
		rep["adopted"] = rep.get("adopted", 0) + 1
		if adopted_rows is not None:
			adopted_rows.add((doctype, name))
	was = _apply(doc, doctype, values)
	changed = False
	if was:
		doc.flags.ignore_permissions = True
		doc.save()
		_stamp(doctype, name, d)
		changed = _really_changed(doc, was)
	db_changed = _db_set(doctype, name, db_set, new=False, doc=doc)
	if changed or db_changed:
		rep["updated"] += 1
		touched.append((doctype, name, d))
		return "updated"
	rep["skipped"] += 1
	return "skipped"


def _db_set(doctype: str, name: str, vals: dict, new: bool, doc=None) -> bool:
	if not vals:
		return False
	if new:
		vals = {k: v for k, v in vals.items() if v and v != "Draft"}
	else:
		vals = {k: v for k, v in vals.items() if not same(doc.get(k), v)}
	if not vals:
		return False
	frappe.db.set_value(doctype, name, vals, update_modified=False)
	return True


def build(export_dir: str, legacy_media_prefix: str | None, only: Iterable[str] | None):
	src = Export(export_dir)
	built = transform.build_all(src, legacy_media_prefix)
	docs = built.docs(only)
	return src, built, docs


def run(
	export_dir: str,
	dry_run: bool = True,
	only: Iterable[str] | None = None,
	force_live: bool = False,
	legacy_media_prefix: str | None = None,
	batch_size: int = 200,
	seed_dir: str | None = None,
	prune: bool = False,
	confirm_site: str | None = None,
	unmarked_untouched_since: Any = None,
) -> dict:
	"""Import the export. Returns ``{dry_run, mode, per_doctype, problems, unresolved, failed, media_copy_manifest,
	derived, stage_check}``. With ``seed_dir`` the reports and decisions of the page index go in too; the export's
	``refnote`` rows become reports either way (DATA_MODEL 9.2).

	``prune=True`` (off by default) adds the prune step after the upserts and the post-import pass, in the same transaction
	(see ``prune.py``): rows an earlier run created that the current plan no longer holds are deleted when nothing blocks it.
	A real run with ``prune=True`` also needs ``confirm_site`` (the site's own name); it is checked before anything is written."""
	only = list(only) if only else None
	unknown = sorted(set(only or ()) - set(transform.GROUP_NAMES))
	if unknown:
		raise ImportRefused(f"Unknown group(s) {', '.join(unknown)}. Groups: {', '.join(transform.GROUP_NAMES)}.")
	if legacy_media_prefix is not None:
		try:
			media_keys.check_prefix(legacy_media_prefix)
		except ValueError as e:
			raise ImportRefused(str(e)) from e
	_refuse_live(force_live)
	if prune and only:
		raise ImportRefused("prune needs the whole plan: it cannot be combined with only=.")
	if prune:
		from jarz_social.migrate import prune as prune_mod

		prune_mod.refuse_unless_shadow()  # even a dry run: it executes the deletes before it rolls back
		if not dry_run:
			prune_mod.refuse_unless_confirmed(confirm_site)
	built, pf = plan(export_dir, legacy_media_prefix, only, seed_dir)
	finish = post_import_pass
	if prune:
		from jarz_social.migrate import prune as prune_mod

		def finish(res, dry):  # noqa: F811  (the post-import pass first, then the prune in the same transaction)
			extra = post_import_pass(res, dry)
			extra["prune"] = prune_mod.apply_plan(
				pf.kept, dry_run=dry, seed_given=bool(seed_dir), unmarked_untouched_since=unmarked_untouched_since
			)
			return extra

	out = apply_docs(pf.kept, dry_run=dry_run, force_live=force_live, batch_size=batch_size, finish=finish)
	out["not_imported"] = {
		"count": len(pf.rejected),
		"by_reason": {f"{dt}: {code}": len(v) for (dt, code), v in pf.by_reason().items()},
		"rows": pf.rejected[: LIST_CAP * 10],
	}  # rows the pre-flight left out (a child with no parent, a link with no target ...): never inserted, never an exception
	out["problems"] = built.problems
	out["media_copy_manifest"] = transform.media.copy_manifest(built.by_group.get("media", []))
	return out


def plan(export_dir: str, legacy_media_prefix: str | None, only: Iterable[str] | None = None, seed_dir: str | None = None):
	"""``(built, preflight result)``: the documents a run would write (``pf.kept``) and the ones it leaves out. Nothing is
	written. ``run`` and ``prune`` use this one function, so both see the same plan."""
	src, built, docs = build(export_dir, legacy_media_prefix, only)
	server_files = [d for d in docs if d["doctype"] == "Studio Media" and d.get("storage") == "review_server"]
	if server_files and not legacy_media_prefix:
		raise ImportRefused(
			f"{len(server_files)} media files are still on the review server: pass legacy_media_prefix "
			"(review/legacy-<16 hex>, one random value for the whole copy). Nothing was written."
		)
	if only is None:
		from jarz_social.migrate import import_seed

		from jarz_social.migrate.common import Problems

		seed_problems = Problems()
		docs = docs + import_seed.seed_docs(seed_dir, src.rows("refnote"), seed_problems)
		built.problems = list(built.problems) + seed_problems.items
	return built, preflight.run(docs, _cdn_base())


def _cdn_base() -> str | None:
	try:
		from jarz_social.services.studio.settings import get_settings

		return get_settings().get("media_cdn_base") or None
	except Exception:
		return None


def _refuse_live(force_live: bool) -> str | None:
	mode = settings_mode()
	if mode == "Live" and not force_live:
		raise ImportRefused("Studio Settings.mode is Live. The importer runs in Shadow mode; pass force_live=True only on purpose.")
	return mode


def apply_docs(docs: list[dict], dry_run: bool = True, force_live: bool = False, batch_size: int = 200, finish=None) -> dict:
	"""Write plain DocType-shaped dicts in ``transform.DOCTYPE_ORDER`` under the import flag (no hook, no notification,
	no job). ``finish(res, dry_run)`` runs after the last write and before the commit: it may add keys to the answer."""
	mode = _refuse_live(force_live)
	res = Resolver()
	per: dict[str, dict] = {}
	failed: list[dict] = []
	touched: list = []
	adopted_rows: set = set()
	extra: dict = {}
	prev_flag = _set_flag("in_import_studio", True)
	prev_user = getattr(getattr(frappe, "session", None), "user", None)
	if hasattr(frappe, "set_user"):
		frappe.set_user("Administrator")
	writes = 0
	try:
		by_dt: dict[str, list[dict]] = {}
		for d in docs:
			by_dt.setdefault(d["doctype"], []).append(d)
		for doctype in transform.DOCTYPE_ORDER:
			batch = order_self_refs(by_dt.get(doctype, [])) if by_dt.get(doctype) else []
			if not batch:
				continue
			rep = per.setdefault(doctype, _blank_report())
			for d in batch:
				before_unresolved = len(res.unresolved)
				sp = f"imp{writes}"
				if hasattr(frappe.db, "savepoint"):
					frappe.db.savepoint(sp)
				try:
					_upsert(d, res, rep, touched, adopted_rows)
				except Exception as e:  # a bad document never stops the run
					if hasattr(frappe.db, "savepoint"):
						frappe.db.rollback(save_point=sp)
					rep["failed"] += 1
					if len(failed) < 500:
						failed.append({"doctype": doctype, "legacy_id": d.get("legacy_id"), "error": f"{type(e).__name__}: {e}"[:300]})
				rep["warnings"] += len(res.unresolved) - before_unresolved
				writes += 1
				if not dry_run and writes % batch_size == 0:
					frappe.db.commit()
		_restamp(touched)
		for doctype, name, _d in touched:
			marks.write(doctype, name, (doctype, name) in adopted_rows)
		if finish is not None:
			extra = finish(res, dry_run) or {}
		if dry_run:
			frappe.db.rollback()
		else:
			frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		raise
	finally:
		_set_flag("in_import_studio", prev_flag)
		if hasattr(frappe, "set_user") and prev_user:
			frappe.set_user(prev_user)
	return {
		"dry_run": dry_run,
		"mode": mode,
		"per_doctype": per,
		"unresolved": res.unresolved[:LIST_CAP * 10],
		"unresolved_count": len(res.unresolved),
		"failed": failed,
		**extra,
	}


def post_import_pass(res: Resolver, dry_run: bool) -> dict:
	"""After the load: the derived fields of what was imported, then a verify-only check of every piece's stage.

	Derived fields (written, idempotent): ``Studio Piece.current_version`` and ``Studio Version.is_current`` of every
	imported piece, ``caption_ready`` of every imported Studio post. Stages are only CHECKED: ``lifecycle.verify_stage``
	says what the facts call for and a disagreement is reported, never changed. Imported posts keep the status they
	were imported with (a planned post of a piece the old Studio had scheduled comes in Scheduled and is stamped here, see
	``approval.stamp_imported_posts``): nothing here (or anywhere in the import) calls ``scheduling.advance``.
	"""
	from jarz_social.services.studio import approval, derived, lifecycle, versions

	pieces = sorted(name for (dt, _legacy), name in res.names.items() if dt == "Studio Piece" and name)
	for piece in pieces:
		versions.refresh_current(piece)
	posts = sorted(name for (dt, _legacy), name in res.names.items() if dt == "Social Post" and name)
	caption_set = 0
	for name in posts:
		row = frappe.db.get_value("Social Post", name, ["studio_channel", "caption", "caption_ready"], as_dict=True) or {}
		if not row.get("studio_channel"):
			continue
		ready = 0 if derived.caption_problems(row.get("caption")) else 1
		if int(row.get("caption_ready") or 0) != ready:
			frappe.db.set_value("Social Post", name, "caption_ready", ready, update_modified=False)
			caption_set += 1
	approvals = approval.stamp_imported_posts(posts)
	disagree = []
	for piece in pieces:
		found = lifecycle.verify_stage(piece)
		if found:
			disagree.append(found)
	return {
		"derived": {"pieces": len(pieces), "posts": len(posts), "caption_ready_changed": caption_set},
		"approvals": {
			"stamped": len(approvals["stamped"]), "already": approvals["already"], "posts": approvals["stamped"][:LIST_CAP],
			"hand_stamped": len(approvals["hand"]),
		},
		"stage_check": {"checked": len(pieces), "disagree_count": len(disagree), "disagree": disagree[:LIST_CAP]},
	}


def _restamp(touched: list) -> None:
	"""Child hooks bump the parent's ``modified``; put the old timestamps back."""
	for doctype, name, d in touched:
		if doctype in RESTAMP and d.get("modified"):
			cur = frappe.db.get_value(doctype, name, "modified")
			if not same(cur, d["modified"]):
				frappe.db.set_value(doctype, name, {"modified": d["modified"]}, update_modified=False)
