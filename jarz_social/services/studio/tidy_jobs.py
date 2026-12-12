"""The ``retire_versions`` and ``archive_pieces`` data jobs (Abdelrahman, 12 Dec 2026). Nothing is ever deleted.

``retire_versions``: params ``version_ids`` and ``reason`` (optional). Each version is hidden and tagged ``Retired: <reason>``
so it is no longer the current version, drops out of the piece's version list (the pager) and out of the review and
paid queues, and the piece's current version is recomputed. A version that is already retired is skipped and counted. A
piece's last live version is refused: a piece never ends up with none.

``archive_pieces``: params ``piece_ids`` and ``reason`` (needed; it is kept in the run log with the params). Each piece is
archived (``archived`` 0 to 1); the stage is untouched. A piece already archived is skipped and counted. A piece with an
unpublished post or a live ad is refused. ``restore_archived`` brings a piece back.

A preview writes nothing. A row that cannot be applied is in ``counts.error_rows`` and is never written.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import derived, label_job
from jarz_social.services.studio import versions as version_rules

PIECE = "Studio Piece"
VERSION = "Studio Version"
ERROR_ROWS_SHOWN = label_job.ERROR_ROWS_SHOWN
OPEN_POST_STATUSES = ("Draft", "Checked", "Scheduled", "Publishing")
DEFAULT_RETIRE_REASON = "Stray version"


def _ids(value, what):
	seen, out = set(), []
	for raw in value or []:
		pid = str(raw or "").strip() if not isinstance(raw, (dict, list)) else ""
		out.append((pid, "A " + what + " must be text." if not pid and raw not in ("", None) else ("An id is needed." if not pid else None)))
	return out


def _result(rows_n, items, unchanged, errors):
	return {
		"counts": {
			"rows": rows_n, "changed": len(items), "unchanged": unchanged, "errors": len(errors),
			"error_rows": errors[:ERROR_ROWS_SHOWN],
		},
		"items": items,
	}  # fmt: skip


def _thumbs(pieces, items, key="piece_id"):
	have = {it[key]: pieces[it[key]] for it in items if it.get(key) in pieces}
	thumbs = label_job.item_thumbs(have) if have else {}
	for it in items:
		it["thumb"] = thumbs.get(it.get(key))


def retire_versions(dry_run: bool, version_ids=None, reason=None, **_params) -> dict:
	reason = " ".join(str(reason or DEFAULT_RETIRE_REASON).split())[:120]
	rows = version_ids or []
	cleaned = _ids(rows, "version id")
	names = sorted({v for v, e in cleaned if v and not e})
	have = {}
	if names:
		fields = ["name", "piece", "title", "version_no", "hidden", "tags"]
		for r in frappe.get_all(VERSION, filters={"name": ["in", names]}, fields=fields, limit_page_length=len(names) + 1):
			have[r["name"]] = r
	siblings: dict[str, list] = {}
	for pid in sorted({r["piece"] for r in have.values() if r.get("piece")}):
		siblings[pid] = frappe.get_all(VERSION, filters={"piece": pid}, fields=["name", "hidden", "tags"], limit_page_length=0)
	retiring = {v for v in names if v in have}
	items, errors, unchanged, seen = [], [], 0, set()
	for vid, err in cleaned:
		cur = have.get(vid) if vid else None
		if not err and vid in seen:
			err = "This version is named twice; the first row counts."
		if not err and cur is None:
			err = "There is no such version."
		if not err and not cur.get("piece"):
			err = "The version has no piece."
		if err:
			errors.append({"version_id": vid or "", "error": err})
			continue
		seen.add(vid)
		if cur.get("hidden") and derived.is_retired_by_tag(cur.get("tags")):
			unchanged += 1
			continue
		left = [s for s in siblings[cur["piece"]] if s["name"] not in retiring and not derived.is_retired_by_tag(s.get("tags"))]
		if not left:
			errors.append({"version_id": vid, "error": "It is the piece's last live version; a piece keeps one."})
			continue
		tags = [t for t in derived.tags_of(cur.get("tags"))] + [f"Retired: {reason}"]
		items.append(
			{
				"id": vid, "version_id": vid, "piece_id": cur["piece"], "version_no": cur.get("version_no"),
				"title": cur.get("title") or vid, "thumb": None,
				"changes": [
					{"field": "hidden", "label": "Hidden", "was": "Yes" if cur.get("hidden") else "No", "now": "Yes"},
					{"field": "tags", "label": "Tags", "was": ", ".join(derived.tags_of(cur.get("tags"))) or None, "now": ", ".join(tags)},
				],
				"_tags": "\n".join(tags),
			}
		)  # fmt: skip
	if items:
		pids = sorted({it["piece_id"] for it in items})
		pieces = {r["name"]: r for r in frappe.get_all(PIECE, filters={"name": ["in", pids]}, fields=["name", "title", "current_version"], limit_page_length=len(pids) + 1)}
		_thumbs(pieces, items)
	if not dry_run:
		done = []
		for it in items:
			try:
				doc = frappe.get_doc(VERSION, it["id"])
				doc.set("hidden", 1)
				doc.set("tags", it["_tags"])
				doc.save(ignore_permissions=True)
				version_rules.refresh_current(it["piece_id"])
			except (frappe.ValidationError, frappe.DoesNotExistError, frappe.PermissionError) as exc:
				errors.append({"version_id": it["id"], "error": str(getattr(exc, "message", None) or exc)[:200]})
				continue
			done.append(it)
		items = done
	for it in items:
		it.pop("_tags", None)
	return _result(len(rows), items, unchanged, errors)


def archive_pieces(dry_run: bool, piece_ids=None, reason=None, **_params) -> dict:
	reason = " ".join(str(reason or "").split())[:200]
	rows = piece_ids or []
	cleaned = _ids(rows, "piece id")
	ids = sorted({p for p, e in cleaned if p and not e})
	have = {}
	if ids:
		fields = ["name", "title", "format", "stage", "archived", "current_version"]
		for r in frappe.get_all(PIECE, filters={"name": ["in", ids]}, fields=fields, limit_page_length=len(ids) + 1):
			have[r["name"]] = r
	open_posts = {
		r["studio_piece"]
		for r in (
			frappe.get_all("Social Post", filters={"studio_piece": ["in", ids], "status": ["in", list(OPEN_POST_STATUSES)]}, fields=["studio_piece"], limit_page_length=0)
			if ids
			else []
		)
	}
	live_ads = {
		r["piece"]
		for r in (frappe.get_all("Studio Ad", filters={"piece": ["in", ids], "archived": ["!=", 1]}, fields=["piece"], limit_page_length=0) if ids else [])
	}
	items, errors, unchanged, seen = [], [], 0, set()
	for pid, err in cleaned:
		cur = have.get(pid) if pid else None
		if not err and pid in seen:
			err = "This piece is named twice; the first row counts."
		if not err and cur is None:
			err = "There is no such piece."
		if not err and not reason:
			err = "reason is needed."
		if not err and not cur.get("archived"):
			if pid in open_posts:
				err = "The piece has an unpublished post."
			elif pid in live_ads:
				err = "The piece has a live ad."
		if err:
			errors.append({"piece_id": pid or "", "error": err})
			continue
		seen.add(pid)
		if cur.get("archived"):
			unchanged += 1
			continue
		items.append(
			{
				"id": pid, "piece_id": pid, "title": cur.get("title") or pid, "format": cur.get("format"), "stage": cur.get("stage"),
				"reason": reason, "thumb": None,
				"changes": [{"field": "archived", "label": "Archived", "was": "No", "now": "Yes"}],
			}
		)  # fmt: skip
	_thumbs(have, items)
	if not dry_run:
		done = []
		for it in items:
			try:
				doc = frappe.get_doc(PIECE, it["piece_id"])
				doc.set("archived", 1)
				doc.save(ignore_permissions=True)
			except (frappe.ValidationError, frappe.DoesNotExistError, frappe.PermissionError) as exc:
				errors.append({"piece_id": it["piece_id"], "error": str(getattr(exc, "message", None) or exc)[:200]})
				continue
			done.append(it)
		items = done
	return _result(len(rows), items, unchanged, errors)
