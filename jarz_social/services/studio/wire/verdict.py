"""Verdict and VerdictBrief (API_CONTRACT 2.3). DB: Studio Verdict (``judged_by`` is the wire ``by``; the
fixes are the child rows of ``fixes``) and the stored ``verdict_*`` copy on Studio Piece."""

from __future__ import annotations

from jarz_social.services.studio.fixlines import fix_line
from jarz_social.services.studio.wire._fmt import iso_date, text_or_none

VERDICT_FIELDS = [
	"name", "piece", "version", "phase", "verdict", "sell", "pct", "conf", "judged_on", "batch", "why", "stops",
	"stale", "judged_by", "legacy_label", "creation",
]  # fmt: skip

# A verdict migrated from an item body has only the old label.
LEGACY_LABELS = {"Run": "RUN", "Drop": "DROP", "Edit": "FIX", "Hold": "BLOCKED", "Redo": "FIX"}


def _float(value):
	return None if value in (None, "") else float(value)


def label_of(row) -> str | None:
	return row.get("verdict") or LEGACY_LABELS.get(row.get("legacy_label") or "")


def verdict(row, fixes=()) -> dict:
	"""``fixes``: the ``fix`` texts of the child rows in order."""
	return {
		"id": row.get("name"),
		"piece_id": row.get("piece"),
		"version_id": text_or_none(row.get("version")),
		"phase": row.get("phase"),
		"verdict": label_of(row),
		"sell": _float(row.get("sell")),
		"pct": _float(row.get("pct")),
		"conf": text_or_none(row.get("conf")),
		"judged_on": iso_date(row.get("judged_on")),
		"why": text_or_none(row.get("why")),
		"stops": text_or_none(row.get("stops")),
		"fixes": [line for line in (fix_line(f) for f in fixes) if line],
		"stale": bool(row.get("stale")),
		"by": row.get("judged_by") or "claude",
		"batch": text_or_none(row.get("batch")),
	}


def verdict_brief(row) -> dict | None:
	"""``VerdictBrief`` from the newest verdict row of a piece (None when there is none)."""
	if not row:
		return None
	return {
		"label": label_of(row),
		"phase": row.get("phase"),
		"stale": bool(row.get("stale")),
		"sell": _float(row.get("sell")),
		"pct": _float(row.get("pct")),
	}
