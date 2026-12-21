"""The Studio Piece lifecycle (DATA_MODEL 12.1, SYSTEM_DESIGN 3 and 7). The only module that changes ``stage``.

Pure first (``allowed_moves``, ``move_problems``, ``derive_stage``: plain dicts in, plain answers out), thin
Frappe glue second (``move``, ``restage``, ``park``, ``unpark`` and the hooks other packages call).

Manual moves are listed in ``MOVES`` and gated by ``gate.gate_problems``. The system moves forward on its own
through ``restage``, which recomputes the stage from the facts and never from what a caller says; every hook
(``on_shot_ticked``, ``on_version_added``, ``on_review_changed``, ``on_post_changed``, ``on_post_published``,
``on_read_filed``) only finds the piece and calls it, so each is idempotent and safe to call repeatedly. A
parked or archived piece never moves. Notifications never break a transition.

Actor: a dict ``{"roles": [...], "person": <Studio Person key>, "user": <login>}`` (a bare list of roles also
works); ``make_actor()`` builds it from the session.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterable, Mapping

import frappe
from frappe.utils import now_datetime

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import rejected
from jarz_social.services.studio import flags, gate, lifecycle_facts, notify, stored_lines, words
from jarz_social.services.studio.stage_rules import _idx, _step, derive_stage  # noqa: F401  (the pure rule lives there)
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import StudioGateError, StudioNotPermittedError, StudioValidationError

PIECE = "Studio Piece"
STAGES = gate.STAGES
AUTO_STAGES = gate.AUTO_STAGES
REVIEW_STAGES = ("In review", "Approved", "Scheduled")

# (from, to, who): who is "script" (Founder, Lead, Claude, the owner), "review" (Founder, Lead) or "story"
# (the Story Lead). Approve and fix are not here: they are the founder's actions (``approval.py``).
MOVES = (
	("Idea", "Script", "script"),
	("Script", "To shoot", "review"),
	("Script", "To edit", "review"),  # a piece that needs no shoot; needs a stored reason
	("Script", "Approved", "story"),  # a story piece for Stories only, from the Story Lead
	("To edit", "In review", "review"),  # "Send to review"; the system also does it by itself
	("In review", "Idea", "review"),
	("In review", "Script", "review"),
	("In review", "To shoot", "review"),
	("Approved", "In review", "review"),
	("Scheduled", "In review", "review"),
	("Posted", "In review", "review"),
	("Read", "In review", "review"),
)


# ------------------------------------------------------------------ the actor


def make_actor(user: str | None = None) -> dict:
	"""The caller as a plain dict (session user by default)."""
	return {"user": user or frappe.session.user, "roles": actors.user_roles(user), "person": actors.person_for_user(user)}


def _roles(actor) -> set:
	if isinstance(actor, Mapping):
		return set(actor.get("roles") or ())
	return set(actor or ())


def _person(actor):
	return actor.get("person") if isinstance(actor, Mapping) else None


def _can(who: str, piece: Mapping[str, Any], actor) -> bool:
	roles = _roles(actor)
	reviewer = actors.can_review(roles)
	if who == "review":
		return reviewer
	if who == "script":
		owner = bool(piece.get("assignee")) and piece.get("assignee") == _person(actor)
		return reviewer or actors.is_service(roles) or owner
	if who == "story":
		return actors.STORY_LEAD in roles
	return False


def _published(facts: Mapping[str, Any] | None) -> bool:
	return any(p.get("status") == "Published" for p in (facts or {}).get("posts") or ())


# ------------------------------------------------------------------ pure: allowed moves


def allowed_moves(piece: Mapping[str, Any], actor, facts: Mapping[str, Any] | None = None) -> list[dict]:
	"""The manual actions this caller may make on the piece now: ``{action, to, reason_required}``.

	``action`` is move, approve, fix, park or unpark. This lists what the role and the stage allow; whether the
	gate passes is ``move_problems`` / ``gate.gate_problems`` (the screens show it as ``next_gate``).
	"""
	if piece.get("archived") or piece.get("stage") == rejected.REJECTED:
		return []
	roles = _roles(actor)
	reviewer = actors.can_review(roles)
	if piece.get("parked"):
		return [{"action": "unpark", "to": None, "reason_required": False}] if reviewer else []
	stage = piece.get("stage")
	out: list[dict] = []
	for frm, to, who in MOVES:
		if frm != stage or not _can(who, piece, actor):
			continue
		if (frm, to) == ("Script", "Approved") and not (piece.get("format") == "story" and piece.get("use") == "Stories only"):
			continue
		if (frm, to) == ("Script", "To edit") and piece.get("route") == "Real shoot":
			continue
		if frm in ("Posted", "Read") and _published(facts):
			continue
		out.append({"action": "move", "to": to, "reason_required": (frm, to) == ("Script", "To edit")})
	if actors.can_approve(roles, piece.get("format")):  # the Marketing Lead: a static (21 Dec 2026)
		if stage == "In review":
			out.append({"action": "approve", "to": "Approved", "reason_required": False})
		if stage in REVIEW_STAGES and not _published(facts):
			out.append({"action": "fix", "to": "To edit", "reason_required": True})
	if reviewer:
		out.append({"action": "park", "to": None, "reason_required": True})
	return out


def move_kind(frm: str, to: str) -> str:
	"""``back`` when ``to`` lies before ``frm`` on the path, else ``forward``."""
	return "back" if STAGES.index(to) < STAGES.index(frm) else "forward"


def move_needs(frm: str, to: str, reason_required: bool = False) -> str:
	"""``MoveNeeds`` of a manual move: ``skip_shoot_reason`` (Script to To edit), ``reason`` (a move back, or any
	move ``allowed_moves`` marks ``reason_required``), else an empty string. The one place this rule lives."""
	if (frm, to) == ("Script", "To edit"):
		return "skip_shoot_reason"
	if reason_required or move_kind(frm, to) == "back":
		return "reason"
	return ""


def move_problems(piece: Mapping[str, Any], to_stage: str, actor, facts: Mapping[str, Any] | None = None) -> list[dict]:
	"""Everything that stops this caller moving the piece to ``to_stage`` by hand; empty = allowed."""
	facts = facts or {}
	stage = piece.get("stage")
	if stage == rejected.REJECTED:
		return [rejected.problem()]
	if piece.get("archived"):
		return [gate.problem("archived", words.line("gate.archived_move"))]
	if piece.get("parked"):
		return [gate.problem("parked", words.line("gate.parked"))]
	entry = next((m for m in MOVES if m[0] == stage and m[1] == to_stage), None)
	if entry is None:
		if to_stage in AUTO_STAGES:
			return [gate.problem("comes_by_itself", words.line("gate.auto." + to_stage))]
		if to_stage == "Approved":
			return [gate.problem("comes_by_itself", words.line("gate.auto.Approved"))]
		return [gate.problem("no_such_move", words.line("gate.no_such_move", stage=words.term("stage", stage), to=words.term("stage", to_stage)))]
	if not _can(entry[2], piece, actor):
		return [gate.problem("not_permitted", words.line("gate.not_permitted"))]
	if stage in ("Posted", "Read") and _published(facts):
		return [gate.problem("already_posted", words.line("gate.already_posted"))]
	return gate.gate_problems(piece, to_stage, facts)


# ------------------------------------------------------------------ pure: the stage from the facts


# ------------------------------------------------------------------ glue: writing


@contextmanager
def service_flag():
	"""Set ``in_studio_service`` for the block (the Piece controller refuses a typed stage without it)."""
	prev = getattr(frappe.flags, flags.SERVICE_FLAG, False)
	setattr(frappe.flags, flags.SERVICE_FLAG, True)
	try:
		yield
	finally:
		setattr(frappe.flags, flags.SERVICE_FLAG, prev)


def _write_piece(piece_name: str, values: Mapping[str, Any]) -> None:
	with service_flag():
		doc = frappe.get_doc(PIECE, piece_name)
		for k, v in values.items():
			doc.set(k, v)
		doc.save(ignore_permissions=True)


def _title(piece: Mapping[str, Any]) -> str:
	return piece.get("title") or piece.get("name") or "A piece"


def _safe(fn, *args, **kwargs):
	"""Notifications never break a transition."""
	try:
		return fn(*args, **kwargs)
	except Exception:
		try:
			frappe.log_error(title="Studio lifecycle notification failed", message=frappe.get_traceback())
		except Exception:
			pass
		return None


def _notify_stage_change(piece: Mapping[str, Any], old: str, new: str, facts: Mapping[str, Any]) -> None:
	name = piece.get("name")
	ver = facts.get("version") or {}
	vname = ver.get("name")
	if new == "In review":
		_safe(
			notify.notify,
			"version_waiting",
			lifecycle_facts.users_with_role(actors.FOUNDER),
			words.line("note.ready", title=_title(piece)),
			words.line("note.ready_body"),
			("Studio Version", vname) if vname else (PIECE, name),
			f"/inbox/approve/{vname}" if vname else f"/pieces/{name}",
		)
	elif new == "To edit" and old in REVIEW_STAGES:
		reason = ver.get("review_reason") or ""
		_safe(
			notify.notify,
			"sent_back",
			lifecycle_facts.owner_users(dict(piece)),
			words.line("note.sent_back", title=_title(piece)),
			reason,
			(PIECE, name),
			f"/pieces/{name}",
		)


def _apply_stage(piece: dict, facts: dict, new: str, extra: Mapping[str, Any] | None = None) -> None:
	old = piece.get("stage")
	values: dict = {"stage": new}
	ver = facts.get("version") or {}
	if new == "To edit" and old in REVIEW_STAGES and ver.get("review_outcome") == "Fix":
		made = words.line("piece.sent_back_line", reason=ver.get("review_reason") or "")
		line = stored_lines.plain_text(made)  # the English line as it was always stored; its key goes beside the note
		note = piece.get("note") or ""
		if line not in note.splitlines():
			values["note"] = (note + "\n" if note else "") + line
			values["note_lines_json"] = stored_lines.add_to_map(piece.get("note_lines_json"), made, values["note"])
		values["legacy_gate_waived"] = 0  # the founder's send-back is a move
	values.update(extra or {})
	_write_piece(piece["name"], values)
	if old in ("Approved", "Scheduled") and new in STAGES and STAGES.index(new) < STAGES.index("Approved"):
		from jarz_social.services.studio import approval

		_safe(approval.withdraw_piece_posts, piece["name"])  # an approved post of a piece that is not approved any more goes back to Draft
	_safe(_notify_stage_change, piece, old, new, facts)


# ------------------------------------------------------------------ glue: the automatic moves


def restage(piece_name: str) -> str | None:
	"""Recompute the stage from the facts and write it when it differs. Returns the new stage, or None when
	nothing moved. Idempotent; a parked or archived piece does not move."""
	piece = lifecycle_facts.piece_dict(piece_name)
	if piece.get("archived") or piece.get("parked") or piece.get("stage") == rejected.REJECTED:
		return None
	facts = lifecycle_facts.load_facts(piece_name, piece)
	new = derive_stage(piece, facts)
	if new == piece.get("stage"):
		return None
	_apply_stage(piece, facts, new)
	return new


def _name(doc_or_name) -> str | None:
	if doc_or_name is None or isinstance(doc_or_name, str):
		return doc_or_name
	return doc_or_name.get("name") if hasattr(doc_or_name, "get") else getattr(doc_or_name, "name", None)


def _field(doc_or_name, fieldname: str, doctype: str):
	if doc_or_name is None:
		return None
	if isinstance(doc_or_name, str):
		return frappe.db.get_value(doctype, doc_or_name, fieldname)
	v = doc_or_name.get(fieldname) if hasattr(doc_or_name, "get") else getattr(doc_or_name, fieldname, None)
	if v is None and getattr(doc_or_name, "name", None):
		return frappe.db.get_value(doctype, doc_or_name.name, fieldname)
	return v


def _shot_pieces(shot) -> list[str]:
	if isinstance(shot, str):
		rows = frappe.get_all("Studio Shot Piece", filters={"parent": shot, "parenttype": "Studio Shot"}, pluck="piece", limit_page_length=0)
	else:
		rows = [r.get("piece") for r in shot.get("pieces") or []]
	return [p for p in dict.fromkeys(rows) if p]


def on_shot_ticked(shot) -> list[str]:
	"""A shot was ticked (or un-ticked): every piece it serves is re-staged (all shots filmed: To shoot to
	To edit). Returns the pieces that moved."""
	return [p for p in _shot_pieces(shot) if restage(p)]


def verify_stage(piece_name: str) -> dict | None:
	"""Verify-only: ``{"piece", "stage", "derived"}`` when the facts call for another stage than the stored one, else
	None. Writes nothing and notifies nobody (the importer reports disagreements instead of changing them). A parked
	or archived piece never disagrees."""
	piece = lifecycle_facts.piece_dict(piece_name)
	if piece.get("archived") or piece.get("parked") or piece.get("stage") == rejected.REJECTED:
		return None
	facts = lifecycle_facts.load_facts(piece_name, piece)
	new = derive_stage(piece, facts)
	return None if new == piece.get("stage") else {"piece": piece_name, "stage": piece.get("stage"), "derived": new}


def _restage_of(piece_name) -> str | None:
	return restage(piece_name) if piece_name else None  # a post with no Studio piece is none of the Studio's business


def fire(hook, doc) -> None:
	"""The ONE caller of the ``on_*`` hooks: the DocType controllers (``after_insert`` / ``on_update``) call this and
	nothing else does. Skipped under the importer flag (an import never restages through the hooks; the importer
	verifies stages in a pass of its own). A hook failure is logged and never breaks the save."""
	if flags.importing():
		return None
	try:
		return hook(doc)
	except Exception:
		frappe.log_error(title=f"Studio lifecycle hook {getattr(hook, '__name__', 'hook')} failed", message=frappe.get_traceback())
		return None


def on_version_added(version) -> str | None:
	"""A version (and its verdict, attestations and slot, whichever arrives last) can put the piece In review;
	the founder is told when it does. A new version ends an imported piece's gate waiver: from now on the full
	gate applies to it."""
	piece_name = _field(version, "piece", "Studio Version")
	if piece_name and not flags.importing() and frappe.db.get_value(PIECE, piece_name, "legacy_gate_waived"):
		_write_piece(piece_name, {"legacy_gate_waived": 0})
	return _restage_of(piece_name)


def on_verdict_added(verdict) -> str | None:
	"""A verdict arriving after the version can be the last condition."""
	return _restage_of(_field(verdict, "piece", "Studio Verdict"))


def on_gate_check_added(check) -> str | None:
	"""An attestation arriving last can be the last condition."""
	return _restage_of(_field(check, "piece", "Studio Gate Check"))


def on_review_changed(version) -> str | None:
	"""The founder approved, sent back or cleared the review of a version: Approved (or Scheduled when it
	already has a dated post), Fix back to To edit with the reason, cleared back to In review."""
	piece_name = _field(version, "piece", "Studio Version")
	moved = restage(piece_name) if piece_name else None
	if _name(version):
		from jarz_social.services.studio import scheduling

		_safe(scheduling.request_for_version, _name(version))  # Draft posts of an approved version move on by themselves
	return moved


def on_post_changed(post) -> str | None:
	"""A post was given, changed or lost its slot: an approved piece becomes Scheduled, and goes back to
	Approved when its last slot is removed. A dated Draft post is also handed to ``scheduling`` (a background job)."""
	piece_name = _field(post, "studio_piece", "Social Post")
	moved = restage(piece_name) if piece_name else None
	if _name(post):
		from jarz_social.services.studio import scheduling

		_safe(scheduling.request, _name(post))
	return moved


def on_post_published(post) -> str | None:
	"""A post went out: the piece is Posted; the founder and lead are told (in the app)."""
	piece_name = _field(post, "studio_piece", "Social Post")
	moved = restage(piece_name) if piece_name else None
	if _name(post):
		_safe(_tell_post_published, _name(post), piece_name)
	return moved


def _tell_post_published(post_name: str, piece_name: str | None) -> None:
	title = frappe.db.get_value(PIECE, piece_name, "title") if piece_name else post_name
	users = lifecycle_facts.users_with_role(actors.FOUNDER) + lifecycle_facts.users_with_role(actors.LEAD)
	notify.notify(
		"post_published",
		list(dict.fromkeys(users)),
		words.line("note.post_out", title=title or post_name),
		"",
		("Social Post", post_name),
		f"/calendar/post/{post_name}",
	)


def on_read_filed(post) -> str | None:
	"""The 72-hour read of a post was filed: the piece is Read."""
	return _restage_of(_field(post, "studio_piece", "Social Post"))


# ------------------------------------------------------------------ glue: the manual moves


def move(piece_name: str, to_stage: str, actor=None, reason: str | None = None) -> str:
	"""A person's move through the Piece controller (with the service flag). Raises ``StudioGateError`` with the
	problems when the gate refuses, ``StudioNotPermittedError`` when the role may not make the move. A piece
	imported with ``legacy_gate_waived`` keeps the flag (a new version clears it), except when it moves below In
	review, where the flag cannot stand. Returns the stage
	the piece ends at (the system may carry it on, e.g. To shoot to To edit)."""
	actor = actor if actor is not None else make_actor()
	piece = lifecycle_facts.piece_dict(piece_name)
	facts = lifecycle_facts.load_facts(piece_name, piece)
	facts["reason"] = reason
	problems = move_problems(piece, to_stage, actor, facts)
	if any(p["code"] == "not_permitted" for p in problems):
		raise StudioNotPermittedError(problems[0]["message"])
	old = piece["stage"]
	needs = move_needs(old, to_stage) if old in STAGES and to_stage in STAGES else ""
	if needs == "reason" and not problems and blank(reason):
		raise StudioValidationError("Give a reason so the creator knows why it moved back.", field="reason")
	if problems:
		raise StudioGateError(problems, message=problems[0]["message"])
	extra: dict = {}
	if (old, to_stage) == ("Script", "To edit"):
		extra["skip_shoot_reason"] = reason
	if needs == "reason":
		line = f"Moved back to {to_stage}: {reason.strip()}"
		note = piece.get("note") or ""
		if line not in note.splitlines():
			extra["note"] = (note + "\n" if note else "") + line
	if piece.get("legacy_gate_waived") and STAGES.index(to_stage) < STAGES.index("In review"):
		extra["legacy_gate_waived"] = 0
	if to_stage == "In review" and old in ("Approved", "Scheduled"):
		from jarz_social.services.studio import approval

		approval.reset_review(facts.get("version"))
		ver = dict(facts.get("version") or {})
		ver["review_outcome"] = ""
		facts["version"] = ver
	_apply_stage(piece, facts, to_stage, extra)
	restage(piece_name)
	return frappe.db.get_value(PIECE, piece_name, "stage")


def advance_finished_file(piece_name: str, actor=None, reason: str | None = None) -> str:
	"""A finished static or carousel the service files on an Idea or a Script goes straight to To edit: there is no
	shoot to wait for. It is the Script to To edit move written the way ``move`` writes it (``_apply_stage``: the
	stage and ``skip_shoot_reason`` in one save, so the piece's history and the notifications are the same), for
	the service only. The sell verdict is not asked here: it comes with the version, and the To edit to In review
	rule asks for it. A parked or archived piece, a Real shoot route and a piece with shots stay refused."""
	actor = actor if actor is not None else make_actor()
	if not actors.is_service(_roles(actor)):
		raise StudioNotPermittedError()
	if blank(reason):
		raise StudioValidationError("Say why the shoot is skipped.", field="reason")
	piece = lifecycle_facts.piece_dict(piece_name)
	facts = lifecycle_facts.load_facts(piece_name, piece)
	finished = piece.get("format") in ("static", "carousel") or (piece.get("format") in ("reel", "trial") and piece.get("campaign"))
	if piece.get("stage") not in ("Idea", "Script") or not finished:
		raise StudioValidationError(
			"Only a static or a carousel, or a campaign's reel or trial, on an idea or a script goes to To edit this way.", field="piece_id"
		)
	if piece.get("archived"):
		problems = [gate.problem("archived", words.line("gate.archived_move"))]
	elif piece.get("parked"):
		problems = [gate.problem("parked", words.line("gate.parked"))]
	elif piece.get("route") == "Real shoot" or any(not s.get("archived") for s in facts.get("shots") or ()):
		problems = [gate.problem("needs_shoot", words.line("gate.needs_shoot", a=words.term("stage", "To shoot"), b=words.term("stage", "To edit")))]
	else:
		problems = []
	if problems:
		raise StudioGateError(problems, message=problems[0]["message"])
	_apply_stage(piece, facts, "To edit", {"skip_shoot_reason": reason})
	restage(piece_name)
	return frappe.db.get_value(PIECE, piece_name, "stage")


# Data jobs that may approve a story for Stories only from Idea or Script (Abdelrahman, 20 Dec 2026: "build the
# stories_load job"). Each is registered in ``data_jobs``; nothing else reaches this move.
STORY_APPROVING_JOBS = ("stories_load",)


def story_job_problems(piece: Mapping[str, Any], facts: Mapping[str, Any]) -> list[dict]:
	"""What stops a data job approving this story from Idea or Script: the Story Lead's own rule (a story for Stories
	only, a current version with frames, no post By system, ``gate.approval_problems``) and the Block requirements
	of Approved. The script gate of Idea to Script is not asked: a finished story has no script to write."""
	if piece.get("stage") == rejected.REJECTED:
		return [rejected.problem()]
	if piece.get("archived"):
		return [gate.problem("archived", words.line("gate.archived_move"))]
	if piece.get("parked"):
		return [gate.problem("parked", words.line("gate.parked"))]
	if piece.get("stage") not in ("Idea", "Script"):
		return [gate.problem("no_such_move", words.line("gate.no_such_move", stage=words.term("stage", piece.get("stage")), to=words.term("stage", "Approved")))]
	out = gate.approval_problems({**dict(piece), "stage": "Script"}, facts)
	out += gate.requirement_problems(piece, "Approved", facts)
	return out


def approve_story_by_job(piece_name: str, job: str, reason: str, actor=None) -> str:
	"""A registered data job approves a story for Stories only from Idea or Script: the Story Lead's Script to Approved
	move, made by the job. Written the way ``move`` writes a move (``_apply_stage``: one save, so the piece's history
	and the notifications are the same), with a line in the piece's note naming the job and the reason. Only the
	studio-bot or the founder may run it. Returns the stage the piece ends at."""
	actor = actor if actor is not None else make_actor()
	if job not in STORY_APPROVING_JOBS:
		raise StudioNotPermittedError(f"{job} may not approve a story.")
	roles = _roles(actor)
	if not (actors.is_service(roles) or actors.is_founder(roles)):
		raise StudioNotPermittedError()
	if blank(reason):
		raise StudioValidationError("Say why the story is approved.", field="reason")
	piece = lifecycle_facts.piece_dict(piece_name)
	facts = lifecycle_facts.load_facts(piece_name, piece)
	problems = story_job_problems(piece, facts)
	if problems:
		raise StudioGateError(problems, message=problems[0]["message"])
	line = f"Approved by the {job} job: {reason.strip()}"
	note = piece.get("note") or ""
	extra: dict = {}
	if line not in note.splitlines():
		extra["note"] = (note + "\n" if note else "") + line
	_apply_stage(piece, facts, "Approved", extra)
	restage(piece_name)
	return frappe.db.get_value(PIECE, piece_name, "stage")


def park(piece_name: str, reason: str, actor=None) -> None:
	"""Take the piece off the path without deleting it (a reason is required)."""
	actor = actor if actor is not None else make_actor()
	if not actors.can_review(_roles(actor)):
		raise StudioNotPermittedError()
	rejected.refuse_if_rejected(piece_name)
	if blank(reason):
		raise StudioValidationError("Say why the piece is parked.", field="reason")
	_write_piece(
		piece_name,
		{"parked": reason, "parked_by": _person(actor) or (actor.get("user") if isinstance(actor, Mapping) else None), "parked_at": now_datetime()},
	)


def unpark(piece_name: str, actor=None) -> str | None:
	"""Put a parked piece back on the path; the stage is re-derived from the facts. Returns the new stage."""
	actor = actor if actor is not None else make_actor()
	if not actors.can_review(_roles(actor)):
		raise StudioNotPermittedError()
	rejected.refuse_if_rejected(piece_name)
	_write_piece(piece_name, {"parked": None, "parked_by": None, "parked_at": None})
	return restage(piece_name)
