"""Rejected (API_CONTRACT 1.13): a terminal stage of a piece, separate from archived and parked.

A piece the founder will never use is rejected with a reason so it cannot be used by chance. A rejected piece:

* never gets a post or a slot, a new version, an ad queue entry, an approval, a sell verdict or a gate check, and never
  moves to another stage (only the founder un-rejects it, with a reason);
* has its unpublished posts Cancelled, with the reason;
* stays linked to Social Ads only as history (it is never "ready for ads");
* sends its source Library files to Retired;
* is hidden by default on every list, board, calendar and search (the apps fold it under "Rejected · N").

The pure part (messages, who may, which post and file states change) is first; the Frappe glue is last. Every
controller that could write to a rejected piece calls ``refuse_if_rejected`` (the guard of last resort); the services
call it earlier so the person gets the plain gate answer.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import flags, gate, words
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import StudioGateError, StudioNotPermittedError, StudioValidationError

PIECE = "Studio Piece"
REJECTED = "Rejected"
UNREJECT_FLAG = "in_studio_unreject"
CODE = "rejected"
KEEP_POST_STATUSES = ("Published", "Cancelled")  # history: never touched
CANCEL_REASON = "The piece was rejected: {reason}"
RETIRED = "Retired"

# What a rejected piece refuses, in the words of the refusal ("A rejected piece cannot get <what>.").
BLOCKED = (
	"a post or a slot", "a new version", "an ad queue entry", "an approval", "a sell verdict", "a gate check",
	"a move to another stage", "a change",
)


# ------------------------------------------------------------------ pure


def is_rejected_stage(stage: Any) -> bool:
	return stage == REJECTED


def reason_errors(reason: Any, verb: str = "rejected") -> list[str]:
	return [] if not blank(reason) else [f"Say why the piece is {verb}."]


def post_ids_to_cancel(posts: Iterable[Mapping[str, Any]]) -> list[str]:
	"""The posts of the piece that have not gone out and are not already closed: these are Cancelled."""
	return [p["name"] for p in posts if (p.get("status") or p.get("workflow_state")) not in KEEP_POST_STATUSES]


def asset_names_to_retire(assets: Iterable[Mapping[str, Any]]) -> list[str]:
	return [a["name"] for a in assets if a.get("status") != RETIRED]


def problem() -> dict:
	return gate.problem(CODE, words.line("gate.rejected"))


def stage_change_errors(before_stage: str | None, after_stage: str | None, in_unreject: bool, importing: bool) -> list[str]:
	"""A piece never leaves Rejected except through ``unreject`` (the founder, with a reason)."""
	if importing or before_stage != REJECTED or after_stage == REJECTED or in_unreject:
		return []
	return [words.plain(words.line("gate.rejected"))]


# ------------------------------------------------------------------ glue: guards


def piece_is_rejected(piece_name: str | None) -> bool:
	return bool(piece_name) and frappe.db.get_value(PIECE, piece_name, "stage") == REJECTED


def refuse_if_rejected(piece_name: str | None) -> None:
	"""Controller guard: the document being saved belongs to a rejected piece. The importer is never stopped."""
	if flags.importing() or not piece_is_rejected(piece_name):
		return
	raise StudioGateError([problem()], message=words.plain(words.line("gate.rejected")))


def gate_problems_if_rejected(piece: Mapping[str, Any]) -> list[dict]:
	return [problem()] if piece.get("stage") == REJECTED else []


# ------------------------------------------------------------------ glue: reject and un-reject


def _roles(actor) -> set:
	return set(actor.get("roles") or ()) if isinstance(actor, Mapping) else set(actor or ())


def _write(piece_name: str, values: Mapping[str, Any], unreject: bool = False) -> None:
	from jarz_social.services.studio import lifecycle

	prev = getattr(frappe.flags, UNREJECT_FLAG, False)
	setattr(frappe.flags, UNREJECT_FLAG, unreject)
	try:
		lifecycle._write_piece(piece_name, values)
	finally:
		setattr(frappe.flags, UNREJECT_FLAG, prev)


def _cancel_posts(piece_name: str, reason: str) -> list[str]:
	rows = frappe.get_all(
		"Social Post", filters={"studio_piece": piece_name}, fields=["name", "status", "workflow_state"], limit_page_length=0
	)
	done = []
	for name in post_ids_to_cancel(rows):
		doc = frappe.get_doc("Social Post", name)
		doc.set("skip_reason", (CANCEL_REASON.format(reason=reason))[:140])
		doc.set("workflow_state", "Cancelled")
		doc.set("status", "Cancelled")
		doc.flags.ignore_workflow = True
		doc.save(ignore_permissions=True)
		done.append(name)
	return done


def _source_assets(piece_name: str) -> list[dict]:
	"""The Library files a piece's versions are made of: the file behind each version media, and each story frame."""
	versions = frappe.get_all("Studio Version", filters={"piece": piece_name}, pluck="name", limit_page_length=0)
	if not versions:
		return []
	media = frappe.get_all(
		"Studio Version Media", filters={"parent": ["in", versions], "parenttype": "Studio Version"}, pluck="media", limit_page_length=0
	)
	frames = frappe.get_all(
		"Studio Version Frame", filters={"parent": ["in", versions], "parenttype": "Studio Version"}, pluck="asset", limit_page_length=0
	)
	out: dict[str, dict] = {}
	if media:
		for a in frappe.get_all("Studio Asset", filters={"media": ["in", sorted(set(media))]}, fields=["name", "status"], limit_page_length=0):
			out[a["name"]] = a
	if frames:
		for a in frappe.get_all("Studio Asset", filters={"name": ["in", sorted(set(frames))]}, fields=["name", "status"], limit_page_length=0):
			out[a["name"]] = a
	return list(out.values())


def _retire_assets(piece_name: str, actor) -> list[str]:
	from frappe.utils import now_datetime

	done = []
	for name in asset_names_to_retire(_source_assets(piece_name)):
		doc = frappe.get_doc("Studio Asset", name)
		doc.status = RETIRED
		doc.status_by = actor.get("person") if isinstance(actor, Mapping) else None
		doc.status_at = now_datetime()
		doc.save(ignore_permissions=True)
		done.append(name)
	return done


def reject(piece_name: str, reason: str, actor=None, by_service: bool = False) -> dict:
	"""Founder or Lead: the piece will never be used. Returns what changed (the posts cancelled, the files retired).

	``by_service`` is ``service.piece_reject`` (API_CONTRACT 1.20): the caller must then be the service login (role V),
	and that call has already refused a Scheduled, Posted or Read piece and a piece with a live post."""
	from frappe.utils import now_datetime

	from jarz_social.services.studio import lifecycle

	actor = actor if actor is not None else lifecycle.make_actor()
	allowed = actors.is_service(_roles(actor)) if by_service else actors.can_review(_roles(actor))
	if not allowed:
		raise StudioNotPermittedError()
	errors = reason_errors(reason)
	if errors:
		raise StudioValidationError(errors[0], field="reason")
	row = frappe.db.get_value(PIECE, piece_name, ["stage", "archived", "note", "note_lines_json"], as_dict=True) or {}
	if row.get("stage") == REJECTED:
		from jarz_social.services.studio.errors import StudioAlreadyDoneError

		raise StudioAlreadyDoneError()
	why = str(reason).strip()
	person = actor.get("person") if isinstance(actor, Mapping) else None
	note = row.get("note") or ""
	line = f"Rejected: {why}"
	_write(
		piece_name,
		{
			"stage": REJECTED,
			"rejected_reason": why,
			"rejected_by": person or (actor.get("user") if isinstance(actor, Mapping) else None),
			"rejected_at": now_datetime(),
			"parked": None, "parked_by": None, "parked_at": None,
			"note": (note + "\n" if note else "") + line,
		},
	)
	posts = _cancel_posts(piece_name, why)
	retired = _retire_assets(piece_name, actor)
	return {"posts_cancelled": posts, "assets_retired": retired}


def unreject(piece_name: str, reason: str, actor=None) -> str | None:
	"""The founder only, with a reason: the piece goes back to the stage its facts call for (Idea when it has none)."""
	from jarz_social.services.studio import lifecycle

	actor = actor if actor is not None else lifecycle.make_actor()
	if not actors.is_founder(_roles(actor)):
		raise StudioNotPermittedError()
	errors = reason_errors(reason, "un-rejected")
	if errors:
		raise StudioValidationError(errors[0], field="reason")
	row = frappe.db.get_value(PIECE, piece_name, ["stage", "note", "current_version"], as_dict=True) or {}
	if row.get("stage") != REJECTED:
		from jarz_social.services.studio.errors import StudioAlreadyDoneError

		raise StudioAlreadyDoneError()
	note = row.get("note") or ""
	back = "Idea" if blank(row.get("current_version")) else "In review"
	_write(
		piece_name,
		{
			"stage": back, "rejected_reason": None, "rejected_by": None, "rejected_at": None,
			"note": (note + "\n" if note else "") + f"Un-rejected: {str(reason).strip()}",
		},
		unreject=True,
	)
	return back


# ------------------------------------------------------------------ pure: a post of a rejected piece


PLANNED_STATES = ("Draft", "Checked", "Scheduled")


def post_errors(is_new: bool, before: Mapping[str, Any] | None, after: Mapping[str, Any]) -> list[str]:
	"""A post may not be created for, moved to, given a slot of, or put back to planned on a rejected piece. Closing it
	(Cancelled) and the publisher's own writes (Publishing, Published, Failed) stay possible: they are history."""
	before = before or {}
	moved = (
		is_new
		or (before.get("studio_piece") or None) != (after.get("studio_piece") or None)
		or str(before.get("slot_time") or "") != str(after.get("slot_time") or "")
		or (after.get("workflow_state") in PLANNED_STATES and before.get("workflow_state") != after.get("workflow_state"))
	)
	return [words.plain(words.line("gate.rejected"))] if moved else []
