"""Approve, Fix and Clear on a Studio Version, and the effects of the review outcome on its Social Posts
(DATA_MODEL 12.1, 12.2, 12.3).

The review fields are saved through the Studio Version controller, the only place the founder check lives.
Then ``apply_effects`` runs: Approved stamps the version's posts and makes them eligible; an outcome that
changes AWAY from Approved takes every not-yet-published post of the version back to Draft with its approval
hash cleared, at once, so nothing posts on a withdrawn approval. Published posts are never touched.

``publishable`` is the single check a publisher passes immediately before posting. It is not wired into the
publisher yet.
"""

from __future__ import annotations

from typing import Any, Mapping

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import campaigns, gate, lifecycle, lifecycle_facts, post_rules, versions, words
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioGateError,
	StudioNotPermittedError,
	StudioValidationError,
)

VERSION = "Studio Version"
POST = "Social Post"
# A post in one of these is history (it went out, or it will not): nothing is checked before publishing any more.
HISTORY_STATUSES = ("Published", "Cancelled")
WITHDRAW_STATUSES = ("Checked", "Scheduled", "Failed")
APPROVE_STATUSES = ("Draft", "Checked", "Scheduled")


# ------------------------------------------------------------------ pure


def is_story_piece(piece: Mapping[str, Any]) -> bool:
	"""A story piece for Stories only: approved by the Story Lead's rule, never by the founder's review."""
	return piece.get("format") == "story" and piece.get("use") == "Stories only"


def approve_state_problems(piece: Mapping[str, Any], version: Mapping[str, Any], current: str | None = None) -> list[dict]:
	"""The review-state part of ``approve_problems``: archived or parked, the piece is In review (or the founder
	is changing his mind on a version he sent back), the version is the current one. No gate.

	``current`` is the name of the piece's current version when the caller knows it; None trusts the version's own
	``is_current``. The screens read this to decide whether a version shows an Approve button."""
	if piece.get("archived"):
		return [gate.problem("archived", "An archived piece cannot be approved.")]
	if piece.get("parked"):
		return [gate.problem("parked", "This piece is parked. Unpark it first.")]
	if is_story_piece(piece) and piece.get("stage") in ("Approved", "Scheduled"):
		# A story is approved by the Story Lead's rule (Script to Approved) and its version never gets a review outcome,
		# so it is never the founder's to approve. Without this every approved story read as "a newer version waiting"
		# and showed an Approve button its machine gate (reading, caption, sell verdict) could never open (PC-01214, 21 Dec 2026).
		return [gate.problem("story_no_review", "A story needs no approval: the Story Lead's rule approved it.")]
	out: list[dict] = []
	changing_mind = version.get("review_outcome") == "Fix" and piece.get("stage") == "To edit"
	# A newer version made after the piece was approved keeps the piece Approved (stage_rules), but its posts move onto
	# it and wait for its approval: without this it could never be approved (PC-00269, 20 Dec 2026).
	newer_on_approved = piece.get("stage") in ("Approved", "Scheduled") and not version.get("review_outcome")
	if piece.get("stage") != "In review" and not changing_mind and not newer_on_approved:
		out.append(gate.problem("not_in_review", "Only a piece In review can be approved."))
	named = version.get("name") if current is None else current
	if named != version.get("name") or not version.get("is_current", True):
		out.append(gate.problem("not_current", "Only the current version can be approved."))
	return out


def approve_problems(piece: Mapping[str, Any], version: Mapping[str, Any], facts: Mapping[str, Any]) -> list[dict]:
	"""What stops the founder approving this version now: the piece is In review (or the founder is changing his
	mind on a version he sent back), the version is the current one, and the machine gate passes now. A piece
	carrying ``legacy_gate_waived`` skips only the attestation and reading checks (see ``gate.gate_problems``)."""
	out = approve_state_problems(piece, version, (facts.get("version") or {}).get("name") or "")
	if piece.get("archived") or piece.get("parked"):
		return out
	checks = gate.gate_check(facts.get("version"), facts)
	if not gate.judged(facts.get("verdict"), (facts.get("version") or {}).get("name")):
		# Review is open (21 Dec 2026): a version can wait here with no verdict yet. Say that, plainly, in place of the sell check.
		checks = [gate.problem("waiting_for_judge", words.line("gate.waiting_judge")) if c["code"] == "gate_sell" else c for c in checks]
	return out + checks


def approve_wire(piece: Mapping[str, Any], version: Mapping[str, Any], facts: Mapping[str, Any]) -> dict:
	"""``{approve_problems: [{code, line}], judged: bool}`` for a review row or item (contract 1.23): what stops Approve
	now, from the same ``approve_problems`` Approve runs (empty = Approve is allowed), and whether a final, not stale
	verdict exists for the current version. An older version only carries the state problems (it cannot be approved)."""
	current = facts.get("version") or {}
	is_current = bool(version.get("is_current", True)) and (not current or current.get("name") == version.get("name"))
	if is_current:
		problems = approve_problems(piece, version, facts)
	else:
		problems = approve_state_problems(piece, version, current.get("name") or "")
	return {
		"approve_problems": [{"code": p["code"], "line": p["message"]} for p in problems],
		"judged": bool(is_current and gate.judged(facts.get("verdict"), version.get("name"))),
	}


def fix_problems(piece: Mapping[str, Any], reason: str | None, published: bool) -> list[dict]:
	out: list[dict] = []
	if blank(reason):
		out.append(gate.problem("reason_needed", "Say why the version is sent back."))
	if piece.get("stage") not in lifecycle.REVIEW_STAGES:
		out.append(gate.problem("not_in_review", "Only a piece In review, Approved or Scheduled can be sent back."))
	if published:
		out.append(gate.problem("locked", "This version is already published, so its review outcome is locked."))
	return out


def publishable(post: Mapping[str, Any], facts: Mapping[str, Any]) -> list[dict]:
	"""Problems that stop a post going out right now; empty = the publisher may post it.

	Checks: Studio is Live; the piece is not parked; the post's version is the current one and its review
	outcome is Approved; the approval hash still matches the content; the machine gate still passes (a piece
	still carrying ``legacy_gate_waived`` skips only the attestation and reading checks). A post with no Studio piece, version or channel is not a
	Studio post and is never affected; a story needs no review outcome.
	"""
	if not post_rules.is_studio_post(post.get("studio_piece"), post.get("studio_version"), post.get("studio_channel")):
		return []
	out: list[dict] = []
	if not facts.get("studio_live"):
		out.append(gate.problem("shadow_mode", words.line("pub.shadow_mode")))
	if post.get("status") not in ("Scheduled", "Publishing"):
		out.append(gate.problem("not_scheduled", words.line("pub.not_scheduled")))
		if post.get("status") in HISTORY_STATUSES:
			return out
	piece = facts.get("piece") or {}
	if piece.get("parked") or piece.get("archived"):
		out.append(gate.problem("parked", words.line("pub.parked")))
	if not post_rules.review_required(post.get("posting_mode"), post.get("studio_channel")):
		return out
	vname = post.get("studio_version")
	pv = facts.get("post_version") or facts.get("version") or {}
	if not vname or pv.get("name") != vname:
		out.append(gate.problem("no_version", words.line("pub.no_version")))
		return out
	if not pv.get("is_current"):
		out.append(gate.problem("not_current", words.line("pub.not_current")))
	approved = pv.get("review_outcome") == "Approved"  # the one source of "approved": what the version's label shows
	if not approved:
		out.append(gate.problem("not_approved", words.line("pub.not_approved")))
	if not post.get("approval_hash") or post.get("approval_hash") != post.get("content_hash"):
		out.append(gate.problem("changed_after_approval", words.line("pub.changed" if approved else "pub.not_approved")))
	if pv.get("name") == (facts.get("version") or {}).get("name"):
		out += gate.gate_check(facts.get("version"), facts)
	return out


# ------------------------------------------------------------------ glue: effects on the posts


def schedule_post(post_name: str, approver: str | None = None) -> None:
	"""A Checked post becomes Scheduled through the Social Post controller, which stamps ``approved_by``,
	``approved_at`` and ``approval_hash`` (the one place that does)."""
	doc = frappe.get_doc(POST, post_name)
	doc.workflow_state = "Scheduled"
	doc.flags.studio_approved_by = approver
	doc.flags.ignore_workflow = True
	doc.save(ignore_permissions=True)


def write_stamp(post_name: str, content_hash: str, approver: str | None, when: Any) -> None:
	"""The three stamp fields of an approved Scheduled post: what was approved (the content hash of what is stored),
	who approved it and when. The one writer for ``stamp_posts`` and the importer."""
	frappe.db.set_value(
		POST,
		post_name,
		{"approved_by": approver, "approved_at": when, "approval_hash": content_hash},
		update_modified=False,
	)


def imported_approver(version: Mapping[str, Any]) -> str | None:
	"""Who approved, as the importer recorded it: the version's reviewer when it has one, else the user of the Studio
	Person named by the old reviewer key, else the user the import runs as (an old reviewer such as the system itself has
	no login, and an approval is never put in the founder's name)."""
	if version.get("reviewed_by"):
		return version["reviewed_by"]
	key = version.get("legacy_reviewed_by")
	if key:
		user = frappe.db.get_value("Studio Person", {"person_key": key}, "user")
		if user:
			return user
	return frappe.session.user


def stamp_imported_posts(post_names) -> dict:
	"""After an import: a post that ``imported_approval_wanted`` (posted by the system) or ``imported_hand_ready_wanted``
	(posted by hand) says the old Studio had approved and planned ends the run exactly as if its version had been
	approved here: ``approval_hash`` is the content hash of what is stored, ``approved_by``
	the old reviewer, ``approved_at`` the old review time (else the post's own creation time). A post that already holds
	that stamp is left alone, so a run that changes nothing writes nothing."""
	out = {"stamped": [], "already": 0, "hand": []}  # "hand": the stamped ones a person posts by hand (also in "stamped")
	for name in post_names:
		post = frappe.db.get_value(
			POST,
			name,
			["status", "posting_mode", "studio_channel", "studio_version", "studio_piece", "content_hash", "approval_hash", "approved_by", "approved_at", "creation"],
			as_dict=True,
		)
		if not post or not post.get("studio_version") or not post.get("content_hash"):
			continue
		ver = (
			frappe.db.get_value(VERSION, post["studio_version"], ["name", "is_current", "review_outcome", "reviewed_by", "reviewed_at", "legacy_reviewed_by"], as_dict=True)
			or {}
		)
		pc = (
			frappe.db.get_value("Studio Piece", post.get("studio_piece"), ["stage", "parked", "archived"], as_dict=True)
			if post.get("studio_piece")
			else None
		) or {}
		facts = dict(
			status=post["status"], posting_mode=post["posting_mode"], studio_channel=post["studio_channel"],
			studio_version=post["studio_version"], version_name=ver.get("name"), review_outcome=ver.get("review_outcome"),
			is_current=ver.get("is_current"), piece_stage=pc.get("stage"), parked=pc.get("parked"), archived=pc.get("archived"),
		)  # fmt: skip
		by_hand = post_rules.imported_hand_ready_wanted(**facts)
		if not (by_hand or post_rules.imported_approval_wanted(**facts)):
			continue
		if post.get("approval_hash") == post["content_hash"] and post.get("approved_by"):
			out["already"] += 1
			continue
		write_stamp(name, post["content_hash"], imported_approver(ver), ver.get("reviewed_at") or post.get("approved_at") or post.get("creation"))
		out["stamped"].append(name)
		if by_hand:
			out["hand"].append(name)
	return out


def stamp_posts(version_name: str, approver: str | None = None) -> dict:
	"""The founder approved: make the version's posts eligible. A Checked post (pre-flight passed) is scheduled
	through the Social Post controller, which stamps ``approved_by``, ``approved_at`` and ``approval_hash``; a
	Scheduled post missing its stamp gets it; a Draft post waits for ``scheduling.advance`` (pre-flight)."""
	out = {"scheduled": [], "stamped": [], "pending": [], "errors": []}
	rows = frappe.get_all(
		POST,
		filters={"studio_version": version_name, "status": ["in", list(APPROVE_STATUSES)]},
		fields=["name", "status", "preflight_ok", "approval_hash", "content_hash"],
		limit_page_length=0,
	)
	for r in rows:
		try:
			if r["status"] == "Scheduled":
				if not r.get("approval_hash") and r.get("content_hash"):
					write_stamp(r["name"], r["content_hash"], approver, frappe.utils.now_datetime())
					out["stamped"].append(r["name"])
			elif r["status"] == "Checked" and r.get("preflight_ok"):
				schedule_post(r["name"], approver)
				out["scheduled"].append(r["name"])
			else:
				out["pending"].append(r["name"])
		except Exception as exc:  # one bad post never stops the others, or the approval
			out["errors"].append({"post": r["name"], "error": str(exc)})
			lifecycle._safe(frappe.log_error, title="Studio approval: post not scheduled", message=frappe.get_traceback())
	return out


ADOPT_STATUSES = ("Draft", "Checked", "Scheduled")


def adopt_superseded_posts(version_name: str) -> dict:
	"""The piece's current version was approved: every not-yet-published post of the piece still tied to an OLDER
	version moves onto it. A post on a superseded version can never go out (``publishable`` needs the current version)
	and ``stamp_posts`` only looks at the approved version's posts, so such a post stayed a Draft forever while the
	piece read Approved: the calendar asked for an approval the piece screen said was given (PC-00387, 20 Dec 2026).

	Saved through the Social Post controller, which rebuilds the post's files from the new version and recomputes its
	hash; the post's own ``on_update`` then hands it to ``scheduling`` (pre-flight, Checked, Scheduled)."""
	out = {"adopted": [], "errors": []}
	ver = frappe.db.get_value(VERSION, version_name, ["piece", "is_current", "review_outcome"], as_dict=True) or {}
	if not ver.get("piece") or not ver.get("is_current") or ver.get("review_outcome") != "Approved":
		return out
	older = [v for v in frappe.get_all(VERSION, filters={"piece": ver["piece"]}, pluck="name", limit_page_length=0) if v != version_name]
	if not older:
		return out
	rows = frappe.get_all(
		POST,
		filters={"studio_piece": ver["piece"], "studio_version": ["in", older], "status": ["in", list(ADOPT_STATUSES)]},
		pluck="name",
		limit_page_length=0,
	)
	for name in rows:
		try:
			doc = frappe.get_doc(POST, name)
			doc.studio_version = version_name
			if doc.workflow_state != "Draft":
				doc.workflow_state = "Draft"  # what was checked or approved was the old version's files
			doc.flags.ignore_workflow = True
			doc.save(ignore_permissions=True)
			out["adopted"].append(name)
		except Exception as exc:  # one bad post never stops the others, or the approval
			out["errors"].append({"post": name, "error": str(exc)})
			lifecycle._safe(frappe.log_error, title="Studio approval: post not moved to the approved version", message=frappe.get_traceback())
	return out


def adopt_all_superseded() -> dict:
	"""Nightly repair: ``adopt_superseded_posts`` for every piece whose current version is Approved and that still has
	an unpublished post on an older version."""
	out = {"adopted": [], "errors": []}
	rows = frappe.db.sql(
		"""select distinct pc.current_version
		from `tabSocial Post` p
		join `tabStudio Piece` pc on pc.name = p.studio_piece
		join `tabStudio Version` cv on cv.name = pc.current_version
		where pc.archived = 0 and ifnull(pc.parked, '') = '' and cv.review_outcome = 'Approved'
		  and p.studio_version is not null and p.studio_version != pc.current_version
		  and p.status in %(statuses)s""",
		{"statuses": ADOPT_STATUSES},
		as_dict=True,
	)
	for r in rows:
		res = adopt_superseded_posts(r["current_version"])
		out["adopted"] += res["adopted"]
		out["errors"] += res["errors"]
	return out


def _withdraw(filters: dict) -> dict:
	out = {"withdrawn": [], "in_flight": []}
	rows = frappe.get_all(
		POST,
		filters={**filters, "status": ["in", list(WITHDRAW_STATUSES) + ["Publishing", "Draft"]]},
		fields=["name", "status", "approval_hash", "approved_by"],
		limit_page_length=0,
	)
	for r in rows:
		if r["status"] == "Publishing":
			out["in_flight"].append(r["name"])
			continue
		if r["status"] == "Draft" and not r.get("approval_hash") and not r.get("approved_by"):
			continue
		frappe.db.set_value(
			POST,
			r["name"],
			{
				"status": "Draft",
				"workflow_state": "Draft",
				"approved_by": None,
				"approved_at": None,
				"approval_hash": None,
				"preflight_ok": 0,
				"studio_fail_kind": "",
			},
		)
		out["withdrawn"].append(r["name"])
	return out


def withdraw_posts(version_name: str) -> dict:
	"""The approval was withdrawn: every not-yet-published post of the version stops being publishable now.
	Checked, Scheduled and Failed posts go back to Draft with the approval cleared; a Publishing post is already
	in flight and is only reported. Published and Cancelled posts are never touched."""
	return _withdraw({"studio_version": version_name})


def withdraw_piece_posts(piece_name: str) -> dict:
	"""The piece went back below Approved (sent back to To edit, or back to review): every not-yet-published post of
	the piece, whatever its version, is no longer approved (API_CONTRACT 1.12). Same rules as ``withdraw_posts``."""
	return _withdraw({"studio_piece": piece_name})


def reset_review(version: Mapping[str, Any] | str | None) -> None:
	"""Clear the review outcome of a version that has not been published (the lead moved the piece back to In
	review). Written at the database level: the controller allows the founder only, and this is the system
	taking the piece back. The posts are withdrawn when the outcome was Approved."""
	name = version if isinstance(version, str) else (version or {}).get("name")
	if not name or versions.is_published(name):
		return
	before = frappe.db.get_value(VERSION, name, "review_outcome")
	if blank(before):
		return
	frappe.db.set_value(
		VERSION,
		name,
		{"review_outcome": "", "review_reason": "", "reviewed_by": None, "reviewed_at": None},
		update_modified=False,
	)
	if before == "Approved":
		withdraw_posts(name)


def apply_effects(version_name: str, before: str | None, approver: str | None = None) -> dict:
	"""After a saved change of the review outcome: stamp or withdraw the posts, then re-stage the piece.
	Idempotent. The Version controller calls it for a change made outside this module."""
	after = frappe.db.get_value(VERSION, version_name, "review_outcome") or ""
	before = before or ""
	posts: dict = {}
	if after == "Approved" and before != "Approved":
		adopted = adopt_superseded_posts(version_name)  # a post left on an older version follows the approved one
		posts = stamp_posts(version_name, approver)
		posts["adopted"], posts["errors"] = adopted["adopted"], posts["errors"] + adopted["errors"]
	elif before == "Approved" and after != "Approved":
		posts = withdraw_posts(version_name)
	stage = lifecycle.on_review_changed(version_name)
	if after == "Fix" and before != "Fix":
		campaigns.on_sent_back(version_name)  # the campaign's round is over (CAMPAIGNS_SPEC, rounds)
	elif after != before:
		campaigns.touch_for_piece(frappe.db.get_value(VERSION, version_name, "piece"))
	return {"posts": posts, "stage": stage}


# ------------------------------------------------------------------ glue: the three actions


def _founder(actor, version=None) -> dict:
	"""The caller may approve, send back or clear this version: the founder any, the Marketing Lead a static's."""
	actor = actor if actor is not None else lifecycle.make_actor()
	fmt = None
	if version is not None:
		vname = version if isinstance(version, str) else (version.get("name") if hasattr(version, "get") else version.name)
		piece = frappe.db.get_value(VERSION, vname, "piece")
		fmt = frappe.db.get_value("Studio Piece", piece, "format") if piece else None
	if not actors.can_approve(lifecycle._roles(actor), fmt):
		raise StudioNotPermittedError("Only the Founder can approve a version or send it back (the Marketing Lead: a static).")
	return actor if isinstance(actor, Mapping) else {"roles": list(actor)}


def _load(version) -> tuple[Any, dict]:
	name = version if isinstance(version, str) else (version.get("name") if hasattr(version, "get") else version.name)
	doc = frappe.get_doc(VERSION, name)
	return doc, lifecycle_facts.piece_dict(doc.piece)


def _save_review(doc, outcome: str, reason: str | None) -> None:
	doc.review_outcome = outcome
	doc.review_reason = reason or ""
	doc.flags.studio_review_handled = True  # the effects run here, not again in the controller
	doc.save()


def approve(version, actor=None) -> dict:
	"""The founder approves the current version of a piece that is In review. Raises ``StudioGateError`` with the
	problems when the machine gate fails now."""
	actor = _founder(actor, version)
	doc, piece = _load(version)
	if doc.review_outcome == "Approved":
		raise StudioAlreadyDoneError(current={"review_outcome": "Approved"})
	facts = lifecycle_facts.load_facts(doc.piece, piece)
	problems = approve_problems(piece, doc.as_dict(), facts)
	if problems:
		raise StudioGateError(problems, message=problems[0]["message"])
	before = doc.review_outcome or ""
	_save_review(doc, "Approved", None)
	res = {"version": doc.name, **apply_effects(doc.name, before, actor.get("user") or frappe.session.user)}
	from jarz_social.services.studio import paid_cycle

	paid_cycle.close_edit_request(doc.piece, doc.name)  # a new approved version returns an "edit asked" piece to Ready (1.15)
	return res


def fix(version, actor=None, reason: str | None = None, ask_ads: bool = False) -> dict:
	"""The founder sends the version back (a reason is required): the piece goes to To edit with the reason on
	the version and on the piece note, and every unpublished post of the version stops being publishable.

	``ask_ads`` (contract 1.15, ``paid.creative_decide`` ask_edit): Ali asks for an edit before ads. The same effects, called
	by the lead (the endpoint has already checked who may), so the founder-only check is skipped."""
	actor = (actor if actor is not None else lifecycle.make_actor()) if ask_ads else _founder(actor, version)
	doc, piece = _load(version)
	problems = fix_problems(piece, reason, versions.is_published(doc.name))
	if doc.review_outcome == "Fix" and (doc.review_reason or "") == (reason or "").strip():
		raise StudioAlreadyDoneError(current={"review_outcome": "Fix"})
	if problems:
		if problems[0]["code"] == "reason_needed":
			raise StudioValidationError(problems[0]["message"], field="reason")
		raise StudioGateError(problems, message=problems[0]["message"])
	before = doc.review_outcome or ""
	_save_review(doc, "Fix", (reason or "").strip())
	return {"version": doc.name, **apply_effects(doc.name, before)}


def clear_review(version, actor=None) -> dict:
	"""The founder takes back his decision: the version waits for review again and the piece is In review."""
	actor = _founder(actor, version)
	doc, piece = _load(version)
	if blank(doc.review_outcome):
		raise StudioAlreadyDoneError(current={"review_outcome": ""})
	if versions.is_published(doc.name):
		raise StudioValidationError("This version is already published, so its review outcome is locked.")
	before = doc.review_outcome or ""
	_save_review(doc, "", None)
	res = apply_effects(doc.name, before)
	if frappe.db.get_value("Studio Piece", doc.piece, "stage") in ("To edit", "Approved", "Scheduled"):
		# undoing a decision: the version is waiting again, so the piece is back in review (an imported piece
		# that carries ``legacy_gate_waived`` would otherwise stay Approved with no outcome)
		piece = lifecycle_facts.piece_dict(doc.piece)
		lifecycle._apply_stage(piece, lifecycle_facts.load_facts(doc.piece, piece), "In review")
		res["stage"] = "In review"
	return {"version": doc.name, **res}
