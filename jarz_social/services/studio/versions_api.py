"""Logic behind the ``versions`` endpoint group (API_CONTRACT 3.6): get, add, rate, comment, comments.

Approve, fix, clear_review, ratings and set_meta belong to the next package. The rules (numbering,
immutability, the review fields) stay in the Studio Version controller and ``versions.py``; this module loads,
checks who may do what, calls them and shapes the answer.
"""

from __future__ import annotations

import html

import frappe

from jarz_social.services.studio import actor, lifecycle, notify, paging, ratings
from jarz_social.services.studio import assets as asset_rules
from jarz_social.services.studio import versions as version_rules
from jarz_social.services.studio.errors import (
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioValidationError,
)
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.lookups import bulk, child_rows
from jarz_social.services.studio.wire import comment as comment_wire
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


def add(
	piece_id, kind, media_ids=None, langs=None, frames=None, title=None, rate_prompt=None, tags=None
) -> dict:
	loader = Loader()
	piece = _piece_row(piece_id)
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
	media_ids = _list_of(media_ids, "media_ids")
	frames = _list_of(frames, "frames")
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
	if kind in ("video", "static") and len(media_ids) != 1:
		raise StudioValidationError(f"A {kind} version is one file.", field="media_ids")
	if piece.get("stage") in ("Idea", "Script"):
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
		"media": [
			{"media": m, "lang": (langs[i] if langs and langs[i] else media_rows[m].get("lang")) or None}
			for i, m in enumerate(media_ids)
		],
		"frames": [{"asset": f} for f in frames],
	}
	doc = frappe.get_doc(row)
	doc.insert(ignore_permissions=True)
	_after_added(doc)
	return version_wire_of(doc.name, loader)


def _after_added(doc) -> None:
	"""Tell the lifecycle a cut arrived (it may move the piece to review and clears an imported piece's gate waiver)."""
	lifecycle.on_version_added(doc)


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
	_notify_owner("rated", piece, loader, f"{piece['title']} was rated", f"{int(score)} out of 5")
	return version_wire_of(version_id, loader)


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
	_notify_owner("commented", piece, loader, f"{piece['title']} has a new comment", text[:140])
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
