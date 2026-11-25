"""Logic behind the ``references`` endpoint group (API_CONTRACT 3.11): references, their notes and links, competitors.

Status moves use the pure rules in ``services/studio/references.py`` (``resolve_status``); the Reference controller
runs them again on save, so a move this module accepts is one the controller accepts.
"""

from __future__ import annotations

import re

import frappe
from frappe.utils import now_datetime

from jarz_social.services.studio import actor, lookups, paging
from jarz_social.services.studio import references as rules
from jarz_social.services.studio.common import exactly_one
from jarz_social.services.studio.errors import (
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioStaleError,
	StudioValidationError,
)
from jarz_social.services.studio.timefmt import parse_dt
from jarz_social.services.studio.wire import references as wire

SRC_TYPES = ("meta_ad", "tiktok_ad", "ig_post", "ig_reel", "other")
MEDIA_TYPES = ("static", "reel", "carousel")
MARKETS = ("EG", "GCC", "MENA", "UK", "EU", "US", "IN", "AU", "TR", "OTHER")
GRADES = ("strong", "weak")
SORTS = ("new", "reach", "rank")
COMPETITOR_STATUSES = ("Active", "Removed")
COMPETITOR_GROUPS = ("eg-dessert", "eg-cafe", "oom")


def _roles() -> list[str]:
	return actor.user_roles()


# ---- reading ---------------------------------------------------------------------------------


def _hydrate(rows) -> list[dict]:
	"""Full ``Reference`` objects for a page of reference rows, in one query per kind."""
	names = [r["name"] for r in rows]
	competitors = lookups.bulk("Studio Competitor", (r.get("competitor") for r in rows), wire.COMPETITOR_FIELDS)
	media = lookups.media_objects(r.get("image") for r in rows)
	links = lookups.child_rows("Studio Reference URL", "Studio Reference", names, ["label", "url"])
	notes = lookups.child_rows("Studio Note Row", "Studio Reference", names, ["author_key", "author_name", "at", "text"])
	made = lookups.child_rows("Studio Reference Made", "Studio Reference", names, ["version", "asset"])
	versions = lookups.bulk("Studio Version", (m.get("version") for ms in made.values() for m in ms), ["name", "title"])
	assets = lookups.bulk("Studio Asset", (m.get("asset") for ms in made.values() for m in ms), ["name", "title"])
	shots: dict[str, list] = {}
	if names:
		for r in frappe.get_all(
			"Studio Ref Link",
			filters={"reference": ["in", names]},
			fields=["name", "reference", "shot", "piece", "grade", "real"],
			order_by="creation asc, name asc",
			limit_page_length=0,
		):
			shots.setdefault(r["reference"], []).append(r)
	roles = _roles()
	return [
		wire.reference(
			r,
			image=media.get(r.get("image")),
			competitor=competitors.get(r.get("competitor")),
			links=links.get(r["name"], []),
			made=[
				wire.made_item(m, versions.get(m.get("version")), assets.get(m.get("asset")))
				for m in made.get(r["name"], [])
			],
			notes=notes.get(r["name"], []),
			shot_links=shots.get(r["name"], []),
			roles=roles,
		)
		for r in rows
	]


def _row(reference_id) -> dict:
	rows = frappe.get_all(
		"Studio Reference", filters={"name": reference_id}, fields=wire.REFERENCE_FIELDS, limit_page_length=1
	)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def _wire(reference_id) -> dict:
	return _hydrate([_row(reference_id)])[0]


def _like(q) -> str:
	return "%" + str(q).strip().replace("%", "").replace("_", r"\_") + "%"


def _sort_key(row, sort):
	"""In-memory order for ``reach`` (largest first) and ``rank`` (1 = best, smallest first); no value goes last."""
	value = wire.metrics(row.get("metrics_json")).get(sort)
	if value is None:
		return (1, 0.0, row["name"])
	return (0, -value if sort == "reach" else value, row["name"])


def list_items(
	status=None, competitor_key=None, src_type=None, media_type=None, remake=None, feasibility=None,
	q=None, sort=None, limit=None, after=None,
) -> dict:  # fmt: skip
	sort = (sort or "new").strip()
	if sort not in SORTS:
		raise StudioValidationError("sort must be new, reach or rank.", field="sort")
	filters = [
		[col, "=", val]
		for col, val in (
			("status", status), ("competitor", competitor_key), ("src_type", src_type),
			("media_type", media_type), ("remake", remake), ("feasibility", feasibility),
		)  # fmt: skip
		if val
	]
	or_filters = (
		[[f, "like", _like(q)] for f in ("title", "brand", "text", "why", "take", "reference_id")] if q and str(q).strip() else None
	)
	if sort == "new":
		result = paging.page(
			"Studio Reference", filters, wire.REFERENCE_FIELDS, limit, after, order=("creation", "desc"), or_filters=or_filters
		)
		return {"items": _hydrate(result["items"]), "next": result["next"]}
	# reach / rank live inside metrics_json, so the matching rows are ordered here and cut with the same cursor shape
	n = paging.clamp_limit(limit)
	rows = frappe.get_all(
		"Studio Reference", filters=filters, or_filters=or_filters, fields=wire.REFERENCE_FIELDS, limit_page_length=0
	)
	rows.sort(key=lambda r: _sort_key(r, sort))
	if after:
		marker, name = paging.decode_cursor(after)
		try:
			floor = (int(marker[0]), float(marker[1]), name)
		except (TypeError, ValueError, IndexError):
			raise StudioValidationError("This page marker is not valid. Reload the list.", field="after") from None
		rows = [r for r in rows if _sort_key(r, sort) > floor]
	page_rows = rows[:n]
	nxt = None
	if len(rows) > n:
		k = _sort_key(page_rows[-1], sort)
		nxt = paging.encode_cursor([k[0], k[1]], k[2])
	return {"items": _hydrate(page_rows), "next": nxt}


def get(reference_id) -> dict:
	if not reference_id:
		raise StudioValidationError("reference_id is needed.", field="reference_id")
	return _wire(reference_id)


# ---- competitors -----------------------------------------------------------------------------


def _hydrate_competitors(rows) -> list[dict]:
	names = [r["name"] for r in rows]
	media = lookups.media_objects(r.get("image") for r in rows)
	notes = lookups.child_rows("Studio Note Row", "Studio Competitor", names, ["author_key", "author_name", "at", "text"])
	counts: dict[str, int] = {}
	if names:
		for r in frappe.get_all(
			"Studio Reference", filters={"competitor": ["in", names]}, fields=["competitor"], limit_page_length=0
		):
			counts[r["competitor"]] = counts.get(r["competitor"], 0) + 1
	roles = _roles()
	return [
		wire.competitor(r, media.get(r.get("image")), notes.get(r["name"], []), counts.get(r["name"], 0), roles)
		for r in rows
	]


def competitors(competitor_group=None, market=None, status=None, q=None, limit=None, after=None) -> dict:
	status = (status or "Active").strip()
	filters: list = []
	if status.lower() != "all":
		if status not in COMPETITOR_STATUSES:
			raise StudioValidationError("status must be Active, Removed or all.", field="status")
		filters.append(["competitor_status", "=", status])
	if competitor_group:
		filters.append(["competitor_group", "=", competitor_group])
	if market:
		filters.append(["market", "=", market])
	or_filters = (
		[[f, "like", _like(q)] for f in ("competitor_name", "competitor_key", "ig_handle", "tiktok_handle", "summary")]
		if q and str(q).strip() else None
	)  # fmt: skip
	result = paging.page(
		"Studio Competitor", filters, wire.COMPETITOR_FIELDS, limit, after, order=("competitor_name", "asc"), or_filters=or_filters
	)
	return {"items": _hydrate_competitors(result["items"]), "next": result["next"]}


def competitor_get(key) -> dict:
	if not key:
		raise StudioValidationError("key is needed.", field="key")
	rows = frappe.get_all(
		"Studio Competitor", filters={"name": key}, fields=wire.COMPETITOR_FIELDS, limit_page_length=1
	)
	if not rows:
		raise StudioNotFoundError()
	return _hydrate_competitors(rows)[0]


# ---- writing ---------------------------------------------------------------------------------


def _text(value):
	text = None if value is None else str(value).strip()
	return text or None


def _choice(value, allowed, field):
	value = _text(value)
	if value is not None and value not in allowed:
		raise StudioValidationError(f"{field} must be one of: " + ", ".join(allowed) + ".", field=field)
	return value


def _slug(title) -> str:
	return re.sub(r"[^a-z0-9]+", "-", str(title).lower()).strip("-")[:60] or "reference"


def _new_id(title) -> str:
	base = "rm-" + _slug(title)
	candidate, n = base, 1
	while frappe.db.exists("Studio Reference", candidate):
		n += 1
		candidate = f"{base}-{n}"
	return candidate


def create(
	reference_id=None, title=None, brand=None, url=None, media_type=None, src_type=None, image_media_id=None,
	text=None, why=None, take=None, market=None, competitor_key=None,
) -> dict:  # fmt: skip
	title = _text(title)
	if not title:
		raise StudioValidationError("title is needed.", field="title")
	media_type = _choice(media_type, MEDIA_TYPES, "media_type")
	src_type = _choice(src_type, SRC_TYPES, "src_type")
	market = _choice(market, MARKETS, "market")
	rid = _text(reference_id)
	if rid:
		if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,139}", rid):
			raise StudioValidationError("reference_id can use letters, numbers, dot, dash and underscore.", field="reference_id")
		if frappe.db.exists("Studio Reference", rid):
			raise StudioValidationError("A reference with this id already exists.", field="reference_id")
	else:
		rid = _new_id(title)
	competitor_key, image_media_id = _text(competitor_key), _text(image_media_id)
	if competitor_key and not frappe.db.exists("Studio Competitor", competitor_key):
		raise StudioValidationError("This competitor does not exist.", field="competitor_key")
	if image_media_id and not frappe.db.exists("Studio Media", image_media_id):
		raise StudioValidationError("This image does not exist.", field="image_media_id")
	if image_media_id and frappe.db.get_value("Studio Media", image_media_id, "kind") == "audio":
		raise StudioValidationError("A sound file cannot be a reference image.", field="image_media_id")
	key, _name = lookups.my_author()
	doc = frappe.get_doc(
		{
			"doctype": "Studio Reference",
			"reference_id": rid,
			"title": title,
			"brand": _text(brand),
			"competitor": competitor_key,
			"status": "New",
			"src_type": src_type,
			"media_type": media_type,
			"url": _text(url),
			"text": _text(text),
			"why": _text(why),
			"take": _text(take),
			"market": market,
			"image": image_media_id,
			"added_by": key,
		}
	)
	doc.insert()
	return _wire(doc.get("name"))


def _check_stale(row, base_modified):
	if base_modified is None or row.get("modified") is None:
		return
	if parse_dt(row["modified"]).replace(microsecond=0) > parse_dt(base_modified).replace(microsecond=0):
		raise StudioStaleError(_hydrate([row])[0])


def _refusal(exc: Exception, field: str):
	"""A rule's ``frappe.throw`` as the contract's error: permission stays permission, the rest names ``field``."""
	if isinstance(exc, frappe.PermissionError):
		return StudioNotPermittedError(str(exc))
	return StudioValidationError(re.sub(r"<[^>]+>", " ", str(exc)).strip(), field=field)


def _add_note(doc, text):
	key, name = lookups.my_author()
	doc.append("notes", {"author_key": key, "author_name": name, "at": now_datetime(), "text": text})


def update_status(reference_id, status, note=None, shot_id=None, base_modified=None) -> dict:
	reference_id = _text(reference_id)
	if not reference_id:
		raise StudioValidationError("reference_id is needed.", field="reference_id")
	if status not in rules.REFERENCE_STATUSES:
		raise StudioValidationError("status must be one of: " + ", ".join(rules.REFERENCE_STATUSES) + ".", field="status")
	row = _row(reference_id)
	_check_stale(row, base_modified)
	roles = _roles()
	note = _text(note)
	if status == "Dropped" and not note:
		raise StudioValidationError("Say why this reference is dropped.", field="note")
	doc = frappe.get_doc("Studio Reference", reference_id)
	if note:
		_add_note(doc, note)
	try:  # the same rule the controller runs on save, here so the refusal names its field
		stored = rules.resolve_status(
			status, len(doc.get("made") or []), len(doc.get("notes") or []), row.get("status"), roles
		)
	except (frappe.ValidationError, frappe.PermissionError) as exc:
		raise _refusal(exc, "status") from None
	doc.set("status", stored)
	shot = _text(shot_id)
	if shot and stored == "For a shoot":
		if not frappe.db.exists("Studio Shot", shot):
			raise StudioValidationError("This shot does not exist.", field="shot_id")
		_link(reference_id, shot=shot, piece=None, grade=None)
	doc.save()
	return _wire(reference_id)


def _link_rows(reference_id, shot, piece) -> list[dict]:
	return frappe.get_all(
		"Studio Ref Link",
		filters={"reference": reference_id, "shot": shot or ["is", "not set"], "piece": piece or ["is", "not set"]},
		fields=["name", "grade"],
		limit_page_length=0,
	)


def _link(reference_id, shot, piece, grade):
	"""Link a reference to a shot or a piece (once); a given grade is stored with who judged it and when."""
	existing = _link_rows(reference_id, shot, piece)
	key, _name = lookups.my_author()
	if existing:
		if grade and existing[0].get("grade") != grade:
			doc = frappe.get_doc("Studio Ref Link", existing[0]["name"])
			doc.set("grade", grade)
			doc.set("judged_by", key)
			doc.set("judged_at", now_datetime())
			doc.save(ignore_permissions=True)  # the endpoint already checked the role
		return
	values = {"doctype": "Studio Ref Link", "reference": reference_id, "shot": shot, "piece": piece}
	if grade:
		values.update(grade=grade, judged_by=key, judged_at=now_datetime())
	frappe.get_doc(values).insert(ignore_permissions=True)


def link(reference_id, shot_id=None, piece_id=None, unlink=False, grade=None) -> dict:
	reference_id = _text(reference_id)
	if not reference_id:
		raise StudioValidationError("reference_id is needed.", field="reference_id")
	shot, piece = _text(shot_id), _text(piece_id)
	if not exactly_one(shot, piece):
		raise StudioValidationError("Give exactly one of shot_id and piece_id.", field="shot_id")
	grade = _choice(grade, GRADES, "grade")
	_row(reference_id)
	if shot and not frappe.db.exists("Studio Shot", shot):
		raise StudioValidationError("This shot does not exist.", field="shot_id")
	if piece and not frappe.db.exists("Studio Piece", piece):
		raise StudioValidationError("This piece does not exist.", field="piece_id")
	if unlink:
		for r in _link_rows(reference_id, shot, piece):
			frappe.delete_doc("Studio Ref Link", r["name"], ignore_permissions=True)
	else:
		_link(reference_id, shot, piece, grade)
	return _wire(reference_id)


def note(reference_id, text) -> dict:
	reference_id = _text(reference_id)
	if not reference_id:
		raise StudioValidationError("reference_id is needed.", field="reference_id")
	text = _text(text)
	if not text:
		raise StudioValidationError("Write the note first.", field="text")
	_row(reference_id)
	doc = frappe.get_doc("Studio Reference", reference_id)
	_add_note(doc, text)
	doc.save()
	return _wire(reference_id)
