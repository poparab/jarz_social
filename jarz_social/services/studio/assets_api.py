"""The ``assets`` endpoint group (API_CONTRACT 3.9; DATA_MODEL 4.10, 4.5).

Reads are batched: one query per related object kind for a whole page, never one per asset. Rules that are
pure live in ``assets.py`` (consent, placement) and ``ratings.py``; this module is the service the API calls.
"""

from __future__ import annotations

from collections import defaultdict

import frappe

from jarz_social.services.studio import actor, hide, loose_assets, paging, ratings
from jarz_social.services.studio import assets as asset_rules
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import (
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioStaleError,
	StudioValidationError,
)
from jarz_social.services.studio.timefmt import parse_dt
from jarz_social.services.studio.wire import assets as wire
from jarz_social.services.studio.wire import media as media_wire

ASSET = "Studio Asset"
KINDS = ("Clip", "Photo", "Template", "Story frame", "Story photo", "Kitchen shot", "Customer content", "Old creative")
CATEGORIES = ("customers", "delivery", "jars", "kitchen", "other", "team")
STATUSES = ("New", "Used", "Skipped", "Retired")
UPDATE_FIELDS = ("title", "flavour_id", "category", "tags", "theme", "note", "rating_open", "hidden")
MAX_COMMENT = 2000
MEDIA_FIELDS = ["name", "kind", "s3_key", "cdn_url", "thumb_url", "poster_url", "feed_url", "width", "height", "duration_s"]
PERSON_FIELDS = ["name", "person_key", "full_name", "must_rate", "enabled"]


def _oneof(value, allowed, field, label=None):
	if value not in allowed:
		raise StudioValidationError(f"{label or field} must be one of: " + ", ".join(allowed) + ".", field=field)
	return value


def _roles() -> set:
	return set(actor.user_roles())


def _in(doctype, names, fields, key="name", extra=None) -> dict:
	names = sorted({n for n in names if n})
	if not names:
		return {}
	rows = frappe.get_all(doctype, filters={key: ["in", names], **(extra or {})}, fields=fields, limit_page_length=0)
	return {r[key]: r for r in rows}


def hydrate(rows) -> list[dict]:
	"""Asset wires for ``rows`` (dicts with ``wire.FIELDS``), in the order given."""
	if not rows:
		return []
	roles = _roles()
	ids = [r["name"] for r in rows]
	media_rows = _in("Studio Media", [r.get("media") for r in rows] + [r.get("consent_proof") for r in rows], MEDIA_FIELDS)
	flavours = _in("Studio Flavour", [r.get("flavour") for r in rows], ["name", "flavour_id", "flavour_name"])
	people = {p["name"]: p for p in frappe.get_all("Studio Person", fields=PERSON_FIELDS, limit_page_length=0)}
	by_asset = defaultdict(list)
	for r in frappe.get_all(
		"Studio Rating",
		filters={"asset": ["in", ids]},
		fields=["asset", "person", "score", "comment", "rated_at"],
		limit_page_length=0,
	):
		by_asset[r["asset"]].append(r)
	counts = defaultdict(int)
	for c in frappe.get_all(
		"Comment",
		filters={"reference_doctype": ASSET, "reference_name": ["in", ids], "comment_type": "Comment"},
		fields=["reference_name"],
		limit_page_length=0,
	):
		counts[c["reference_name"]] += 1
	me = actor.person_for_user()
	out = []
	for row in rows:
		rated = by_asset.get(row["name"], [])
		rated_by = {r["person"] for r in rated}
		waiting = [
			p for p in people.values() if p.get("must_rate") and p.get("enabled") and p["name"] not in rated_by
		]
		mine = next((r for r in rated if me and r["person"] == me), None)
		out.append(
			wire.asset(
				row,
				roles,
				media=_media(media_rows.get(row.get("media"))),
				flavour=flavours.get(row.get("flavour")),
				uploaded_by=wire.person_ref(people.get(row.get("uploaded_by"))),
				ratings=rated,
				waiting=sorted(waiting, key=lambda p: p["name"]),
				my_rating=wire.rating_wire(mine, wire.person_ref(people.get(me))) if mine else None,
				comments_count=counts.get(row["name"], 0),
				proof=_media(media_rows.get(row.get("consent_proof"))),
				logged_by=wire.person_ref(people.get(row.get("consent_by"))),
			)
		)
	return out


def _media(row):
	return media_wire.media(row) if row else None


def _row(asset_id) -> dict:
	name = str(asset_id or "").strip()
	rows = frappe.get_all(ASSET, filters={"name": name}, fields=wire.FIELDS, limit_page_length=1)
	if not rows or rows[0].get("archived"):
		raise StudioNotFoundError("This asset is no longer there.")
	return rows[0]


def _one(asset_id) -> dict:
	return hydrate([_row(asset_id)])[0]


def _listed(value, allowed, field) -> list[str]:
	"""A comma-separated (or JSON list) ask for several values of one enum, each checked against ``allowed``."""
	if blank(value):
		return []
	items = value if isinstance(value, (list, tuple)) else str(value).strip().strip("[]").split(",")
	out = [str(i).strip().strip('"') for i in items if str(i).strip().strip('"')]
	for item in out:
		_oneof(item, allowed, field)
	return out


def _flavour_name(flavour_id) -> str:
	"""The Studio Flavour name for a flavour_id slug; VALIDATION when there is none."""
	name = frappe.db.get_value("Studio Flavour", {"flavour_id": str(flavour_id).strip()}, "name")
	if not name:
		raise StudioValidationError("There is no flavour with this id.", field="flavour_id")
	return name


def _tags_text(tags) -> str:
	if not isinstance(tags, (list, tuple)) or any(not isinstance(t, str) for t in tags):
		raise StudioValidationError("tags must be a list of text.", field="tags")
	seen, out = set(), []
	for t in tags:
		t = " ".join(t.split())
		if t and t.lower() not in seen:
			seen.add(t.lower())
			out.append(t)
	return "\n".join(out)


def _media_row(media_id, field="media_id") -> dict:
	if blank(media_id):
		raise StudioValidationError(f"{field} is needed.", field=field)
	rows = frappe.get_all(
		"Studio Media", filters={"name": str(media_id or "").strip()}, fields=MEDIA_FIELDS, limit_page_length=1
	)
	if not rows:
		raise StudioNotFoundError("This file is no longer there. Upload it again.")
	if rows[0].get("kind") == "audio":
		raise StudioValidationError("A sound file cannot be used here; it is for the listen-back check only.", field=field)
	return rows[0]


# ---- reads -----------------------------------------------------------------------------------


def list_assets(kind=None, category=None, flavour_id=None, status=None, uploaded_by=None, consent=None, q=None,
                include_hidden=False, limit=None, after=None, exclude_kind=None, exclude_status=None,
                exclude_format=None, used=None, mode=None, not_in_piece=False) -> dict:  # fmt: skip
	filters: dict = {"archived": 0}
	if mode not in (None, "", "organic", "paid"):
		raise StudioValidationError("mode must be organic or paid.", field="mode")
	if not include_hidden:
		filters["hidden"] = 0
	if not blank(kind):
		filters["kind"] = _oneof(kind, KINDS, "kind")
	if not blank(category):
		filters["category"] = _oneof(category, CATEGORIES, "category")
	if not blank(status):
		filters["status"] = _oneof(status, STATUSES, "status")
	if not blank(consent):
		filters["consent_status"] = _oneof(consent, asset_rules.CONSENT_STATUSES, "consent")
	skip_kinds = _listed(exclude_kind, KINDS, "exclude_kind") + hide.asset_kinds(hide.parse(exclude_format))
	if skip_kinds and blank(kind):  # a kind asked for by name wins over the hide switches
		filters["kind"] = ["not in", sorted(set(skip_kinds))]
	skip_status = _listed(exclude_status, STATUSES, "exclude_status")
	if used not in (None, ""):  # Used / Not used: has the file gone into something (status Used)
		if used in (True, 1, "1", "true", "True"):
			if blank(status):
				filters["status"] = "Used"
		else:
			skip_status = sorted({*skip_status, "Used"})
	if skip_status and blank(status):
		filters["status"] = ["not in", skip_status]
	if not blank(flavour_id):
		filters["flavour"] = frappe.db.get_value("Studio Flavour", {"flavour_id": str(flavour_id).strip()}, "name") or str(flavour_id)
	if not blank(uploaded_by):
		filters["uploaded_by"] = str(uploaded_by).strip()
	names_in = None
	if not_in_piece:  # the "Not in a piece" check: finished creatives no version holds
		names_in = [a["name"] for a in loose_assets.loose_assets()]
	if mode == "paid":  # paid mode: raw material that may go in an ad (no stories, no templates; customer content cleared for paid)
		skip = set(hide.STORY_ASSET_KINDS) | {"Template"}
		if blank(kind) and not skip_kinds:
			filters["kind"] = ["not in", sorted(skip)]
		elif blank(kind):
			filters["kind"] = ["not in", sorted(set(skip_kinds) | skip)]
		barred = frappe.get_all(
			ASSET,
			filters={"archived": 0, "kind": asset_rules.CUSTOMER},
			or_filters=[["consent_status", "!=", "Given"], ["consent_scope", "!=", "Organic and paid"]],
			pluck="name",
			limit_page_length=0,
		)
		if barred and names_in is None:
			filters["name"] = ["not in", sorted(barred)]
		elif barred:
			names_in = [n for n in names_in if n not in set(barred)]
	if names_in is not None:
		filters["name"] = ["in", names_in or ["-"]]
	text = str(q or "").strip()
	or_filters = [[f, "like", f"%{text}%"] for f in ("title", "tags", "theme", "note")] if text else None
	result = paging.page(ASSET, filters, wire.FIELDS, limit, after, order=("modified", "desc"), or_filters=or_filters)
	return {"items": hydrate(result["items"]), "next": result["next"]}


def get(asset_id) -> dict:
	return _one(asset_id)


# ---- writes ----------------------------------------------------------------------------------


def create(media_id, kind, title=None, flavour_id=None, category=None, tags=None, theme=None, note=None,
           source_ref=None) -> dict:  # fmt: skip
	_oneof(kind, KINDS, "kind")
	media = _media_row(media_id)
	if not blank(category):
		_oneof(category, CATEGORIES, "category")
	values = {
		"doctype": ASSET,
		"title": (str(title).strip() if not blank(title) else None) or str(media.get("s3_key") or media.get("cdn_url") or media["name"]).split("?")[0].rsplit("/", 1)[-1],
		"kind": kind,
		"media": media["name"],
		"flavour": _flavour_name(flavour_id) if not blank(flavour_id) else None,
		"category": category if not blank(category) else None,
		"tags": _tags_text(tags) if tags is not None else None,
		"theme": str(theme).strip() if not blank(theme) else None,
		"note": str(note).strip() if not blank(note) else None,
		"source_ref": str(source_ref).strip() if not blank(source_ref) else None,
		"status": "New",
		"uploaded_by": actor.person_for_user(),
		"rating_open": 1,
		"hidden": 0,
		"used_count": 0,
	}
	if kind == asset_rules.CUSTOMER:  # customer content starts with consent Asked
		values["consent_status"] = "Asked"
		values["consent_by"] = values["uploaded_by"]
	doc = frappe.get_doc(values)
	doc.insert(ignore_permissions=True)
	return _one(doc.name)


def _stale(row, base_modified):
	if base_modified is None:
		return
	stored = parse_dt(row.get("modified"))
	if stored is not None and stored.replace(microsecond=0) > parse_dt(base_modified).replace(microsecond=0):
		raise StudioStaleError(hydrate([row])[0])


def update(asset_id, fields, base_modified=None) -> dict:
	if not isinstance(fields, dict) or not fields:
		raise StudioValidationError("fields must name what to change.", field="fields")
	unknown = sorted(set(fields) - set(UPDATE_FIELDS))
	if unknown:
		raise StudioValidationError(
			f"{', '.join(unknown)} cannot be changed here. You can change: " + ", ".join(UPDATE_FIELDS) + ".", field="fields"
		)
	row = _row(asset_id)
	_stale(row, base_modified)
	doc = frappe.get_doc(ASSET, row["name"])
	if "title" in fields:
		if blank(fields["title"]) or not isinstance(fields["title"], str):
			raise StudioValidationError("The title cannot be empty.", field="fields")
		doc.title = fields["title"].strip()
	if "flavour_id" in fields:
		doc.flavour = _flavour_name(fields["flavour_id"]) if not blank(fields["flavour_id"]) else None
	if "category" in fields:
		doc.category = _oneof(fields["category"], CATEGORIES, "fields", "category") if not blank(fields["category"]) else None
	if "tags" in fields:
		doc.tags = _tags_text(fields["tags"] if fields["tags"] is not None else [])
	for f in ("theme", "note"):
		if f in fields:
			doc.set(f, str(fields[f]).strip() if not blank(fields[f]) else None)
	for f in ("rating_open", "hidden"):
		if f in fields:
			if not isinstance(fields[f], bool):
				raise StudioValidationError(f"{f} must be true or false.", field="fields")
			doc.set(f, 1 if fields[f] else 0)
	doc.save(ignore_permissions=True)
	return _one(row["name"])


def set_consent(asset_id, status, who=None, date_=None, scope=None, proof_media_id=None) -> dict:
	row = _row(asset_id)
	if row.get("kind") != asset_rules.CUSTOMER:
		raise StudioValidationError("Only customer content has a consent record.", field="asset_id")
	_oneof(status, asset_rules.CONSENT_STATUSES, "status")
	if not blank(scope):
		_oneof(scope, asset_rules.CONSENT_SCOPES, "scope")
	merged = {
		"who": str(who).strip() if not blank(who) else row.get("consent_who"),
		"date": date_ or row.get("consent_date"),
		"scope": scope if not blank(scope) else row.get("consent_scope"),
		"proof": _media_row(proof_media_id, "proof_media_id")["name"] if not blank(proof_media_id) else row.get("consent_proof"),
	}
	if status == "Given":
		for field, key, label in (
			("who", "who", "who gave consent"),
			("date", "date", "the date of the consent"),
			("scope", "scope", "what it was given for (Organic only or Organic and paid)"),
			("proof_media_id", "proof", "the proof (a screenshot of the message)"),
		):
			if blank(merged[key]):
				raise StudioValidationError(f"Consent is Given, so it needs {label}.", field=field)
	doc = frappe.get_doc(ASSET, row["name"])
	doc.consent_status = status
	doc.consent_who = merged["who"]
	doc.consent_date = merged["date"]
	doc.consent_scope = merged["scope"]
	doc.consent_proof = merged["proof"]
	doc.consent_by = actor.person_for_user()
	doc.save(ignore_permissions=True)
	return _one(row["name"])


def mark_used(asset_id, status=None, note=None) -> dict:
	row = _row(asset_id)
	status = _oneof(status or "Used", STATUSES, "status")
	if status == "Used":
		problems = asset_rules.placement_errors(row, in_frame=False, piece_use=None)
		if problems:
			raise StudioValidationError(problems[0], field="asset_id")
	doc = frappe.get_doc(ASSET, row["name"])
	doc.status = status
	doc.status_by = actor.person_for_user()
	doc.status_at = frappe.utils.now_datetime()
	if status == "Used" and int(row.get("used_count") or 0) < 1:
		doc.used_count = 1
	if not blank(note):
		doc.note = str(note).strip()
	doc.save(ignore_permissions=True)
	return _one(row["name"])


def rate(asset_id, score, comment=None) -> dict:
	row = _row(asset_id)
	problems = ratings.score_errors(score) if score is not None else ["Give a score from 1 to 5."]
	if problems:
		raise StudioValidationError(problems[0], field="score")
	person = actor.person_for_user()
	if not person:
		raise StudioNotPermittedError("Your login is not linked to a Studio Person, so you cannot rate.")
	if not row.get("rating_open") and not frappe.db.exists("Studio Rating", ratings.rating_name(None, row["name"], person)):
		raise StudioValidationError("This one is not open to rate.", field="asset_id")
	ratings.rate("asset", row["name"], person, int(score), str(comment).strip() if not blank(comment) else "")
	return _one(row["name"])


def comment(asset_id, body) -> dict:
	row = _row(asset_id)
	text = str(body or "").strip()
	if not text:
		raise StudioValidationError("Write a comment first.", field="body")
	if len(text) > MAX_COMMENT:
		raise StudioValidationError(f"A comment can be {MAX_COMMENT} characters at most.", field="body")
	user = frappe.session.user
	doc = frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Comment",
			"reference_doctype": ASSET,
			"reference_name": row["name"],
			"content": text,
			"comment_email": user,
		}
	)
	doc.insert(ignore_permissions=True)
	person = frappe.db.get_value("Studio Person", {"user": user}, ["name", "person_key", "full_name"], as_dict=True)
	if person:
		who = wire.person_ref(person)
	else:
		who = {"key": user, "full_name": frappe.db.get_value("User", user, "full_name") or user}
	count = frappe.db.count("Comment", {"reference_doctype": ASSET, "reference_name": row["name"], "comment_type": "Comment"})
	return {
		"comment": wire.comment({"name": doc.name, "reference_name": row["name"], "content": text, "creation": doc.creation}, who),
		"comments_count": int(count),
	}

