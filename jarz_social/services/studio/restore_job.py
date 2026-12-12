"""The ``restore_archived`` data job: bring archived Studio pieces back, optionally setting their use (Abdelrahman, 12 Dec 2026).

Params: ``rows``, a list of ``{piece_id, use?}``. ``use``, when given, must be one of the fixed uses and fit the piece's
format (Paid only is for a static or a carousel). A piece that is not archived is skipped and counted, unless its ``use``
changes. A row that cannot be applied is an error, in ``counts.error_rows``, never written: an unknown piece, a Rejected
piece, a title that shows Lotus or a delayed launch, a use that breaks the format rule, a piece named twice.

A preview writes nothing. Apply writes through ``pieces_api.restore`` (Version log under the caller's login, the Rejected
refusal, the format rule). The stage never changes.
"""

from __future__ import annotations

import re

import frappe

from jarz_social.services.studio import content, label_job, pieces_api

PIECE = "Studio Piece"
ERROR_ROWS_SHOWN = label_job.ERROR_ROWS_SHOWN
BLOCKED_TITLE = re.compile(
	r"lotus|لوتس|carrot|كاروت|apple\s*pie|hot\s*chocolate\s*cups?|cookie\s*jar", re.IGNORECASE
)
BLOCKED_WHY = "The title shows Lotus or a delayed launch (Carrot Cheesecake, Apple Pie Crumble, Hot chocolate cups, Cookie Jar)."


def _clean_row(row):
	"""``(piece_id, use, error)`` for one input row."""
	if not isinstance(row, dict):
		return None, None, "A row must be an object with piece_id and use."
	piece_id = str(row.get("piece_id") or "").strip()
	if not piece_id:
		return None, None, "piece_id is needed."
	use = row.get("use")
	if use is None or str(use).strip() == "":
		return piece_id, None, None
	use = str(use).strip()
	if use not in content.USES:
		return piece_id, None, "use must be one of: " + ", ".join(content.USES) + "."
	return piece_id, use, None


def run(dry_run: bool, rows=None, **_params) -> dict:
	rows = rows or []
	cleaned = [_clean_row(r) for r in rows]
	ids = sorted({pid for pid, _, err in cleaned if pid and not err})
	have = {}
	if ids:
		fields = ["name", "title", "format", "stage", "use", "archived", "verdict_label", "current_version"]
		for r in frappe.get_all(PIECE, filters={"name": ["in", ids]}, fields=fields, limit_page_length=len(ids) + 1):
			have[r["name"]] = r
	items, errors, unchanged, seen = [], [], 0, set()
	for pid, use, err in cleaned:
		if not err and pid in seen:
			err = "This piece is named twice; the first row counts."
		cur = have.get(pid) if pid else None
		if not err:
			if cur is None:
				err = "There is no such piece."
			elif cur.get("stage") == "Rejected":
				err = "The piece is Rejected and takes no change."
			elif BLOCKED_TITLE.search(cur.get("title") or ""):
				err = BLOCKED_WHY
			elif use:
				bad = content.conflicts_of(cur.get("format"), use)
				if bad:
					err = bad[0]
		if err:
			errors.append({"piece_id": pid or "", "error": err})
			continue
		seen.add(pid)
		archived = bool(cur.get("archived"))
		use_changes = bool(use) and use != (cur.get("use") or None)
		if not archived and not use_changes:
			unchanged += 1
			continue
		now_use = use or cur.get("use") or None
		changes = []
		if archived:
			changes.append({"field": "archived", "label": "Archived", "was": "Yes", "now": "No"})
		if use_changes:
			changes.append({"field": "use", "label": "Use", "was": cur.get("use") or None, "now": use})
		items.append(
			{
				"id": pid,
				"piece_id": pid,
				"title": cur.get("title") or pid,
				"format": cur.get("format"),
				"stage": cur.get("stage"),
				"use_was": cur.get("use") or None,
				"use": now_use,
				"archived": archived,
				"verdict": cur.get("verdict_label") or None,
				"thumb": None,
				"changes": changes,
				"_use": use if use_changes else None,
			}
		)
	thumbs = label_job.item_thumbs({it["piece_id"]: have[it["piece_id"]] for it in items}) if items else {}
	for it in items:
		it["thumb"] = thumbs.get(it["piece_id"])
	if not dry_run:
		done = []
		for it in items:
			try:
				pieces_api.restore(it["piece_id"], it["_use"])
			except (frappe.ValidationError, frappe.DoesNotExistError, frappe.PermissionError) as exc:
				errors.append({"piece_id": it["piece_id"], "error": str(getattr(exc, "message", None) or exc)[:200]})
				continue
			done.append(it)
		items = done
	for it in items:
		it.pop("_use", None)
	return {
		"counts": {
			"rows": len(rows),
			"changed": len(items),
			"unchanged": unchanged,
			"errors": len(errors),
			"error_rows": errors[:ERROR_ROWS_SHOWN],
		},
		"items": items,
	}
