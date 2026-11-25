"""The current-version rule (DATA_MODEL section 10, ``Studio Version.is_current``). Pure: no Frappe, so the importer's
transforms run it on a PC and the site runs the very same function (``versions.refresh_current``, the derive pass)."""

from __future__ import annotations

from typing import Any, Iterable, Mapping

# is_current skips versions whose tags start with one of these; ``hidden`` never counts for a piece.
NOT_CURRENT_TAG_PREFIXES = ("withdrawn", "retired", "old version")  # a version with no piece
PIECE_NOT_CURRENT_TAG_PREFIXES = ("withdrawn", "retired")  # a version of a piece: a hidden or old-version last version still goes out


def _tag_lines(tags: Any) -> list[str]:
	"""Lower-cased tags, one per line (Small Text) or one per list item."""
	items = tags if isinstance(tags, (list, tuple)) else str(tags or "").splitlines()
	return [str(t).strip().lower() for t in items if str(t).strip()]


def compute_is_current(rows: Iterable[Mapping[str, Any]], piece_owned: bool | None = None) -> str | None:
	"""Name of the current version of one piece, or of one group of versions with no piece.

	``hidden`` means "not shown in the rating feed and the library lists" and never decides which version is current.

	* Versions of a piece (``piece_owned``; when None, true if any row names a ``piece``): the highest ``version_no``
	  none of whose tags starts with Withdrawn or Retired; ties: newest. ``hidden`` and the Old version tag do not matter,
	  because the file a piece sends out is its last version.
	* Versions with no piece (a migrated old creative grouped by ``legacy_group``): the highest ``version_no`` that is
	  not hidden and none of whose tags starts with Withdrawn, Retired or Old version.
	"""
	rows = list(rows)
	if piece_owned is None:
		piece_owned = any(r.get("piece") for r in rows)
	skip = PIECE_NOT_CURRENT_TAG_PREFIXES if piece_owned else NOT_CURRENT_TAG_PREFIXES
	best = None
	best_key = None
	for r in rows:
		if not piece_owned and r.get("hidden"):
			continue
		if any(t.startswith(skip) for t in _tag_lines(r.get("tags"))):
			continue
		key = (int(r.get("version_no") or 0), str(r.get("creation") or ""))
		if best_key is None or key > best_key:
			best, best_key = r.get("name"), key
	return best
