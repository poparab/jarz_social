"""Prune: delete the rows an EARLIER import run created that the current plan no longer holds.

    from jarz_social.migrate import prune
    prune.run(export_dir, "review/legacy-<16 hex>")                                           # dry run: the default
    prune.run(export_dir, prefix, dry_run=False, confirm_site="studio-staging.example.com")  # a real run

Console / bench only: nothing here is whitelisted, reachable from an API or scheduled.

Why: the importer upserts by ``legacy_id`` and never deletes, so (1) a row an earlier run made that a fixed importer no longer
plans (the surplus ``hist:`` posts), and (2) a row removed from the old Studio between two runs, would stay on the new site.

The decision is pure (``stale``, ``decide``, ``order``); ``apply_plan`` is the thin Frappe part around it.

What it looks at: every DocType the importer writes that carries ``legacy_id``. A site row with a ``legacy_id`` that is not
in the plan is STALE. A row with no ``legacy_id`` (made in the new app by a person or the bot) is never stale.

Left out, each with its reason (``EXCLUDED``): Comment (no key; goes with its document), Studio Rule (the app's seed owns the
keys), Studio Person (accounts, roles and the "one Founder must remain" rule). Never deleted, only reported (``NEVER_DELETED``):
Studio Rating, Studio Verdict, Studio Gate Check (their controllers refuse a delete, and ratings are never lost).

A stale row is KEPT, with the reason, when:

* ``never_deleted``: its DocType is one of the append-only ones above;
* ``owns_ratings``: a Studio Rating points at it (a rated version, a rated asset);
* ``adopted``: the importer found it already on the site and only took it over; it did not create it;
* ``changed_since_import``: its ``modified`` is not the one the import mark holds, so somebody saved it after the import;
* ``no_import_mark``: imported before marks existed, and the operator did not say when the last import run ended
  (``unmarked_untouched_since``); with that time given, an unmarked row counts as untouched when its ``modified`` is not later;
* ``linked_from_live_documents``: another document that stays on the site links to it (a live post to a stale version, a
  decision to a stale report ...). Nothing in that chain is deleted, and the linking DocTypes are counted. A stale row that is
  itself kept counts as a live linker, so the chain stops where the first protected row is;
* ``refused_by_frappe``: Frappe's own delete check or the DocType's ``on_trash`` refused it (message in the report).
"""

from __future__ import annotations

import json
import os
from collections import Counter
from typing import Any, Iterable

import frappe

from jarz_social.migrate import import_sqlite, marks, transform
from jarz_social.migrate.import_sqlite import LIST_CAP, ImportRefused, same
from jarz_social.services.studio import flags

RATING = "Studio Rating"
EXCLUDED = {
	"Comment": "has no legacy key (matched by its text); Frappe removes it with the document it sits on",
	"Studio Rule": "the app's own seed owns the rule keys; an adopted seed rule is indistinguishable from one the importer made",
	"Studio Person": "accounts and roles hang on it, and one enabled Founder must always remain",
}
NEVER_DELETED = {
	"Studio Rating": "ratings are never deleted (project hard rule); the controller refuses it too",
	"Studio Verdict": "a verdict is append-only; the controller refuses a delete",
	"Studio Gate Check": "a gate check is append-only; the controller refuses a delete",
}
SEED_DOCTYPES = ("Studio Report", "Studio Decision")  # their ``seed:`` rows exist only when a seed_dir was given
SEED_PREFIX = "seed:"
COVERED = [dt for dt in transform.DOCTYPE_ORDER if dt not in EXCLUDED]
CHUNK = 400

_PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class PruneRefused(ImportRefused):
	"""Prune will not start. Nothing was changed."""


# ------------------------------------------------------------------ pure: which rows are stale, which stay


def out_of_scope(doctype: str, legacy_id: str, seed_given: bool) -> bool:
	"""A ``seed:`` report or decision is the seed files' row; with no seed_dir the plan has no seed rows to compare with."""
	return not seed_given and doctype in SEED_DOCTYPES and str(legacy_id).startswith(SEED_PREFIX)


def plan_keys(plan_docs: Iterable[dict]) -> set[tuple[str, str]]:
	return {(d["doctype"], str(d["legacy_id"])) for d in plan_docs if d.get("legacy_id") not in (None, "")}


def stale(plan_docs: Iterable[dict], site_rows: Iterable[dict], seed_given: bool = True) -> list[dict]:
	"""The site rows (``{doctype, name, legacy_id, modified}``) that carry an importer key and are not in the plan.

	A row with no legacy key is never returned, whatever else is true; neither is a row of an excluded DocType."""
	keep = plan_keys(plan_docs)
	out = []
	for r in site_rows:
		dt, lid = r.get("doctype"), r.get("legacy_id")
		if dt in EXCLUDED or lid is None or str(lid).strip() == "":
			continue
		if (dt, str(lid)) in keep or out_of_scope(dt, str(lid), seed_given):
			continue
		out.append(dict(r))
	return out


def _later(modified: Any, cutoff: Any) -> bool:
	if not modified:
		return True
	return frappe.utils.get_datetime(modified) > frappe.utils.get_datetime(cutoff)


def own_reason(row: dict, mark: dict | None, unmarked_since: Any = None) -> str | None:
	"""Why the row ITSELF may not be deleted (None: it may). Needs no other row."""
	if row["doctype"] in NEVER_DELETED:
		return "never_deleted"
	if mark is None:
		if unmarked_since is None:
			return "no_import_mark"
		return "changed_since_import" if _later(row.get("modified"), unmarked_since) else None
	if mark.get("adopted"):
		return "adopted"
	if not same(mark.get("stamped_modified"), row.get("modified")):
		return "changed_since_import"
	return None


def _k(row: dict) -> tuple[str, str]:
	return (row["doctype"], row["name"])


def _count_dt(refs: Iterable[tuple]) -> dict[str, int]:
	return dict(sorted(Counter(dt for dt, _n in refs).items()))


def decide(stale_rows: list[dict], marks_: dict, referrers: dict, unmarked_since: Any = None) -> dict:
	"""Split the stale rows into the ones to delete (in delete order) and the ones kept, each with its reason.

	``referrers[(doctype, name)]`` lists the ``(doctype, name)`` of every document that links to that row. A row is deletable
	only when each linker is itself deletable: a linker that stays (live, or kept for any reason) keeps the row."""
	kept: dict[tuple, dict] = {}
	by_key = {_k(r): r for r in stale_rows}
	for key, r in by_key.items():
		rated = [x for x in referrers.get(key, ()) if x[0] == RATING]
		if rated:
			kept[key] = {"reason": "owns_ratings", "linked_from": _count_dt(rated)}
			continue
		why = own_reason(r, marks_.get(key), unmarked_since)
		if why:
			kept[key] = {"reason": why}
	deletable = set(by_key) - set(kept)
	changed = True
	while changed:
		changed = False
		for key in sorted(deletable):
			blockers = [x for x in referrers.get(key, ()) if x != key and x not in deletable]
			if blockers:
				kept[key] = {"reason": "linked_from_live_documents", "linked_from": _count_dt(blockers)}
				deletable.discard(key)
				changed = True
	return {"deletable": order(deletable, referrers), "kept": kept}


def order(deletable: set, referrers: dict) -> list[tuple]:
	"""Linkers before the rows they link to (a Publish Log before its post, a child moment before its parent). A cycle among
	stale rows is cut by DocType order (the reverse of the importer's write order), then by name."""
	rank = {dt: i for i, dt in enumerate(transform.DOCTYPE_ORDER)}
	waits = {k: {x for x in referrers.get(k, ()) if x in deletable and x != k} for k in deletable}

	def late_first(k):
		return (-rank.get(k[0], 99), k[1])

	out: list[tuple] = []
	todo = set(deletable)
	while todo:
		ready = [k for k in todo if not (waits[k] & todo)]
		if not ready:  # a cycle: take the row whose DocType the importer wrote last
			ready = [min(todo, key=late_first)]
		for k in sorted(ready, key=late_first):
			out.append(k)
			todo.discard(k)
	return out


# ------------------------------------------------------------------ the link graph (from the DocType JSON, no site)


def _doctype_files() -> Iterable[dict]:
	for mod in ("jarz_studio", "jarz_social"):
		base = os.path.join(_PKG, mod, "doctype")
		if not os.path.isdir(base):
			continue
		for slug in sorted(os.listdir(base)):
			path = os.path.join(base, slug, f"{slug}.json")
			if os.path.exists(path):
				with open(path, encoding="utf-8") as fh:
					yield json.load(fh)


def link_edges(targets: Iterable[str]) -> list[dict]:
	"""Every field in the app's DocTypes that points at one of ``targets``: Link, and Dynamic Link (with its type field).
	A field on a child table is attributed to the parent DocType that holds the table."""
	want = set(targets)
	docs = list(_doctype_files())
	parents: dict[str, list[str]] = {}
	for d in docs:
		for f in d.get("fields", []):
			if f.get("fieldtype") in ("Table", "Table MultiSelect") and f.get("options"):
				parents.setdefault(f["options"], []).append(d["name"])
	edges = []
	for d in docs:
		if d.get("issingle") or d["name"] == marks.MARK:
			continue
		for f in d.get("fields", []):
			ft, opt = f.get("fieldtype"), f.get("options")
			if ft == "Link" and opt in want:
				edges.append({"doctype": d["name"], "field": f["fieldname"], "target": opt, "type_field": None,
				              "child": bool(d.get("istable")), "parents": parents.get(d["name"], [])})  # fmt: skip
			elif ft == "Dynamic Link" and opt:
				edges.append({"doctype": d["name"], "field": f["fieldname"], "target": None, "type_field": opt,
				              "child": bool(d.get("istable")), "parents": parents.get(d["name"], [])})  # fmt: skip
	return edges


def referrers_of(stale_rows: list[dict]) -> dict[tuple, list[tuple]]:
	"""``{(doctype, name): [(doctype, name) of every document linking to it]}``, read from the site. A child row counts
	as its parent document."""
	names: dict[str, set[str]] = {}
	for r in stale_rows:
		names.setdefault(r["doctype"], set()).add(r["name"])
	out: dict[tuple, set[tuple]] = {}
	for e in link_edges(names):
		for target in [e["target"]] if e["target"] else list(names):
			ids = sorted(names.get(target, ()))
			for i in range(0, len(ids), CHUNK):
				filters: dict = {e["field"]: ["in", ids[i : i + CHUNK]]}
				if e["type_field"]:
					filters[e["type_field"]] = target
				fields = ["name", e["field"]] + (["parent", "parenttype"] if e["child"] else [])
				kw = {"parent_doctype": e["parents"][0]} if e["child"] and e["parents"] else {}
				try:
					rows = frappe.get_all(e["doctype"], filters=filters, fields=fields, limit_page_length=0, **kw)
				except Exception:  # a DocType of the app that is not installed on this site
					continue
				for row in rows:
					who = (row["parenttype"], row["parent"]) if e["child"] else (e["doctype"], row["name"])
					out.setdefault((target, row[e["field"]]), set()).add(who)
	return {k: sorted(v) for k, v in out.items()}


# ------------------------------------------------------------------ the Frappe part


def site_rows() -> list[dict]:
	"""Every row of a covered DocType that carries a legacy key: ``{doctype, name, legacy_id, modified}``."""
	out = []
	for dt in COVERED:
		for r in frappe.get_all(dt, filters={"legacy_id": ["is", "set"]}, fields=["name", "legacy_id", "modified"], limit_page_length=0):
			out.append({"doctype": dt, "name": r["name"], "legacy_id": r["legacy_id"], "modified": r.get("modified")})
	return out


def stale_counts(plan_docs: list[dict], seed_given: bool) -> dict[str, int]:
	"""Read-only: stale rows per DocType (what ``verify`` prints). Nothing is protected or deleted here."""
	return dict(Counter(r["doctype"] for r in stale(plan_docs, site_rows(), seed_given)))


def refuse_unless_shadow() -> None:
	mode = import_sqlite.settings_mode()
	if mode != "Shadow":
		raise PruneRefused(f"Studio Settings.mode is {mode or 'not readable'}. Prune runs only in Shadow mode. Nothing was changed.")


def refuse_unless_confirmed(confirm_site: str | None) -> None:
	site = getattr(frappe.local, "site", None)
	if not confirm_site or not site or confirm_site != site:
		raise PruneRefused(
			f"A real prune needs confirm_site to equal this site's name ({site or 'unknown'}); got {confirm_site!r}. Nothing was changed."
		)


def _delete(doctype: str, name: str) -> None:
	"""Frappe's own delete, not forced: its link check and the DocType's ``on_trash`` still run (see the README). The row is
	archived in Deleted Document (``delete_permanently`` stays off), so it can be restored."""
	frappe.delete_doc(doctype, name, force=0, ignore_permissions=True)
	marks.forget(doctype, name)


def apply_plan(plan_docs: list[dict], dry_run: bool = True, seed_given: bool = True, unmarked_untouched_since: Any = None) -> dict:
	"""Decide and delete, inside the caller's transaction and under the import flag. The caller commits (real run) or rolls
	back (dry run): a dry run is this same code with a rollback after it, so it predicts exactly what the real run deletes.

	No notification and no job: nothing here calls ``notify`` or ``enqueue``, and the deletes run under ``in_import_studio``."""
	if not flags.importing():
		raise PruneRefused("The import flag (in_import_studio) is not set; prune runs only under the importer's flag.")
	rows = stale(plan_docs, site_rows(), seed_given)
	refs = referrers_of(rows)
	verdict = decide(rows, marks.load(), refs, unmarked_untouched_since)
	kept = dict(verdict["kept"])
	deleted: list[tuple] = []
	for n, key in enumerate(verdict["deletable"]):
		stuck = [x for x in refs.get(key, ()) if x in kept]
		if stuck:  # a linker was refused a moment ago and stays, so this row has a live linker after all
			kept[key] = {"reason": "linked_from_live_documents", "linked_from": _count_dt(stuck)}
			continue
		sp = f"prune{n}"
		if hasattr(frappe.db, "savepoint"):
			frappe.db.savepoint(sp)
		try:
			_delete(*key)
			deleted.append(key)
		except Exception as e:  # Frappe's link check or the DocType's on_trash said no: the row stays, the run goes on
			if hasattr(frappe.db, "savepoint"):
				frappe.db.rollback(save_point=sp)
			kept[key] = {"reason": "refused_by_frappe", "message": f"{type(e).__name__}: {e}"[:200]}
	return report(rows, deleted, kept, dry_run)


def report(rows: list[dict], deleted: list[tuple], kept: dict, dry_run: bool) -> dict:
	by_key = {_k(r): r for r in rows}
	per: dict[str, dict] = {}
	for key, r in by_key.items():
		row = per.setdefault(key[0], {"stale": 0, "deleted": 0, "kept": 0, "kept_by_reason": {}, "stale_ids": [], "deleted_ids": [], "kept_ids": {}, "linked_from": {}})
		row["stale"] += 1
		if len(row["stale_ids"]) < LIST_CAP:
			row["stale_ids"].append(r["legacy_id"])
	for key in deleted:
		row = per[key[0]]
		row["deleted"] += 1
		if len(row["deleted_ids"]) < LIST_CAP:
			row["deleted_ids"].append(by_key[key]["legacy_id"])
	for key, why in kept.items():
		row = per[key[0]]
		row["kept"] += 1
		row["kept_by_reason"][why["reason"]] = row["kept_by_reason"].get(why["reason"], 0) + 1
		ids = row["kept_ids"].setdefault(why["reason"], [])
		if len(ids) < LIST_CAP:
			ids.append(by_key[key]["legacy_id"])
		for dt, n in (why.get("linked_from") or {}).items():
			row["linked_from"][dt] = row["linked_from"].get(dt, 0) + n
	return {
		"dry_run": dry_run,
		"per_doctype": dict(sorted(per.items())),
		"totals": {"stale": len(rows), "deleted": len(deleted), "kept": len(kept)},
		"excluded": {**EXCLUDED, **{k: f"never deleted: {v}" for k, v in NEVER_DELETED.items()}},
	}


def run(
	export_dir: str,
	legacy_media_prefix: str | None,
	seed_dir: str | None = None,
	dry_run: bool = True,
	confirm_site: str | None = None,
	unmarked_untouched_since: Any = None,
) -> dict:
	"""Prune the site against the plan of ``export_dir``. A dry run (the default) does every step and rolls back; a real run
	deletes only when ``dry_run=False``, Studio Settings.mode is Shadow and ``confirm_site`` equals ``frappe.local.site``."""
	refuse_unless_shadow()
	if not dry_run:
		refuse_unless_confirmed(confirm_site)
	if legacy_media_prefix is not None:
		from jarz_social.migrate import media_keys

		try:
			media_keys.check_prefix(legacy_media_prefix)
		except ValueError as e:
			raise PruneRefused(str(e)) from e
	_built, pf = import_sqlite.plan(export_dir, legacy_media_prefix, None, seed_dir)
	prev = import_sqlite._set_flag(flags.IMPORT_FLAG, True)
	try:
		out = apply_plan(pf.kept, dry_run=dry_run, seed_given=bool(seed_dir), unmarked_untouched_since=unmarked_untouched_since)
		if dry_run:
			frappe.db.rollback()
		else:
			frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		raise
	finally:
		import_sqlite._set_flag(flags.IMPORT_FLAG, prev)
	return out
