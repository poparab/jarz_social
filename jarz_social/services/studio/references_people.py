"""The writes a person makes on references that ``references_api`` does not carry (API_CONTRACT 3.11): add, remove and
restore a competitor, and set a reference's feasibility. Same data the intake writes (``service.competitors_upsert``,
``service.references_upsert``), the old ``ref/comp/*`` and ``cx/ref/feas`` routes' rules."""

from __future__ import annotations

import hashlib
import re

import frappe
from frappe.utils import now_datetime

from jarz_social.services.studio import lookups
from jarz_social.services.studio import references_api as base
from jarz_social.services.studio.errors import StudioAlreadyDoneError, StudioNotFoundError, StudioValidationError

COMPETITOR = "Studio Competitor"
HANDLE_RE = re.compile(r"[a-z0-9._]{0,40}")
KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,139}")
PAGE_ID_RE = re.compile(r"view_all_page_id=(\d{5,25})")
FEASIBILITIES = ("inbox", "can", "needs", "cant", "used")
FEASIBILITY_TEXT_MAX = 600
NAME_MAX, REASON_MAX, LINK_MAX = 80, 300, 500


def _wire(key) -> dict:
	from jarz_social.services.studio.wire import references as wire

	rows = frappe.get_all(COMPETITOR, filters={"name": key}, fields=wire.COMPETITOR_FIELDS, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError()
	return base._hydrate_competitors(rows)[0]


def _handle(value):
	"""An Instagram handle as the old page cleaned it: a profile link or an @ in front is dropped, lower case."""
	text = re.sub(r"^(?:https?://)?(?:www\.)?instagram\.com/", "", str(value or "").strip(), flags=re.I)
	text = text.split("?")[0].strip("/ @").lower()
	if not HANDLE_RE.fullmatch(text):
		raise StudioValidationError("That Instagram handle has characters Instagram does not allow.", field="ig_handle")
	return text or None


def _link(value, field):
	text = base._text(value)
	if text and not re.match(r"https?://\S+$", text, re.I):
		raise StudioValidationError("This needs to be a full link starting with https://.", field=field)
	if text and len(text) > LINK_MAX:
		raise StudioValidationError("This link is too long.", field=field)
	return text


def _key(handle, name) -> str:
	key = re.sub(r"[^a-z0-9]+", "-", (handle or name).lower()).strip("-")[:59] or "comp"
	if not KEY_RE.fullmatch(key):
		key = "comp-" + hashlib.sha1(name.encode()).hexdigest()[:8]
	return key


def _bring_back(doc):
	doc.set("competitor_status", "Active")
	for f in ("removed_why", "removed_by", "removed_at"):
		doc.set(f, None)


def competitor_add(name=None, ig_handle=None, adlib_url=None, market=None, note=None) -> dict:
	"""Add a competitor, or bring a known (maybe removed) one back instead of duplicating it. Returns ``Competitor``."""
	name = re.sub(r"\s+", " ", str(name or "")).strip()[:NAME_MAX]
	if not name:
		raise StudioValidationError("Give the competitor a name.", field="name")
	handle = _handle(ig_handle)
	adlib = _link(adlib_url, "adlib_url")
	if not handle and not adlib:
		raise StudioValidationError("Add an Instagram handle or a Meta Ads Library link.", field="ig_handle")
	market = base._choice(market, base.MARKETS, "market") or "EG"
	note = base._text(note)
	key = _key(handle, name)
	needs_page_id = 1 if (adlib and not PAGE_ID_RE.search(adlib)) else 0
	if frappe.db.exists(COMPETITOR, key):
		doc = frappe.get_doc(COMPETITOR, key)
		if handle:
			doc.set("ig_handle", handle)
		if adlib:
			doc.set("adlib_url", adlib)
			doc.set("needs_page_id", needs_page_id)
		if doc.get("competitor_status") == "Removed":
			_bring_back(doc)
		if note:
			base._add_note(doc, note)
		doc.save(ignore_permissions=True)
		return _wire(key)
	who, _full = lookups.my_author()
	doc = frappe.get_doc(
		{
			"doctype": COMPETITOR,
			"competitor_key": key,
			"competitor_name": name,
			"competitor_group": "eg-dessert" if market == "EG" else "oom",
			"market": market,
			"ig_handle": handle,
			"adlib_url": adlib,
			"needs_page_id": needs_page_id,
			"competitor_status": "Active",
			"added_by": who,
			"added_at": now_datetime(),
		}
	)
	if note:
		base._add_note(doc, note)
	doc.insert(ignore_permissions=True)
	return _wire(doc.get("name"))


def _doc(key):
	key = base._text(key)
	if not key:
		raise StudioValidationError("key is needed.", field="key")
	if not frappe.db.exists(COMPETITOR, key):
		raise StudioNotFoundError()
	return frappe.get_doc(COMPETITOR, key)


def competitor_remove(key=None, reason=None) -> dict:
	"""Take a competitor off the list. Nothing is deleted; its references and remake links stay."""
	doc = _doc(key)
	why = re.sub(r"\s+", " ", str(reason or "")).strip()[:REASON_MAX]
	if not why:
		raise StudioValidationError("Say why this competitor is removed.", field="reason")
	if doc.get("competitor_status") == "Removed":
		raise StudioAlreadyDoneError(current=_wire(doc.get("name")))
	who, _full = lookups.my_author()
	doc.set("competitor_status", "Removed")
	doc.set("removed_why", why)
	doc.set("removed_by", who)
	doc.set("removed_at", now_datetime())
	doc.save(ignore_permissions=True)
	return _wire(doc.get("name"))


def competitor_restore(key=None) -> dict:
	doc = _doc(key)
	if doc.get("competitor_status") != "Removed":
		raise StudioAlreadyDoneError(current=_wire(doc.get("name")))
	_bring_back(doc)
	doc.save(ignore_permissions=True)
	return _wire(doc.get("name"))


def set_feasibility(reference_id=None, feasibility=None, sent=None, base_modified=None) -> dict:
	"""A person's verdict on whether we can make a reference: ``feasibility`` (inbox, can, needs, cant, used), and in
	``sent`` (the optional ``make`` and ``block`` texts the client sent; null clears one). Stored with who set it, and
	the reference is locked so the intake's upserts leave the verdict alone (the old ``feas_by`` rule)."""
	sent = sent or {}
	reference_id = base._text(reference_id)
	if not reference_id:
		raise StudioValidationError("reference_id is needed.", field="reference_id")
	feasibility = base._text(feasibility)
	if feasibility not in FEASIBILITIES:
		raise StudioValidationError("feasibility must be one of: " + ", ".join(FEASIBILITIES) + ".", field="feasibility")
	texts = {}
	for field in ("make", "block"):
		if field in sent:
			text = base._text(sent[field])
			if text and len(text) > FEASIBILITY_TEXT_MAX:
				raise StudioValidationError(f"{field} is at most {FEASIBILITY_TEXT_MAX} characters.", field=field)
			texts[f"feasibility_{field}"] = text
	row = base._row(reference_id)
	base._check_stale(row, base_modified)
	who, _full = lookups.my_author()
	doc = frappe.get_doc("Studio Reference", reference_id)
	doc.set("feasibility", feasibility)
	for field, value in texts.items():
		doc.set(field, value)
	doc.set("feasibility_by", who)
	doc.set("locked", 1)
	doc.save()
	return base._wire(reference_id)
