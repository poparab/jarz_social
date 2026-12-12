"""The ``label_angle_hook`` data job: set the ``angle`` and ``hook`` labels on Studio pieces (Abdelrahman, 12 Dec 2026).

Params: ``rows``, a list of ``{piece_id, angle?, hook?, evidence?}``. Each value must be one of the fixed lists in
``paid_cycle`` (``label_errors``). A field a row leaves out stays as it is. A row that changes nothing is skipped and
counted; a row that cannot be applied (unknown piece, rejected piece, value outside the list, a piece named twice) is
an error, reported in ``counts.error_rows`` and never written.

A preview writes nothing. Apply writes through ``pieces_api.update`` (the same path as ``pieces.update``: the Version
log under the caller's login, the rejected-piece refusal, the label check), so the piece history shows the founder.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import paid_cycle, pieces_api
from jarz_social.services.studio.load import Loader
from jarz_social.services.studio.wire import version as version_wire

PIECE = "Studio Piece"
LABELS = ("angle", "hook")
LABEL_NAMES = {"angle": "Angle", "hook": "Hook"}
EVIDENCE_CHARS = 300
ERROR_ROWS_SHOWN = 100


def item_thumbs(have) -> dict:
	"""``{piece: url}`` for the pieces that have a current version with a file."""
	loader = Loader()
	versions = loader.bulk("Studio Version", [r.get("current_version") for r in have.values()], version_wire.VERSION_FIELDS)
	media = loader.thumbs(list(versions.values()))
	out = {}
	for pid, r in have.items():
		m = media.get(r.get("current_version")) if r.get("current_version") else None
		url = (m or {}).get("thumb_url") or (m or {}).get("feed_url") or (m or {}).get("poster_url") or (m or {}).get("url")
		if url:
			out[pid] = url
	return out


def _clean_row(row):
	"""``(piece_id, wanted, evidence, error)`` for one input row."""
	if not isinstance(row, dict):
		return None, {}, "", "A row must be an object with piece_id, angle and hook."
	piece_id = str(row.get("piece_id") or "").strip()
	if not piece_id:
		return None, {}, "", "piece_id is needed."
	wanted = {}
	for f in LABELS:
		v = row.get(f)
		if v is None:
			continue
		v = str(v).strip()
		if not v:
			return piece_id, {}, "", f"{f} cannot be blank: leave it out to keep it."
		wanted[f] = v
	if not wanted:
		return piece_id, {}, "", "Give an angle, a hook or both."
	errors = paid_cycle.label_errors(wanted.get("angle"), wanted.get("hook"))
	if errors:
		return piece_id, {}, "", errors[0]
	return piece_id, wanted, str(row.get("evidence") or "").strip()[:EVIDENCE_CHARS], None


def run(dry_run: bool, rows=None, **_params) -> dict:
	rows = rows or []
	cleaned = [(i, *_clean_row(r)) for i, r in enumerate(rows)]
	ids = sorted({pid for _, pid, _, _, err in cleaned if pid and not err})
	have = {}
	if ids:
		for r in frappe.get_all(PIECE, filters={"name": ["in", ids]}, fields=["name", "title", "angle", "hook", "stage", "archived", "current_version"], limit_page_length=len(ids) + 1):
			have[r["name"]] = r
	items, errors, unchanged, seen = [], [], 0, set()
	for _i, pid, wanted, evidence, err in cleaned:
		if not err and pid in seen:
			err = "This piece is named twice; the first row counts."
		if not err:
			cur = have.get(pid)
			if cur is None or cur.get("archived"):
				err = "There is no such piece."
			elif cur.get("stage") == "Rejected":
				err = "The piece is Rejected and takes no change."
		if err:
			errors.append({"piece_id": pid or "", "error": err})
			continue
		seen.add(pid)
		cur = have[pid]
		new = {f: wanted.get(f, cur.get(f) or None) for f in LABELS}
		change = {f: v for f, v in wanted.items() if (cur.get(f) or None) != v}
		if not change:
			unchanged += 1
			continue
		items.append(
			{
				"id": pid,
				"piece_id": pid,
				"title": cur.get("title") or pid,
				"angle_was": cur.get("angle") or None,
				"hook_was": cur.get("hook") or None,
				"angle": new["angle"],
				"hook": new["hook"],
				"evidence": evidence or None,
				"thumb": None,
				"changes": [
					{"field": f, "label": LABEL_NAMES[f], "was": cur.get(f) or None, "now": v} for f, v in change.items()
				],
				"_change": change,
			}
		)
	thumbs = item_thumbs({it["piece_id"]: have[it["piece_id"]] for it in items}) if items else {}
	for it in items:
		it["thumb"] = thumbs.get(it["piece_id"])
	if not dry_run:
		done = []
		for it in items:
			try:
				pieces_api.update(it["piece_id"], dict(it["_change"]))
			except (frappe.ValidationError, frappe.DoesNotExistError, frappe.PermissionError) as exc:
				errors.append({"piece_id": it["piece_id"], "error": str(getattr(exc, "message", None) or exc)[:200]})
				continue
			done.append(it)
		items = done
	for it in items:
		it.pop("_change", None)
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
