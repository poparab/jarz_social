"""Ideas and pieces written by ``studio-bot`` (API_CONTRACT 3.18): ``ideas_propose`` and ``piece_upsert``.

Both call the services the app's own endpoints use (``ideas`` helpers, ``pieces_api.create`` / ``update`` /
``assign``) and add only what is the bot's: an idea's ``source`` is ``claude``, a piece is found by its key. A
piece is never given a stage here: it starts at Idea and the lifecycle moves it.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import ideas as idea_service
from jarz_social.services.studio import pieces_api
from jarz_social.services.studio.errors import StudioNotFoundError, StudioValidationError
from jarz_social.services.studio.service_common import (
	MAX_IDEAS,
	as_object,
	need,
	reason_of,
	rows,
	savepoint,
	text,
)

IDEA, PIECE = "Studio Idea", "Studio Piece"
IDEA_KEYS = ("title", "title_ar", "hook", "format", "angle", "flavour_ids", "source_reference_id", "external_key")
# What ``piece_upsert`` may write: what ``pieces.update`` may, plus what a new piece starts with.
CREATE_KEYS = (
	"title", "title_ar", "format", "use", "persona", "situation", "layer", "level", "series", "flavour_ids",
	"no_flavour", "route", "lane", "note", "due_date", "assignee", "assignee_team",
)  # fmt: skip
ASSIGN_KEYS = ("assignee", "assignee_team")
PIECE_KEYS = tuple(dict.fromkeys((*pieces_api.UPDATABLE, *CREATE_KEYS)))


def _norm(title) -> str:
	return " ".join(str(title or "").lower().split())


# ---- ideas -----------------------------------------------------------------------------------


def ideas_propose(ideas) -> dict:
	"""New Open ideas from Claude. A title already on an idea (any status) or already in this call is skipped and
	listed; so is a row that fails its checks. ``external_key`` has no column of its own, so it only dedupes
	inside one call; the title is the key across calls."""
	items = rows(ideas, "ideas", MAX_IDEAS)
	known = {_norm(r["title"]): r["name"] for r in frappe.get_all(IDEA, fields=["name", "title"], limit_page_length=0)}
	keys: set[str] = set()
	created: list[str] = []
	skipped: list[dict] = []
	for i, item in enumerate(items):
		title = ext = None
		try:
			with savepoint(f"svc_idea_{i}"):
				item = as_object(item, "ideas")
				title = need(item.get("title"), "title")
				extra = sorted(set(item) - set(IDEA_KEYS))
				if extra:
					raise StudioValidationError(
						"These fields are not part of an idea: " + ", ".join(extra) + ".", field="ideas"
					)
				ext = text(item.get("external_key"))
				if ext and ext in keys:
					skipped.append({"index": i, "reason": f"DUPLICATE: external_key {ext} is already in this call."})
					continue
				if _norm(title) in known:
					skipped.append(
						{"index": i, "reason": f"DUPLICATE: an idea with this title already exists ({known[_norm(title)]})."}
					)
					continue
				name = _insert_idea(item, title)
		except Exception as exc:  # noqa: BLE001 - one bad row never costs the others
			skipped.append({"index": i, "reason": reason_of(exc)})
			continue
		known[_norm(title)] = name
		if ext:
			keys.add(ext)
		created.append(name)
	return {
		"created": idea_service._hydrate([idea_service._row(n) for n in created]) if created else [],
		"skipped": skipped,
	}


def _insert_idea(item: dict, title: str) -> str:
	ref = text(item.get("source_reference_id"))
	if ref and not frappe.db.exists("Studio Reference", ref):
		raise StudioValidationError("This reference does not exist.", field="source_reference_id")
	doc = frappe.get_doc(
		{
			"doctype": IDEA,
			"title": title,
			"title_ar": text(item.get("title_ar")),
			"hook": text(item.get("hook")),
			"format": idea_service._check_format(item.get("format")),
			"angle": text(item.get("angle")),
			"source": "claude",
			"source_reference": ref,
			"flavours": idea_service._flavour_rows(idea_service._check_flavours(item.get("flavour_ids"))),
			"raised_by": None,
			"status": "Open",
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


# ---- pieces ----------------------------------------------------------------------------------


def _find(piece_id, source_key) -> str | None:
	"""The piece by id, else by its key (``source_key``, or the old ``cx-NNN`` kept in ``legacy_id``)."""
	if piece_id:
		found = frappe.get_all(PIECE, filters={"name": piece_id}, fields=["name", "archived"], limit_page_length=1)
		if not found or found[0].get("archived"):
			raise StudioNotFoundError()
		return found[0]["name"]
	for field in ("source_key", "legacy_id"):
		found = frappe.get_all(PIECE, filters={field: source_key}, fields=["name", "archived"], limit_page_length=1)
		if found:
			if found[0].get("archived"):
				raise StudioNotFoundError()
			return found[0]["name"]
	return None


def piece_upsert(piece_id, source_key, fields) -> dict:
	"""Create a piece at Idea, or change one: a script change marks its old script verdict stale (that is
	``pieces_api.update``). The format of a piece never changes, and no stage can be sent."""
	fields = as_object(fields, "fields")
	if "stage" in fields:
		raise StudioValidationError("The service never sets a stage: the lifecycle moves the piece.", field="fields")
	extra = sorted(set(fields) - set(PIECE_KEYS))
	if extra:
		raise StudioValidationError("These cannot be changed here: " + ", ".join(extra) + ".", field="fields")
	key = text(source_key)
	piece_id = text(piece_id)
	if not piece_id and not key:
		raise StudioValidationError("Give piece_id, or a source_key so a repeat finds the same piece.", field="source_key")
	name = _find(piece_id, key)
	if name is None:
		need(fields.get("title"), "fields")
		need(fields.get("format"), "fields")
		made = pieces_api.create({k: fields[k] for k in CREATE_KEYS if k in fields})
		name = made["id"]
		frappe.db.set_value(PIECE, name, "source_key", key, update_modified=False)
		rest = {k: fields[k] for k in pieces_api.UPDATABLE if k in fields and k not in CREATE_KEYS}
		return pieces_api.update(name, rest) if rest else made
	if fields.get("format") and fields["format"] != frappe.db.get_value(PIECE, name, "format"):
		raise StudioValidationError("The format of a piece cannot be changed.", field="fields")
	body = {k: v for k, v in fields.items() if k in pieces_api.UPDATABLE}
	sent = {k: fields[k] for k in ASSIGN_KEYS if k in fields}
	out = None
	if body:
		out = pieces_api.update(name, body)
	if sent:
		out = pieces_api.assign(name, sent)
	return out or pieces_api.piece_full(name)
