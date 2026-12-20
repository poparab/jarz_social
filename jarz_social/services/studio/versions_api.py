"""Logic behind the ``versions`` endpoint group (API_CONTRACT 3.6): get, add, rate, comment, comments, approve, fix,
clear_review, ratings and set_meta. The rules (numbering, immutability, the review fields) stay in the Studio
Version controller and ``versions.py``; the review outcome and its effects on the posts (and the notices) stay
in ``approval.py``; this module loads, checks who may do what, calls them and shapes the answer.
"""

from __future__ import annotations

import html

import frappe

from jarz_social.services.studio import actor, approval, blocked_terms, campaigns, gate, lifecycle, notify, paging, ratings, words
from jarz_social.services.studio.publish import story_bake
from jarz_social.services.studio import assets as asset_rules
from jarz_social.services.studio import flags as flags_rules
from jarz_social.services.studio import rejected
from jarz_social.services.studio import versions as version_rules
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioGateError,
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioStaleError,
	StudioValidationError,
)
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.lookups import bulk, child_rows
from jarz_social.services.studio.timefmt import parse_dt
from jarz_social.services.studio.wire import comment as comment_wire
from jarz_social.services.studio.wire import rating as rating_wire
from jarz_social.services.studio.wire import version as version_wire

VERSION = "Studio Version"
PEOPLE_ROLES = (actor.FOUNDER, actor.LEAD, actor.CREATOR, actor.STORY_LEAD)
MAX_COMMENT = 2000
LANGS = ("en", "ar")


def _version_row(version_id) -> dict:
	rows = frappe.get_all(
		VERSION, filters={"name": version_id}, fields=version_wire.VERSION_FIELDS, limit_page_length=1
	)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def _piece_row(name) -> dict:
	rows = frappe.get_all(
		"Studio Piece",
		filters={"name": name},
		fields=[
			"name",
			"title",
			"format",
			"stage",
			"use",
			"parked",
			"assignee",
			"assignee_team",
			"owner",
			"current_version",
		],
		limit_page_length=1,
	)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def version_wire_of(version_id, loader: Loader | None = None) -> dict:
	loader = loader or Loader()
	row = _version_row(version_id)
	return loader.versions([row])[0]


def get(version_id) -> dict:
	return version_wire_of(version_id)


# ---- add -------------------------------------------------------------------------------------


def _list_of(value, field, what="a list"):
	if value is None:
		return []
	if not isinstance(value, list):
		raise StudioValidationError(f"{field} must be {what}.", field=field)
	return value


def _variant_args(piece_id, variant_group, lang) -> tuple[str | None, str | None]:
	"""``variant_group`` (optional, text) and ``lang`` (optional, ar or en). A group holds versions of one piece only."""
	if lang is not None and not isinstance(lang, str):
		raise StudioValidationError("lang is ar or en.", field="lang")
	lang = (lang or "").strip().lower() or None
	if lang not in (None, *LANGS):
		raise StudioValidationError("lang is ar or en.", field="lang")
	if variant_group is not None and not isinstance(variant_group, str):
		raise StudioValidationError("variant_group must be text.", field="variant_group")
	group = (variant_group or "").strip() or None
	if group and len(group) > 140:
		raise StudioValidationError("variant_group is at most 140 characters.", field="variant_group")
	if group:
		other = get_all(VERSION, filters={"variant_group": group, "piece": ["!=", piece_id]}, fields=["name"])
		if other:
			raise StudioValidationError("That variant group belongs to another piece.", field="variant_group")
	return group, lang


def add(
	piece_id, kind, media_ids=None, langs=None, frames=None, title=None, rate_prompt=None, tags=None,
	variant_group=None, lang=None,
) -> dict:
	loader = Loader()
	piece = _piece_row(piece_id)
	rejected.refuse_if_rejected(piece_id)  # no new version for a rejected piece (API_CONTRACT 1.13)
	if (
		actor.CREATOR in loader.roles
		and not actor.can_review(loader.roles)
		and actor.STORY_LEAD not in loader.roles
	):
		if not loader.is_mine(piece):
			raise StudioNotPermittedError("You can only add a version to your own pieces.")
	story_errors = version_rules.scope_errors(loader.roles, piece.get("format"))
	if story_errors:
		raise StudioNotPermittedError(story_errors[0])
	if kind not in version_rules.KINDS:
		raise StudioValidationError("kind must be video, static, carousel or story.", field="kind")
	if blocked_terms.found(title):
		raise StudioValidationError(words.line("piece.title_blocked", term=blocked_terms.found(title).strip()), field="title")
	group, version_lang = _variant_args(piece_id, variant_group, lang)
	media_ids = _list_of(media_ids, "media_ids")
	frames, frame_lines = story_bake.split_frames(_list_of(frames, "frames"))
	langs = _list_of(langs, "langs")
	if any(not isinstance(m, str) for m in media_ids) or any(not isinstance(f, str) for f in frames):
		raise StudioValidationError("Ids must be text.", field="frames" if frames else "media_ids")
	if langs and len(langs) != len(media_ids):
		raise StudioValidationError("langs must have one entry for each file.", field="langs")
	if any(x not in (None, "") + LANGS for x in langs):
		raise StudioValidationError("Each language is en, ar or null.", field="langs")
	for err in version_rules.kind_errors(piece.get("format"), kind, len(media_ids), len(frames), False):
		low = err.lower()
		raise StudioValidationError(
			err, field="frames" if "frame" in low else "media_ids" if "file" in low else "kind"
		)
	for err in version_rules.file_count_errors(kind, len(media_ids), langs):
		raise StudioValidationError(err, field="media_ids")
	if piece.get("stage") in ("Idea", "Script") and not flags_rules.early_story_allowed(piece.get("format"), piece.get("use")):
		raise StudioValidationError(
			"A version can be added from To shoot on, not while the piece is still an idea or a script.",
			field="piece_id",
		)
	media_rows = bulk("Studio Media", media_ids, ["kind", "lang"])
	missing = [m for m in media_ids if m not in media_rows]
	if missing:
		raise StudioValidationError(
			"These files are not uploaded: " + ", ".join(missing) + ".", field="media_ids"
		)
	if kind != "story":
		want = "video" if kind == "video" else "image"
		wrong = [m for m in media_ids if media_rows[m].get("kind") != want]
		if wrong:
			raise StudioValidationError(f"A {kind} version takes {want} files.", field="media_ids")
	asset_rows = bulk(
		"Studio Asset", frames, ["title", "kind", "consent_status", "consent_scope", "archived"]
	)
	missing = [f for f in frames if f not in asset_rows]
	if missing:
		raise StudioValidationError(
			"These story frames do not exist: " + ", ".join(missing) + ".", field="frames"
		)
	for f in frames:
		asset = asset_rows[f]
		for err in asset_rules.placement_errors(asset, in_frame=True, piece_use=piece.get("use")):
			raise StudioValidationError(err, field="frames")
	if media_ids:
		customer = get_all(
			"Studio Asset",
			filters={"media": ["in", media_ids], "kind": asset_rules.CUSTOMER},
			fields=["name", "title", "kind", "consent_status", "consent_scope"],
		)
		for asset in customer:
			for err in asset_rules.placement_errors(asset, in_frame=False, piece_use=piece.get("use")):
				raise StudioValidationError(err, field="media_ids")
	tag_list = [str(t).strip() for t in _list_of(tags, "tags") if str(t).strip()]
	row = {
		"doctype": VERSION,
		"piece": piece_id,
		"kind": kind,
		"title": (title or "").strip() or None,
		"rate_prompt": (rate_prompt or "").strip() or None,
		"tags": "\n".join(tag_list) or None,
		"variant_group": group,
		"lang": version_lang,
		"round": campaigns.round_for_piece(piece_id),  # the campaign's current round, blank without a campaign
		"media": [
			{"media": m, "lang": (langs[i] if langs and langs[i] else media_rows[m].get("lang")) or None}
			for i, m in enumerate(media_ids)
		],
		"frames": [
			{"asset": f, "overlay_text": frame_lines[i]["overlay_text"] or None, "overlay_small": frame_lines[i]["overlay_small"] or None}
			for i, f in enumerate(frames)
		],
	}
	doc = frappe.get_doc(row)
	with flags_rules.version_add():  # a finished file may enter the Library only here
		doc.insert(ignore_permissions=True)
	return version_wire_of(doc.name, loader)


# ---- rate ------------------------------------------------------------------------------------


def _notify_owner(event, piece, loader, title, body) -> None:
	person = piece.get("assignee")
	if not person or person == loader.me:
		return
	user = frappe.db.get_value("Studio Person", person, "user")
	if user:
		notify.notify(
			event, [user], title, body, doc=("Studio Piece", piece["name"]), route=f"/pieces/{piece['name']}"
		)


def rate(version_id, score, comment=None) -> dict:
	loader = Loader()
	row = _version_row(version_id)
	piece = _piece_row(row["piece"])
	errors = ratings.score_errors(score)
	if errors:
		raise StudioValidationError(errors[0], field="score")
	if not loader.me:
		raise StudioValidationError(
			"Your login is not linked to a Studio person, so you cannot rate.", field="version_id"
		)
	if piece.get("stage") in ("Idea", "Script") or not (row.get("rating_open")):
		if not frappe.db.exists("Studio Rating", ratings.rating_name(version_id, None, loader.me)):
			raise StudioValidationError("This one is not open to rate.", field="version_id")
	text = (comment or "").strip() or None
	ratings.rate("version", version_id, loader.me, int(score), text)
	_notify_owner("rated", piece, loader, words.line("note.rated", title=piece["title"]), words.line("note.rated_body", score=int(score)))
	return version_wire_of(version_id, loader)


RATE_DEFER = "Studio Rate Defer"


def rate_defer(version_id, undo=False) -> dict:
	"""Park a version out of the caller's Rate queue without rating it ("not rated"), or take it back with ``undo``. Only
	the caller's own queue changes: the version, its ratings and everyone else's queue stay as they were. Doing it twice,
	or undoing what was not deferred, is a no-op."""
	loader = Loader()
	row = _version_row(version_id)
	if not loader.me:
		raise StudioValidationError("Your login is not linked to a Studio person, so you cannot rate.", field="version_id")
	name = f"{row['name']}::{loader.me}"
	if undo:
		if frappe.db.exists(RATE_DEFER, name):
			frappe.delete_doc(RATE_DEFER, name, ignore_permissions=True, force=True)
		return {"version_id": row["name"], "deferred": False}
	if frappe.db.exists("Studio Rating", ratings.rating_name(row["name"], None, loader.me)):
		raise StudioValidationError("You already rated this one.", field="version_id")
	if not frappe.db.exists(RATE_DEFER, name):
		frappe.get_doc(
			{"doctype": RATE_DEFER, "version": row["name"], "person": loader.me, "deferred_at": loader.now}
		).insert(ignore_permissions=True)
	return {"version_id": row["name"], "deferred": True}


# ---- comments --------------------------------------------------------------------------------


def _frame_row(version_id, position):
	"""The child-row name of frame ``position`` (1-based) of a story version."""
	frames = child_rows("Studio Version Frame", VERSION, [version_id], version_wire.FRAME_ROW_FIELDS).get(
		version_id, []
	)
	if not 1 <= position <= len(frames):
		raise StudioValidationError("This version has no such frame.", field="frame")
	return frames[position - 1]["name"]


def comment(version_id, body, frame=None) -> dict:
	loader = Loader()
	row = _version_row(version_id)
	piece = _piece_row(row["piece"])
	text = str(body or "").strip()
	if not text:
		raise StudioValidationError("Write a comment first.", field="body")
	if len(text) > MAX_COMMENT:
		raise StudioValidationError(f"A comment is at most {MAX_COMMENT} characters.", field="body")
	frame_name = None
	if frame is not None:
		if row.get("kind") != "story":
			raise StudioValidationError("Only a story version has frames.", field="frame")
		frame_name = _frame_row(version_id, int(frame))
	doc = frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Comment",
			"reference_doctype": VERSION,
			"reference_name": version_id,
			"content": html.escape(text),
			"comment_email": loader.user,
			"comment_by": (loader.people.user(loader.user) or {}).get("full_name") or loader.user,
			"studio_frame": frame_name,
		}
	)
	doc.insert(ignore_permissions=True)
	version_rules.lock(version_id)
	_notify_owner("commented", piece, loader, words.line("note.commented", title=piece["title"]), text[:140])
	positions = {frame_name: int(frame)} if frame_name else {}
	count = frappe.db.count(
		"Comment", {"reference_doctype": VERSION, "reference_name": version_id, "comment_type": "Comment"}
	)
	return comment_wire.comment_result(comment_wire.comment(doc.as_dict(), loader.people, positions), count)


def comments(version_id, frame=None, limit=None, after=None) -> dict:
	loader = Loader()
	_version_row(version_id)
	filters = {"reference_doctype": VERSION, "reference_name": version_id, "comment_type": "Comment"}
	if frame is not None:
		filters["studio_frame"] = _frame_row(version_id, int(frame))
	page = paging.page(
		"Comment",
		filters=filters,
		fields=comment_wire.COMMENT_FIELDS,
		limit=limit,
		after=after,
		order=("creation", "asc"),
	)
	return {"items": loader.comments(page["items"], version_id), "next": page["next"]}


# ---- review: approve, fix, clear_review ----------------------------------------------------------


def _check_stale(row, base_modified, loader) -> None:
	"""The caller's ``modified`` is older than the stored one: answer STALE with the fresh Version."""
	if base_modified is None or row.get("modified") is None:
		return
	if parse_dt(row["modified"]).replace(microsecond=0) > parse_dt(base_modified).replace(microsecond=0):
		raise StudioStaleError(version_wire_of(row["name"], loader))


def _review_guard(version_id, base_modified, loader, *, current_only=False) -> dict:
	"""What every review call checks first: the version exists, the copy is not stale, and no post of it has
	gone out (then the outcome is locked for everyone: ALREADY_DONE with the fresh Version)."""
	row = _version_row(version_id)
	rejected.refuse_if_rejected(row.get("piece"))  # no approval, fix or cleared review on a rejected piece (API_CONTRACT 1.13)
	_check_stale(row, base_modified, loader)
	if version_rules.is_published(version_id):
		raise StudioAlreadyDoneError(current=version_wire_of(version_id, loader))
	if current_only and not row.get("is_current"):
		raise StudioGateError(
			[gate.problem("not_current", "Only the current version of a piece can be reviewed.")],
			message="Only the current version of a piece can be reviewed.",
		)
	return row


def _done(version_id, loader, call):
	"""Run an ``approval`` call; its ALREADY_DONE carries the fresh Version, not the bare outcome."""
	try:
		call()
	except StudioAlreadyDoneError:
		raise StudioAlreadyDoneError(current=version_wire_of(version_id, loader)) from None
	return version_wire_of(version_id, loader)


def approve(version_id, base_modified=None) -> dict:
	loader = Loader()
	row = _review_guard(version_id, base_modified, loader)
	if row.get("review_outcome") == "Approved":
		raise StudioAlreadyDoneError(current=version_wire_of(version_id, loader))
	return _done(version_id, loader, lambda: approval.approve(version_id, loader.actor))


def fix(version_id, reason=None, base_modified=None) -> dict:
	loader = Loader()
	row = _version_row(version_id)
	if not (reason or "").strip():
		raise StudioValidationError("Say why the version is sent back so the creator knows what to fix.", field="reason")
	_review_guard(version_id, base_modified, loader, current_only=True)
	if row.get("review_outcome") == "Fix" and (row.get("review_reason") or "").strip() == reason.strip():
		raise StudioAlreadyDoneError(current=version_wire_of(version_id, loader))
	return _done(version_id, loader, lambda: approval.fix(version_id, loader.actor, reason))


def clear_review(version_id, base_modified=None) -> dict:
	loader = Loader()
	row = _review_guard(version_id, base_modified, loader, current_only=True)
	if not (row.get("review_outcome") or "").strip():
		raise StudioAlreadyDoneError(current=version_wire_of(version_id, loader))
	return _done(version_id, loader, lambda: approval.clear_review(version_id, loader.actor))


# ---- ratings ---------------------------------------------------------------------------------


def ratings_of(version_id) -> dict:
	"""``RatingsResult``: the stats (with who is still to rate) and every rating of the version, newest first."""
	loader = Loader()
	_version_row(version_id)
	rows = get_all("Studio Rating", filters={"version": version_id}, fields=rating_wire.RATING_FIELDS)
	return rating_wire.result(rows, loader.people)


# ---- set_meta ----------------------------------------------------------------------------------

AD_ROUTES = ("ads + feed", "ad only", "feed only", "hold", "off")
META_FIELDS = version_rules.LOCK_FREE_FIELDS  # rating_open hidden ad_route theme tags team_note rate_prompt
META_FLAGS = ("rating_open", "hidden")
META_LIMIT = 2000


def _meta_values(fields) -> dict:
	if not isinstance(fields, dict) or not fields:
		raise StudioValidationError("Say which fields to change.", field="fields")
	unknown = [k for k in fields if k not in META_FIELDS]
	if unknown:
		raise StudioValidationError(
			"These fields cannot be changed here: " + ", ".join(sorted(unknown)) + ".", field="fields"
		)
	out: dict = {}
	for key, value in fields.items():
		if key in META_FLAGS:
			if isinstance(value, bool) or value in (0, 1):
				out[key] = int(bool(value))
			else:
				raise StudioValidationError(f"{key} must be true or false.", field="fields")
		elif key == "ad_route":
			if value in (None, ""):
				out[key] = None
			elif value in AD_ROUTES:
				out[key] = value
			else:
				raise StudioValidationError("ad_route must be one of: " + ", ".join(AD_ROUTES) + ".", field="fields")
		elif key == "tags":
			if value is None:
				out[key] = None
			elif isinstance(value, list) and all(isinstance(t, str) for t in value):
				out[key] = "\n".join(t.strip() for t in value if t.strip()) or None
			else:
				raise StudioValidationError("tags must be a list of text.", field="fields")
		else:
			if value is not None and not isinstance(value, str):
				raise StudioValidationError(f"{key} must be text.", field="fields")
			text = (value or "").strip()
			if len(text) > META_LIMIT:
				raise StudioValidationError(f"{key} is at most {META_LIMIT} characters.", field="fields")
			out[key] = text or None
	return out


def set_meta(version_id, fields, base_modified=None) -> dict:
	"""The only fields that may change after a version is locked (``versions.LOCK_FREE_FIELDS``)."""
	loader = Loader()
	row = _version_row(version_id)
	values = _meta_values(fields)
	_check_stale(row, base_modified, loader)
	doc = frappe.get_doc(VERSION, version_id)
	for key, value in values.items():
		doc.set(key, value)
	doc.save(ignore_permissions=True)
	if {"hidden", "tags"} & set(values):
		version_rules.refresh_current(row["piece"])  # a hidden or Withdrawn version stops being the current one
	return version_wire_of(version_id, loader)
