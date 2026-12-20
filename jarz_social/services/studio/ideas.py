"""Logic behind the ``ideas`` endpoint group (API_CONTRACT 3.4): list, get, propose, update, keep, drop.

``keep`` creates the Studio Piece at stage Idea through the Piece controller (service flag) and links the two both
ways; the endpoint's transaction makes it one unit (a failure rolls both back) and its ``request_id`` makes it
idempotent. The rules of an idea (Dropped needs a reason, Kept only through ``keep``, a decided idea is
read-only) stay in ``content.idea_errors`` and the Idea controller.
"""

from __future__ import annotations

from contextlib import contextmanager

import frappe

from jarz_social.services.studio import actor, campaigns, content, flags, lookups, notify, paging, words
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioStaleError,
	StudioValidationError,
)
from jarz_social.services.studio.load import Loader
from jarz_social.services.studio.timefmt import parse_dt
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import ideas as wire
from jarz_social.services.studio.wire import references as reference_wire

FIELDS = [
	"name", "title", "title_ar", "hook", "format", "angle", "source", "source_reference", "raised_by", "status",
	"drop_reason", "decided_at", "kept_piece", "creation", "modified",
]  # fmt: skip
FORMATS = ("reel", "trial", "static", "carousel", "story")
LIST_STATUSES = ("Open", "Kept", "Dropped")
EDITABLE = ("title", "title_ar", "hook", "format", "angle", "flavour_ids")
TEXT_FIELDS = ("title_ar", "hook", "angle")

# Where the piece will be used, asked when an idea is kept (restructure C, the Review app sends it). Optional while the
# app that sends it is not out: a kept idea without ``use`` makes a piece with no use, as before. The founder's rule is
# that it is required once the app ships; flip this to True in that release (a test pins both states).
KEEP_REQUIRES_USE = False


# ---- reading ---------------------------------------------------------------------------------


def _roles() -> list[str]:
	return actor.user_roles()


def _hydrate(rows) -> list[dict]:
	names = [r["name"] for r in rows]
	flavours = lookups.flavour_refs("Studio Idea", "Studio Flavour Ref", names)
	people = lookups.person_refs(r.get("raised_by") for r in rows)
	refs = lookups.bulk("Studio Reference", (r.get("source_reference") for r in rows), reference_wire.BRIEF_FIELDS)
	media = lookups.media_objects(r.get("image") for r in refs.values())
	roles, me = _roles(), lookups.my_person_key()
	out = []
	for r in rows:
		ref = refs.get(r.get("source_reference"))
		brief = reference_wire.reference_brief(ref, media.get(ref.get("image"))) if ref else None
		out.append(
			wire.idea(r, flavours.get(r["name"], []), people.get(r.get("raised_by")), brief, roles=roles, me=me)
		)
	return out


def _row(idea_id) -> dict:
	rows = frappe.get_all("Studio Idea", filters={"name": idea_id}, fields=FIELDS, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def _wire(idea_id) -> dict:
	return _hydrate([_row(idea_id)])[0]


def list_items(status=None, source=None, mine=False, limit=None, after=None) -> dict:
	status = (status or "Open").strip()
	filters: list = []
	if status.lower() != "all":
		if status not in LIST_STATUSES:
			raise StudioValidationError("status must be Open, Kept, Dropped or all.", field="status")
		filters.append(["status", "=", status])
	if source:
		filters.append(["source", "=", source])
	if mine:
		# no Studio Person for this login means nothing is "mine" (an impossible key, never a match-all)
		filters.append(["raised_by", "=", lookups.my_person_key() or "\u0000none"])
	result = paging.page("Studio Idea", filters, FIELDS, limit, after, order=("creation", "desc"))
	return {"items": _hydrate(result["items"]), "next": result["next"]}


def get(idea_id) -> dict:
	return _wire(_need(idea_id, "idea_id"))


# ---- writing ---------------------------------------------------------------------------------


def _need(value, field):
	if value is None or (isinstance(value, str) and not value.strip()):
		raise StudioValidationError(f"{field} is needed.", field=field)
	return value.strip() if isinstance(value, str) else value


def _text(value):
	"""Free text as stored: stripped, blank is null."""
	text = None if value is None else str(value).strip()
	return text or None


def _check_format(value):
	value = _text(value)
	if value is not None and value not in FORMATS:
		raise StudioValidationError("format must be reel, trial, static, carousel or story.", field="format")
	return value


def _check_flavours(value, field="flavour_ids") -> list[str]:
	if value is None:
		return []
	if not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() for v in value):
		raise StudioValidationError("flavour_ids must be a list of flavour ids.", field=field)
	ids = list(dict.fromkeys(v.strip() for v in value))
	found = set(lookups.bulk("Studio Flavour", ids, ["name"]))
	missing = [i for i in ids if i not in found]
	if missing:
		raise StudioValidationError("Unknown flavour: " + ", ".join(missing) + ".", field=field)
	return ids


def _flavour_rows(ids) -> list[dict]:
	return [{"flavour": i} for i in ids]


def propose(title, title_ar=None, hook=None, format=None, angle=None, source_reference_id=None, flavour_ids=None) -> dict:
	"""A new Open idea. ``source`` comes from the caller's role, never from the client (open point 18)."""
	title = _need(title, "title")
	fmt = _check_format(format)
	ids = _check_flavours(flavour_ids)
	ref = _text(source_reference_id)
	if ref and not frappe.db.exists("Studio Reference", ref):
		raise StudioValidationError("This reference does not exist.", field="source_reference_id")
	doc = frappe.get_doc(
		{
			"doctype": "Studio Idea",
			"title": title,
			"title_ar": _text(title_ar),
			"hook": _text(hook),
			"format": fmt,
			"angle": _text(angle),
			"source": "founder" if actor.is_founder(_roles()) else "creator",
			"source_reference": ref,
			"flavours": _flavour_rows(ids),
			"raised_by": lookups.my_person_key(),
		}
	)
	doc.insert()
	return _wire(doc.name)


def update(idea_id, fields, base_modified=None) -> dict:
	"""Edit an open idea: Founder or Lead any idea, a person only their own."""
	idea_id = _need(idea_id, "idea_id")
	row = _row(idea_id)
	roles, me = _roles(), lookups.my_person_key()
	if not (actor.can_review(roles) or (row.get("raised_by") and row.get("raised_by") == me)):
		raise StudioNotPermittedError("You can only change ideas you raised.")
	if not isinstance(fields, dict) or not fields:
		raise StudioValidationError("fields must say what to change.", field="fields")
	unknown = sorted(set(fields) - set(EDITABLE))
	if unknown:
		raise StudioValidationError("These cannot be changed here: " + ", ".join(unknown) + ".", field="fields")
	if (row.get("status") or "Open") != "Open":
		raise StudioAlreadyDoneError(_hydrate([row])[0], "This idea was already decided, so it is read-only.")
	if base_modified is not None and row.get("modified") is not None:
		if parse_dt(row["modified"]).replace(microsecond=0) > parse_dt(base_modified).replace(microsecond=0):
			raise StudioStaleError(_hydrate([row])[0])
	doc = frappe.get_doc("Studio Idea", idea_id)
	if "title" in fields:
		if not _text(fields["title"]):
			raise StudioValidationError("The title cannot be empty.", field="fields")
		doc.set("title", _text(fields["title"]))
	for f in TEXT_FIELDS:
		if f in fields:
			doc.set(f, _text(fields[f]))
	if "format" in fields:
		doc.set("format", _check_format(fields["format"]))
	if "flavour_ids" in fields:
		doc.set("flavours", _flavour_rows(_check_flavours(fields["flavour_ids"])))
	doc.save()
	return _wire(idea_id)


@contextmanager
def _service_flag():
	"""Run a block with ``in_studio_service`` set (the Piece and Idea controllers then accept service writes)."""
	had = getattr(frappe.flags, flags.SERVICE_FLAG, False)
	setattr(frappe.flags, flags.SERVICE_FLAG, True)
	try:
		yield
	finally:
		setattr(frappe.flags, flags.SERVICE_FLAG, had)


def _decided(row):
	"""``ALREADY_DONE`` with the current idea when the idea is no longer Open."""
	if (row.get("status") or "Open") != "Open":
		raise StudioAlreadyDoneError(_hydrate([row])[0], f"This idea was already {str(row['status']).lower()}.")


def keep(idea_id, assignee=None, use=None, campaign=None) -> dict:
	"""Kept: create the piece at stage Idea from the idea and link both ways. Returns ``{idea, piece}``. ``use`` (one of
	``content.USES``) is the piece's use; required once ``KEEP_REQUIRES_USE`` is on. ``campaign`` is the campaign the piece
	belongs to; none given, it goes to this month's One-offs campaign (CAMPAIGNS_SPEC)."""
	idea_id = _need(idea_id, "idea_id")
	row = _row(idea_id)
	_decided(row)
	use = _text(use)
	if use:
		matches = [u for u in content.USES if u.lower() == use.lower()]
		if not matches:
			raise StudioValidationError(words.line("piece.use_required"), field="use")
		use = matches[0]
	elif KEEP_REQUIRES_USE:
		raise StudioValidationError(words.line("piece.use_required"), field="use")
	assignee = _text(assignee)
	person = None
	if assignee:
		person = lookups.bulk("Studio Person", [assignee], ["name", "person_key", "full_name", "user", "enabled"], key="name").get(assignee)
		if not person or not person.get("enabled"):
			raise StudioValidationError("This person is not on the team.", field="assignee")
	if not row.get("format"):
		raise StudioValidationError(
			"Give the idea a format (reel, trial, static, carousel or story) before keeping it.", field="format"
		)
	if use:
		errs = content.conflicts_of(row["format"], use)
		if errs:
			raise StudioValidationError(errs[0], field="use")
	campaign_name = campaigns.resolve_for_new_piece(campaign)
	idea = frappe.get_doc("Studio Idea", idea_id)
	flavours = [r.get("flavour") for r in idea.get("flavours") or [] if r.get("flavour")]
	with _service_flag():
		piece = frappe.get_doc(
			{
				"doctype": "Studio Piece",
				"title": row["title"],
				"title_ar": row.get("title_ar"),
				"format": row["format"],
				"use": use or None,
				"stage": "Idea",  # a new piece may only start at Idea
				"flavours": _flavour_rows(flavours),
				"assignee": assignee,
				"script_opening": row.get("hook"),
				"why": row.get("angle"),
				"source_key": f"idea:{idea_id}",
				"campaign": campaign_name,
			}
		)
		piece.insert()
		campaigns.touch(campaign_name)
		idea.set("status", "Kept")
		idea.set("kept_piece", piece.get("name"))
		idea.save()
	if person and person.get("user") and person["user"] != frappe.session.user:
		notify.notify(
			"assigned", person["user"], words.line("note.piece_assigned"), row["title"],
			doc=("Studio Piece", piece.get("name")), route=f"/pieces/{piece.get('name')}",
		)  # fmt: skip
	row = frappe.get_all(
		"Studio Piece", filters={"name": piece.get("name")}, fields=piece_wire.PIECE_FIELDS, limit_page_length=1
	)[0]
	return {
		"idea": _wire(idea_id),
		"piece": Loader(roles=actor.user_roles()).piece_summaries([row])[0],
	}


def drop(idea_id, reason) -> dict:
	"""Dropped: archived with the reason the Founder gave."""
	idea_id = _need(idea_id, "idea_id")
	row = _row(idea_id)
	_decided(row)
	reason = _text(reason)
	if not reason:
		raise StudioValidationError("Say why the idea is dropped, so the person who raised it knows.", field="reason")
	doc = frappe.get_doc("Studio Idea", idea_id)
	doc.set("status", "Dropped")
	doc.set("drop_reason", reason)
	doc.save()
	return _wire(idea_id)
