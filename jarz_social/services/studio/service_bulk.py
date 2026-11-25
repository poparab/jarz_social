"""The bulk writes of the ``service`` group (API_CONTRACT 3.18): references, competitors, raw-material assets,
Today signals and the claims mirror.

Every upsert is keyed by what the row itself names (reference id, competitor key, ``source_ref`` / media for an
asset, the signal's day-section-source-key, the claim id), so a routine that runs twice changes nothing the
second time. ``references_upsert``, ``competitors_upsert`` and ``assets_upsert`` check each row on its own and
return ``{created, updated, skipped, ids}``; a bad row is listed in ``skipped`` and the others still go in.
``signals_write`` and ``claims_sync`` have no per-row result in the contract, so they are all or nothing: every
line is checked before the first is written.
"""

from __future__ import annotations

import json
import re

import frappe

from jarz_social.services.studio import assets_api, references, signals
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.service_common import (
	MAX_LINES,
	as_list,
	as_object,
	choice,
	need,
	rows,
	run_rows,
	text,
)
from jarz_social.services.studio.settings_checks import check_claim

REFERENCE, COMPETITOR, CLAIM, SIGNAL, MEDIA = (
	"Studio Reference", "Studio Competitor", "Studio Claim", "Studio Signal", "Studio Media",
)  # fmt: skip
BOT = "claude"
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,139}")

SRC_TYPES = ("meta_ad", "tiktok_ad", "ig_post", "ig_reel", "other")
MEDIA_TYPES = ("static", "reel", "carousel")
MARKETS = ("EG", "GCC", "MENA", "UK", "EU", "US", "IN", "AU", "TR", "OTHER")
ENUMS = {
	"src_type": SRC_TYPES, "media_type": MEDIA_TYPES, "market": MARKETS, "persona": ("household", "self", "both"),
	"situation": ("house", "me", "guests", "gift", "office", "other"), "layer": ("hero", "hub", "hygiene"),
	"kind": ("Aesthetic", "Founder", "Product", "UGC"), "feasibility": ("inbox", "can", "needs", "cant", "used"),
	"tier": ("A", "B"),
}  # fmt: skip
# What the intake may write on a reference. Person-owned fields are the ones people judge or fill in by hand.
REFERENCE_TEXT = ("title", "brand", "src", "url", "text", "why", "take", "feasibility_block", "feasibility_by", "feasibility_make")
REFERENCE_INTS = ("format_no", "hook_no", "aware")
REFERENCE_PERSON_OWNED = (
	"persona", "situation", "layer", "kind", "feasibility", "feasibility_block", "feasibility_by",
	"feasibility_make", "format_no", "hook_no", "aware", "take", "why",
)  # fmt: skip
REFERENCE_KEYS = (
	"id", "competitor_key", "metrics", "image_url", "source_date", "src_type", "media_type", "market", "persona",
	"situation", "layer", "kind", "feasibility", *REFERENCE_TEXT, *REFERENCE_INTS,
)  # fmt: skip
LOCKED_REASON = "Locked reference: person-owned fields not overwritten"
COMPETITOR_TEXT = ("ig_handle", "tiktok_handle", "site", "adlib_url", "summary")
COMPETITOR_STATS = ("followers", "live_ads", "outliers", "survivors")
COMPETITOR_KEYS = ("key", "name", "competitor_group", "market", "tier", "needs_page_id", "image_url", "stats", *COMPETITOR_TEXT)
ASSET_KEYS = ("media_id", "kind", "title", "flavour_id", "category", "tags", "note", "source_ref")


# ---- shared ----------------------------------------------------------------------------------


def media_for_url(url) -> str | None:
	"""The Studio Media row that holds ``url`` (made once, so a repeat finds the same row)."""
	url = text(url)
	if not url:
		return None
	if not url.startswith("https://"):
		raise StudioValidationError("image_url must be an https link.", field="image_url")
	found = frappe.db.get_value(MEDIA, {"cdn_url": url}, "name")
	if found:
		return found
	doc = frappe.get_doc(
		{"doctype": MEDIA, "kind": "image", "cdn_url": url, "thumb_url": url, "storage": "s3", "source": "upload"}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


def _unknown(item: dict, allowed) -> None:
	extra = sorted(set(item) - set(allowed))
	if extra:
		raise StudioValidationError("These fields are not part of the row: " + ", ".join(extra) + ".", field="items")


def _int(value, field):
	if value is None or value == "":
		return None
	if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
		raise StudioValidationError(f"{field} must be a whole number.", field=field)
	return int(value)


def _cleaned(item: dict, text_keys, int_keys=()) -> dict:
	"""The values the row sent, by DocType field name (only what it sent)."""
	out = {}
	for k in text_keys:
		if k in item:
			out[k] = text(item[k])
	for k in int_keys:
		if k in item:
			out[k] = _int(item[k], k)
	for k, allowed in ENUMS.items():
		if k in item:
			out[k] = choice(item[k], allowed, k) or ""
	return out


# ---- references ------------------------------------------------------------------------------


def _reference(index, item) -> tuple[str, bool]:
	item = as_object(item, "items")
	_unknown(item, REFERENCE_KEYS)
	rid = need(item.get("id"), "id")
	if not ID_RE.fullmatch(rid):
		raise StudioValidationError("id can use letters, numbers, dot, dash and underscore.", field="id")
	values = _cleaned(item, REFERENCE_TEXT, REFERENCE_INTS)
	if "source_date" in item:
		values["source_date"] = item["source_date"] or None
	if "competitor_key" in item:
		key = text(item["competitor_key"])
		if key and not frappe.db.exists(COMPETITOR, key):
			raise StudioValidationError("This competitor does not exist.", field="competitor_key")
		values["competitor"] = key
	if "metrics" in item:
		metrics = item["metrics"]
		if metrics is not None and not isinstance(metrics, dict):
			raise StudioValidationError("metrics must be an object of numbers.", field="metrics")
		references.validate_metrics(metrics)
		values["metrics_json"] = json.dumps(metrics, ensure_ascii=False) if metrics else None
	if text(item.get("image_url")):
		values["image"] = media_for_url(item["image_url"])
	existing = frappe.get_all(REFERENCE, filters={"reference_id": rid}, fields=["name", "locked", *REFERENCE_PERSON_OWNED], limit_page_length=1)
	if not existing:
		need(item.get("title"), "title")
		doc = frappe.get_doc(
			{"doctype": REFERENCE, "reference_id": rid, "status": "New", "added_by": BOT, **values}
		)
		doc.insert(ignore_permissions=True)
		return doc.name, True
	row = existing[0]
	if row.get("locked"):
		touched = [k for k in REFERENCE_PERSON_OWNED if k in values and (row.get(k) or None) != (values[k] or None)]
		if touched:
			raise StudioValidationError(LOCKED_REASON + ".", field="items")
	doc = frappe.get_doc(REFERENCE, row["name"])
	for k, v in values.items():  # status, notes, made, added_by and locked are never in ``values``
		doc.set(k, v)
	doc.save(ignore_permissions=True)
	return doc.name, False


def references_upsert(items) -> dict:
	return run_rows(rows(items, "items"), _reference)


# ---- competitors -----------------------------------------------------------------------------


def _competitor(index, item) -> tuple[str, bool]:
	item = as_object(item, "items")
	_unknown(item, COMPETITOR_KEYS)
	key = need(item.get("key"), "key")
	if not ID_RE.fullmatch(key):
		raise StudioValidationError("key can use letters, numbers, dot, dash and underscore.", field="key")
	values = _cleaned(item, COMPETITOR_TEXT)
	if "name" in item:
		values["competitor_name"] = need(item["name"], "name")
	for k in ("competitor_group", "market"):
		if k in item:
			values[k] = choice(item[k], ("eg-dessert", "eg-cafe", "oom") if k == "competitor_group" else MARKETS, k)
	if "tier" in item:
		values["tier"] = choice(item["tier"], ENUMS["tier"], "tier") or ""
	if "needs_page_id" in item:
		values["needs_page_id"] = 1 if item["needs_page_id"] else 0
	if "stats" in item and item["stats"] is not None:
		stats = as_object(item["stats"], "stats")
		_unknown(stats, COMPETITOR_STATS)
		for k, v in stats.items():
			values[k] = _int(v, k)
	if text(item.get("image_url")):
		values["image"] = media_for_url(item["image_url"])
	if not frappe.db.exists(COMPETITOR, key):
		need(item.get("name"), "name")
		need(item.get("competitor_group"), "competitor_group")
		doc = frappe.get_doc(
			{
				"doctype": COMPETITOR, "competitor_key": key, "competitor_status": "Active", "added_by": BOT,
				"added_at": frappe.utils.now_datetime(), **values,
			}
		)  # fmt: skip
		doc.insert(ignore_permissions=True)
		return doc.name, True
	doc = frappe.get_doc(COMPETITOR, key)  # removal and who added it stay as people left them
	for k, v in values.items():
		doc.set(k, v)
	doc.save(ignore_permissions=True)
	return doc.name, False


def competitors_upsert(items) -> dict:
	return run_rows(rows(items, "items"), _competitor)


# ---- assets (raw material) -------------------------------------------------------------------


def _asset(index, item) -> tuple[str, bool]:
	item = as_object(item, "items")
	_unknown(item, ASSET_KEYS)
	media_id = need(item.get("media_id"), "media_id")
	ref = text(item.get("source_ref"))
	found = None
	if ref:
		found = frappe.db.get_value("Studio Asset", {"source_ref": ref, "archived": ["!=", 1]}, "name")
	if not found:
		found = frappe.db.get_value("Studio Asset", {"media": media_id, "archived": ["!=", 1]}, "name")
	if not found:
		out = assets_api.create(
			media_id, item.get("kind"), item.get("title"), item.get("flavour_id"), item.get("category"),
			item.get("tags"), None, item.get("note"), ref,
		)  # fmt: skip
		return out["id"], True
	have = frappe.db.get_value("Studio Asset", found, "kind")
	if item.get("kind") and have and item["kind"] != have:
		raise StudioValidationError(f"This file is already a {have}; its kind cannot be changed.", field="kind")
	changes = {k: item[k] for k in ("title", "flavour_id", "category", "tags", "note") if k in item}
	if changes:
		assets_api.update(found, changes)
	return found, False


def assets_upsert(items) -> dict:
	return run_rows(rows(items, "items"), _asset)


# ---- signals ---------------------------------------------------------------------------------


def signals_write(src, signal_date, section, lines) -> dict:
	"""Replace one job's lines for one day and section.

	``written``: lines written; ``replaced``: of those, how many were already there and were overwritten;
	``resolved``: lines the job wrote earlier that day and no longer reports, marked resolved (kept as history).
	A line a person already resolved stays resolved when the job writes it again."""
	src = need(src, "src")
	need(signal_date, "signal_date")
	section = choice(need(section, "section"), signals.SECTIONS, "section")
	items = rows(lines, "lines", MAX_LINES)
	keys = set()
	clean = []
	for i, line in enumerate(items, 1):
		line = as_object(line, "lines")
		values = {
			"signal_date": signal_date, "section": section, "src": src, "signal_key": text(line.get("key")),
			"level": text(line.get("level")), "text": text(line.get("text")),
			"owner_name": text(line.get("owner_name")),
			"text_key": None, "text_params_json": None,  # Claude's own words: no server key, whatever the row held before
		}  # fmt: skip
		ids = as_list(line.get("ids"), "lines")
		values["ids_json"] = json.dumps([str(x) for x in ids], ensure_ascii=False) if ids else None
		errors = signals.evaluate(values)
		if errors:
			raise StudioValidationError(f"Line {i}: {errors[0]}", field="lines")
		key = signals.clean(values["signal_key"])
		if key in keys:
			raise StudioValidationError(f"Line {i}: the key {key} is given twice.", field="lines")
		keys.add(key)
		clean.append(values)
	written = replaced = 0
	for values in clean:
		_name, created = signals.upsert(values)
		written += 1
		replaced += 0 if created else 1
	resolved = 0
	for row in frappe.get_all(
		SIGNAL,
		filters={"signal_date": signal_date, "section": section, "src": src, "resolved": ["!=", 1]},
		fields=["name", "signal_key"],
		limit_page_length=0,
	):
		if signals.clean(row["signal_key"]) not in keys:
			frappe.db.set_value(SIGNAL, row["name"], "resolved", 1)
			resolved += 1
	return {"written": written, "replaced": replaced, "resolved": resolved}


# ---- claims ----------------------------------------------------------------------------------


def claims_sync(claims) -> dict:
	"""Mirror the approved-facts registry file: its rows, whole. The file stays the source of truth, so a claim
	that is no longer in it is removed. An empty set is refused (it would erase every HOLD claim)."""
	items = rows(claims, "claims")
	clean, seen = [], set()
	for i, c in enumerate(items, 1):
		c = as_object(c, "claims")
		keywords = c.get("keywords")
		values = {
			"claim_id": text(c.get("claim_id")),
			"text_en": text(c.get("text_en")),
			"text_ar": text(c.get("text_ar")),
			"status": text(c.get("status")),
			"keywords_json": json.dumps(as_list(keywords, "claims"), ensure_ascii=False) if keywords else None,
			"registry_ref": text(c.get("registry_ref")),
		}
		errors = check_claim(values["claim_id"], values["status"], values["keywords_json"])
		if blank(values["text_en"]):
			errors.append("The English text is needed.")
		if errors:
			raise StudioValidationError(f"Claim {i} ({values['claim_id']}): {errors[0]}", field="claims")
		if values["claim_id"] in seen:
			raise StudioValidationError(f"Claim {i}: {values['claim_id']} is given twice.", field="claims")
		seen.add(values["claim_id"])
		clean.append(values)
	existing = {r["name"]: r for r in frappe.get_all(CLAIM, fields=["name", "claim_id", "text_en", "text_ar", "status", "keywords_json", "registry_ref"], limit_page_length=0)}
	created = updated = 0
	now = frappe.utils.now_datetime()
	for values in clean:
		row = existing.get(values["claim_id"])
		if row is None:
			frappe.get_doc({"doctype": CLAIM, **values, "synced_at": now}).insert(ignore_permissions=True)
			created += 1
		elif any((row.get(k) or None) != (values[k] or None) for k in values):
			doc = frappe.get_doc(CLAIM, row["name"])
			for k, v in values.items():
				doc.set(k, v)
			doc.set("synced_at", now)
			doc.save(ignore_permissions=True)
			updated += 1
	deleted = 0
	for name in existing:
		if name not in seen:
			frappe.delete_doc(CLAIM, name, ignore_permissions=True, force=True)
			deleted += 1
	return {"created": created, "updated": updated, "deleted": deleted}
