"""Studio Idea and Studio Piece field rules (section 4.1, 4.2, 12.1 values).

Pure functions: every one takes plain values or dicts and returns a list of plain-word problems
(empty list = fine). The controllers call them from ``validate`` and throw the messages.

Not here on purpose: the stage-transition service, the gate and restaging (``lifecycle.py`` /
``staging.py``, a later package). ``stage_write_errors`` is the one hook point the controller calls.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from jarz_social.services.studio import words
from jarz_social.services.studio.common import blank, to_date

# Section 12.1: stages in order. Parked is not a stage.
STAGES = ("Idea", "Script", "To shoot", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read")
REJECTED = "Rejected"  # terminal, outside the path (API_CONTRACT 1.13); see rejected.py
ALL_STAGES = STAGES + (REJECTED,)
FORMATS = ("reel", "trial", "static", "carousel", "story")
USES = ("Feed only", "Feed + paid", "Trial only", "Trial + paid", "Paid only", "Stories only")
LABEL_FIELDS = ("format", "use", "persona", "situation", "layer", "level")

IDEA_STATUSES = ("Open", "Kept", "Dropped")

# First stage at which the importer may set legacy_gate_waived (12.1, last bullet; 4.2 field note).
WAIVER_MIN_STAGE = "In review"


# ------------------------------------------------------------------ Piece: use / format


def conflicts_of(fmt: str | None, use: str | None, importing: bool = False) -> list[str]:
	"""Format against use (4.2 validations). ``use`` may be blank until stage Script. Where a piece may go is a
	posting rule: a migrated piece keeps the labels it had (history as it happened)."""
	out: list[str] = []
	if blank(use) or importing:
		return out
	if fmt == "story" and use != "Stories only":
		out.append("A story piece can only be used for Stories only.")
	if use == "Stories only" and fmt != "story":
		out.append("Stories only is only for a story piece.")
	if use == "Paid only" and fmt not in ("static", "carousel"):
		out.append(
			"Paid only is only for a static or a carousel. A reel reaches paid through feed or trial "
			"and its 72-hour read."
		)
	if use in ("Trial only", "Trial + paid") and fmt not in ("reel", "trial"):
		out.append("A trial use is only for a reel or a trial reel.")
	return out


def level_errors(level: Any) -> list[str]:
	if level in (None, ""):
		return []
	try:
		n = int(level)
	except (TypeError, ValueError):
		return ["The awareness level must be a whole number from 1 to 5."]
	if n == 0:
		return []  # Int fields default to 0 when empty; 0 means "not set"
	if not 1 <= n <= 5:
		return ["The awareness level must be from 1 to 5."]
	return []


def launch_errors(kind: str | None, parent_moment: str | None) -> list[str]:
	"""``launch`` must be a launch Moment, the root of its chain (kind launch, nothing above it)."""
	if kind != "launch":
		return ["The launch must be a launch moment."]
	if not blank(parent_moment):
		return ["The launch must be the root launch moment, not one pinned to another moment."]
	return []


def duplicate_flavours(flavours: Iterable[str | None]) -> list[str]:
	seen: set[str] = set()
	out: list[str] = []
	for f in flavours:
		if blank(f):
			continue
		if f in seen and f not in out:
			out.append(f)
		seen.add(f)
	return [f"The flavour {f} is listed more than once." for f in out]


def missing_labels(piece: Mapping[str, Any]) -> list[str]:
	"""Labels the Idea to Script gate needs (12.1). Used by the later lifecycle service, not by validate:
	``use`` may stay blank until stage Script, and migrated pieces keep their old stage as it was."""
	missing = [f for f in LABEL_FIELDS if blank(piece.get(f)) or piece.get(f) == 0]
	if not piece.get("no_flavour") and not [r for r in piece.get("flavours") or [] if not blank(_flavour_of(r))]:
		missing.append("flavours")
	return missing


def _flavour_of(row: Any) -> Any:
	return row.get("flavour") if hasattr(row, "get") else getattr(row, "flavour", None)


# ------------------------------------------------------------------ Piece: parked / waived


def parked_errors(parked: str | None, parked_by: str | None, parked_at: Any) -> list[str]:
	"""``parked`` non-empty = parked, and only with a reason. The by/at pair belongs to a parked piece."""
	if blank(parked) and (not blank(parked_by) or not blank(parked_at)):
		return ["Parked by and parked at need a parked reason. Clear them with the reason, through Unpark."]
	return []


def waiver_errors(stage: str | None, waived: Any, was_waived: Any, importing: bool) -> list[str]:
	"""legacy_gate_waived is set by the importer only, on pieces migrated at In review or later."""
	if not waived:
		return []
	out: list[str] = []
	if not was_waived and not importing:
		out.append("The gate waiver is set only by the migration.")
	if stage == REJECTED:
		return out  # a rejected piece keeps whatever waiver it carried; it can never be used again anyway
	if stage not in STAGES or STAGES.index(stage) < STAGES.index(WAIVER_MIN_STAGE):
		out.append("The gate waiver only applies to a piece migrated at In review or later.")
	return out


# ------------------------------------------------------------------ Piece: stage hook point


def stage_value_errors(stage: str | None) -> list[str]:
	if stage not in STAGES and stage != REJECTED:
		return [f"{stage or 'Blank'} is not a stage. The stages are: " + ", ".join(STAGES) + "."]
	return []


def stage_write_errors(
	before_stage: str | None, after_stage: str | None, is_new: bool, in_service: bool, importing: bool
) -> list[str]:
	"""HOOK POINT for the stage machine (section 12.1).

	Today: a value outside the nine stages is always refused, and a stage cannot change from the form or
	REST (only code that sets ``frappe.flags.in_studio_service`` or the importer may). A new piece starts
	at Idea unless the importer or a service creates it at another stage. The transition rules (gates,
	``restage``, ``move``) are the lifecycle package's: it replaces the body of this function or calls
	it first. Do not add transition logic here.
	"""
	out = stage_value_errors(after_stage)
	if out:
		return out
	if in_service or importing:
		return []
	if is_new and after_stage != "Idea":
		out.append("A new piece starts at Idea. The stage moves through the stage rules, not by typing.")
	elif not is_new and before_stage != after_stage:
		out.append("The stage cannot be typed in. It moves through the stage rules.")
	return out


# ------------------------------------------------------------------ Piece: flavour dates


def flavour_date_problems(
	flavours: Iterable[Mapping[str, Any]], posts: Iterable[Mapping[str, Any]]
) -> list[str]:
	"""Old ``flavour_date_problem`` (4.2): a planned post of the piece may not fall before a flavour is
	out, after it is out until, or while the flavour is paused/coming with no date, unless the post is
	pinned to that flavour's launch Moment.

	flavours: ``{flavour, status, available_from, available_to, launch_moments: [..]}``.
	posts: ``{name, date, moment}`` of the piece's planned (Draft, Checked, Scheduled) posts.
	"""
	out: list[str] = []
	for fl in flavours:
		start, end = to_date(fl.get("available_from")), to_date(fl.get("available_to"))
		pins = set(fl.get("launch_moments") or ())
		for post in posts:
			if post.get("moment") and post.get("moment") in pins:
				continue
			day = to_date(post.get("date"))
			if day is None:
				continue
			who, label = fl.get("flavour"), post.get("name")
			if start is None and fl.get("status") in ("paused", "coming"):
				out.append(words.line("gate.fd_no_date", who=who, status=words.line("fstatus." + str(fl.get("status"))), label=label))
			elif start is not None and day < start:
				out.append(words.line("gate.fd_before", label=label, day=day, who=who, start=start))
			elif end is not None and day > end:
				out.append(words.line("gate.fd_after", label=label, day=day, who=who, end=end))
	return out


# ------------------------------------------------------------------ Idea (4.1)


def idea_errors(
	before: Mapping[str, Any] | None, after: Mapping[str, Any], in_service: bool
) -> list[str]:
	"""Dropped needs a reason; Kept comes only from ``ideas.keep``; a decided idea is read-only."""
	out: list[str] = []
	status = after.get("status") or "Open"
	if status not in IDEA_STATUSES:
		return [f"{status} is not an idea status."]
	if status == "Dropped" and blank(after.get("drop_reason")):
		out.append("Say why the idea is dropped.")
	if status == "Kept" and not in_service:
		out.append("An idea becomes Kept only by keeping it, which creates the piece.")
	if status == "Kept" and blank(after.get("kept_piece")) and in_service:
		out.append("A kept idea needs the piece it became.")
	if before is not None and (before.get("status") or "Open") != "Open" and not in_service:
		changed = [
			k for k, v in after.items()
			if k not in ("modified", "modified_by", "creation", "owner", "idx", "doctype")
			and not isinstance(v, (list, tuple)) and v != before.get(k) and not (blank(v) and blank(before.get(k)))
		]
		if changed:
			out.append("A decided idea is read-only.")
	return out
