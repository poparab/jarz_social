"""Studio Verdict rules (section 4.7): insert-only sell-judge results.

``mark_stale`` (set by the services when a script or caption changes) is a later package; the
controller already allows ``stale`` to go 0 to 1 and nothing else to change.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from jarz_social.services.studio.common import blank

PHASES = ("script", "final")
VERDICTS = ("RUN", "FIX", "DROP", "BLOCKED")
CONFIDENCE = ("", "low", "medium", "high")
LEGACY_LABELS = ("Run", "Drop", "Edit", "Hold", "Redo")

# Fields a service may still write on an inserted verdict.
MUTABLE_FIELDS = ("stale",)
_META = ("modified", "modified_by", "creation", "owner", "idx", "doctype", "docstatus", "name")


def _score(value: Any) -> float | None:
	"""The score as a number, or None when it is not set. A Float field with no value reads 0, and 0 is not a
	score (the scale is 1 to 5), so 0 means "not set" too."""
	if blank(value):
		return None
	n = float(value)
	return None if n == 0 else n


def verdict_errors(doc: Mapping[str, Any], version_piece: str | None, importing: bool = False) -> list[str]:
	"""Field rules on a new verdict. ``version_piece`` is the piece the linked version belongs to.

	``sell`` and ``pct`` are optional (4.7: only the range is checked when one is given; a BLOCKED script
	verdict has none). A FIX verdict says what to fix: at least one fix line or the "what stops it" text.
	The importer is exempt from the FIX rule (a migrated item label has no lines)."""
	out: list[str] = []
	phase = doc.get("phase")
	if phase not in PHASES:
		out.append("The phase is script or final.")
	if phase == "final" and blank(doc.get("version")) and not importing:  # a link the old data may lack
		out.append("A final verdict needs the version it judged.")
	if phase == "script" and not blank(doc.get("version")):
		out.append("A script verdict has no version.")
	if not blank(doc.get("version")) and version_piece is not None and version_piece != doc.get("piece"):
		out.append("The version does not belong to this piece.")
	label = doc.get("verdict")
	if blank(label):
		if blank(doc.get("legacy_label")):
			out.append("A verdict is RUN, FIX, DROP or BLOCKED.")
	elif label not in VERDICTS:
		out.append(f"{label} is not a verdict. Use RUN, FIX, DROP or BLOCKED.")
	sell = _score(doc.get("sell"))
	if sell is not None and not 1 <= sell <= 5:
		out.append("The sell score is from 1 to 5.")
	if not blank(doc.get("pct")) and not 0 <= float(doc.get("pct")) <= 100:
		out.append("The percent is from 0 to 100.")
	if label == "FIX" and not importing:
		has_line = any(not blank(f) for f in doc.get("fixes") or ())
		if not has_line and blank(doc.get("stops")):
			out.append("A FIX verdict says what to fix: add a fix line, or write what stops it.")
	if (doc.get("conf") or "") not in CONFIDENCE:
		out.append("Confidence is low, medium or high.")
	return out


def change_errors(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
	"""A saved verdict is immutable except ``stale``, which only ever goes 0 to 1."""
	out: list[str] = []
	for k in set(before) | set(after):
		if k in _META or k in MUTABLE_FIELDS:
			continue
		b, a = before.get(k), after.get(k)
		if blank(b) and blank(a):
			continue
		if b != a:
			out.append("A verdict is never edited. Judge again for a new verdict.")
			break
	if before.get("stale") and not after.get("stale"):
		out.append("A stale verdict stays stale.")
	return out


def latest(verdicts: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
	"""Newest verdict of a piece: ``judged_on`` desc, then creation desc."""
	if not verdicts:
		return None
	return max(verdicts, key=lambda v: (str(v.get("judged_on") or ""), str(v.get("creation") or "")))
