"""Rules, creative readings (shows), launches (moments), ads, shoots, shots, library items and the story inbox."""

from __future__ import annotations

import json

from jarz_social.services.studio.compat.translate._c import Ctx, day, hhmm, nz, old_int, utc, utc_z


def _load(v, default):
	if isinstance(v, list | dict):
		return v
	try:
		return json.loads(v) if v else default
	except ValueError:
		return default


def _key(v):
	return getattr(v, "key", v)


def _rows(v):
	return [r if isinstance(r, dict) else {"flavour": r} for r in (v or [])]


# ---- rules -------------------------------------------------------------------------------------------------------


def rule_rows(doc: dict, ctx: Ctx) -> list[dict]:
	"""One old ``rule_rows`` entry per dated value (the old change log), oldest first."""
	out = []
	for i, v in enumerate(
		sorted(doc.get("dated_values") or [], key=lambda r: str(r.get("valid_from") or "")), 1
	):
		out.append({
			"id": old_int(v.get("legacy_id")) or f'{doc.get("name")}#{i}', "key": doc.get("rule_key") or doc.get("name"),
			"value": v.get("value"), "valid_from": day(v.get("valid_from")), "note": nz(v.get("note")),
			"archived": 1 if v.get("archived") else 0, "created": utc(v.get("creation")), "updated": utc(v.get("modified")),
		})  # fmt: skip
	return out


def rules_map(docs, current=None) -> dict:
	"""``{key: value now}``: ``current(key)`` is the value in force (the rule service), else the default."""
	out = {}
	for d in docs:
		k = d.get("rule_key") or d.get("name")
		v = current(k) if current else None
		out[k] = v if v is not None else d.get("default_value")
	return out


# ---- shows (creative readings) --------------------------------------------------------------------------------


def shows_row(doc: dict, ctx: Ctx) -> dict:
	version, asset = _key(doc.get("version")), _key(doc.get("asset"))
	piece = (getattr(ctx, "piece_of_version", {}) or {}).get(version) if version else None
	media = ctx.old("Studio Version", version) if version else ctx.old("Studio Asset", asset)
	return {
		"piece_id": piece, "media_id": media,
		"text_ar": nz(doc.get("text_ar")), "text_en": nz(doc.get("text_en")),
		"flavours_named": _flavours(doc.get("flavours_named"), ctx), "flavours_shown": _flavours(doc.get("flavours_shown"), ctx),
		"prices": _load(doc.get("prices_json"), []), "claims": _load(doc.get("claims_json"), []),
		"date_words": _load(doc.get("date_words_json"), []), "date_ref": day(doc.get("date_ref")), "label": nz(doc.get("label")),
		"tease": bool(doc.get("tease")), "by": nz(doc.get("read_by")), "at": utc(doc.get("at")),
	}  # fmt: skip


def _flavours(v, ctx):
	return sorted({ctx.old("Studio Flavour", r.get("flavour")) for r in _rows(v)} - {None, ""})


# ---- launches (moments of kind launch) ------------------------------------------------------------------------


def launch_row(doc: dict, ctx: Ctx) -> dict:
	fl = _key(doc.get("flavour"))
	return {
		"id": doc.get("legacy_id") or doc.get("name"), "title": nz(doc.get("title")),
		"date": day(doc.get("effective_date") or doc.get("date")), "flavour_id": ctx.old("Studio Flavour", fl),
		"flavour": nz((getattr(ctx, "flavour_names", {}) or {}).get(fl)), "stage": doc.get("launch_stage") or "teasing",
		"flavour_status": nz((getattr(ctx, "flavour_status", {}) or {}).get(fl)), "live_now": doc.get("launch_stage") == "live",
		"label": doc.get("label") or "old", "reveal_time": hhmm(doc.get("reveal_time")), "name_rule": bool(doc.get("name_rule")),
		"archived": 1 if doc.get("archived") else 0,
		"approved_lines": [r.get("line") or r.get("text") or "" for r in (doc.get("approved_lines") or [])],
	}  # fmt: skip


# ---- paid ads ----------------------------------------------------------------------------------------------------

AD_STATE_OLD = {
	"Queued": "queued",
	"Testing": "testing",
	"Winner": "winner",
	"One more round": "again",
	"Off": "off",
	"In scale": "scale",
}


def ad_row(doc: dict, ctx: Ctx) -> dict:
	return {
		"id": old_int(doc.get("legacy_id")) or doc.get("name"), "name": nz(doc.get("ad_name")),
		"piece_id": ctx.old("Studio Piece", doc.get("piece")),
		"media_id": nz(doc.get("legacy_media_id")) or nz(ctx.old("Studio Version", doc.get("version"))),
		"round_id": ctx.old("Studio Round", doc.get("round")), "adset": nz(doc.get("adset")), "meta_ad_id": nz(doc.get("meta_ad_id")),
		"state": AD_STATE_OLD.get(doc.get("state"), nz(doc.get("state"))), "headline_ar": nz(doc.get("headline_ar")),
		"headline_en": nz(doc.get("headline_en")), "primary_text": nz(doc.get("primary_text")), "note": nz(doc.get("note")),
		"archived": 1 if doc.get("archived") else 0,
	}  # fmt: skip


# ---- shoots and shots --------------------------------------------------------------------------------------------


def shoot_row(doc: dict, ctx: Ctx) -> dict:
	owner, owner_name, team = ctx.owner(doc.get("assignee"), doc.get("assignee_team"))
	return {
		"id": doc.get("legacy_id") or doc.get("name"), "key": nz(doc.get("source_key")), "title": nz(doc.get("title")),
		"date": day(doc.get("shoot_date")), "time": hhmm(doc.get("shoot_time")), "status": nz(doc.get("status")),
		"place": nz(doc.get("place")), "people": nz(doc.get("people")), "kit": nz(doc.get("kit")), "notes": nz(doc.get("notes")),
		"footage": nz(doc.get("footage")), "owner": owner, "ownerName": owner_name, "team": team,
		"archived": 1 if doc.get("archived") else 0, "legacy_cal": nz(doc.get("legacy_cal")), "created": utc(doc.get("creation")),
		"updated": utc(doc.get("modified")),
	}  # fmt: skip


def shot_row(doc: dict, ctx: Ctx) -> dict:
	lid = doc.get("legacy_id")
	return {
		"id": old_int(lid) or doc.get("name"),
		"shoot_id": ctx.old("Studio Shoot", doc.get("shoot")), "setup": nz(doc.get("setup")), "what": nz(doc.get("what")),
		"ar": nz(doc.get("ar")), "en": nz(doc.get("en")), "len_s": doc.get("len_s"), "note": nz(doc.get("note")),
		"ord": doc.get("sort_order") or 0.0, "done": 1 if doc.get("done") else 0, "done_at": utc(doc.get("done_at")),
		"archived": 1 if doc.get("archived") else 0, "pieces": [ctx.old("Studio Piece", p.get("piece")) for p in (doc.get("pieces") or [])],
		"updated": utc(doc.get("modified")),
	}  # fmt: skip


# ---- library items (versions and assets) and the story inbox ----------------------------------------------------------


def _tags(doc) -> list[str]:
	return [t for t in str(doc.get("tags") or "").splitlines() if t.strip()]


def _media_list(doc, ctx, kind):
	urls = getattr(ctx, "media_urls", {}) or {}
	out = []
	for m in doc.get("media") or []:
		mid = ctx.old("Studio Media", m.get("media")) if isinstance(m, dict) else None
		if mid:
			out.append(
				{"k": _file_kind(ctx, mid, kind), "a": urls.get(mid), "t": urls.get(mid), "p": urls.get(mid)}
			)
	return out


def _file_kind(ctx, media_id, fallback):
	return (getattr(ctx, "media_kinds", {}) or {}).get(media_id) or fallback


def _item_kind(doc, ctx, first_media):
	"""The old item ``kind``: what the file is (video or image), from the Studio Media row when it is known."""
	kind = _file_kind(ctx, first_media, None) if first_media else None
	if kind:
		return "video" if kind == "video" else ("carousel" if doc.get("kind") == "carousel" else "static")
	return {"story": "image"}.get(doc.get("kind"), doc.get("kind")) or "video"


LIB_OF_KIND = {"Kitchen shot": "kitchen", "Template": "template", "Old creative": "calendar"}


def _verdict_fields(doc, ctx):
	v = (getattr(ctx, "verdict_of_version", {}) or {}).get(doc.get("name"))
	if not v:
		return {}
	return {"verdict": str(v.get("verdict") or "").capitalize(), "verdictWhy": nz(v.get("why"))}


def version_item(doc: dict, ctx: Ctx) -> dict:
	"""A Studio Version as an old Review Room item (``state``, ``admin/export``)."""
	first = ctx.old("Studio Media", (doc.get("media") or [{}])[0].get("media")) if doc.get("media") else None
	kind = _item_kind(doc, ctx, first)
	row = {
		"id": doc.get("legacy_id") or doc.get("name"), "title": nz(doc.get("title")), "kind": kind,
		"group": doc.get("legacy_group") or ctx.old("Studio Piece", doc.get("piece")) or "",
		"v": doc.get("legacy_v") or doc.get("version_no"), "batch": nz(doc.get("batch")), "batchName": nz(doc.get("batch_name")),
		"note": nz(doc.get("rate_prompt")), "xnote": nz(doc.get("team_note")), "theme": nz(doc.get("theme")), "tags": _tags(doc),
		"route": nz(doc.get("ad_route")) or "library", "hide": 1 if doc.get("hidden") else 0,
		"status": "open" if doc.get("rating_open") else "closed", "media": _media_list(doc, ctx, kind),
		"piece_id": ctx.old("Studio Piece", doc.get("piece")), "created": utc_z(doc.get("creation")),
		"where": nz(doc.get("legacy_where")), "prev": nz(doc.get("prev_vote_note")),
	}  # fmt: skip
	if doc.get("ad_primary"):
		row["ad"] = {"primary": doc["ad_primary"]}
	if doc.get("origin_brand") or doc.get("origin_reach") or doc.get("origin_media"):
		row["orig"] = {"brand": nz(doc.get("origin_brand")), "reach": nz(doc.get("origin_reach"))}
		url = (getattr(ctx, "media_urls", {}) or {}).get(ctx.old("Studio Media", doc.get("origin_media")))
		if url:
			row["orig"]["a"] = url
	row.update(_verdict_fields(doc, ctx))
	return row


def asset_item(doc: dict, ctx: Ctx) -> dict:
	mid = ctx.old("Studio Media", doc.get("media"))
	urls = getattr(ctx, "media_urls", {}) or {}
	kind = "video" if (_file_kind(ctx, mid, None) == "video" or doc.get("kind") == "Clip") else "image"
	row = {
		"id": doc.get("legacy_id") or doc.get("name"), "title": nz(doc.get("title")), "kind": kind,
		"group": doc.get("legacy_group") or "", "v": doc.get("legacy_v"), "batch": nz(doc.get("batch")),
		"batchName": nz(doc.get("batch_name")), "note": nz(doc.get("rate_prompt")), "xnote": nz(doc.get("team_note")),
		"theme": nz(doc.get("theme")), "tags": _tags(doc), "route": nz(doc.get("ad_route")) or "library",
		"hide": 1 if doc.get("hidden") else 0, "status": "open" if doc.get("rating_open") else "closed",
		"media": [{"k": kind, "a": urls.get(mid), "t": urls.get(mid), "p": urls.get(mid)}] if mid else [],
		"created": utc_z(doc.get("creation")), "where": nz(doc.get("legacy_where")),
	}  # fmt: skip
	if LIB_OF_KIND.get(doc.get("kind")):
		row["lib"] = LIB_OF_KIND[doc["kind"]]
	return row


STORY_KINDS = ("Story photo", "Clip")
STORY_STATUS = {"New": "new", "Used": "used", "Skipped": "skip", "Retired": "skip"}


def story_row(doc: dict, ctx: Ctx) -> dict:
	urls = getattr(ctx, "media_urls", {}) or {}
	mid = ctx.old("Studio Media", doc.get("media"))
	by = ctx.old("Studio Person", doc.get("status_by"))
	return {
		"id": doc.get("legacy_id") or doc.get("name"), "kind": "video" if doc.get("kind") == "Clip" else "photo",
		"url": urls.get(mid) or "", "thumb_url": urls.get(mid) or "", "cat": nz(doc.get("category")),
		"flavour": nz(ctx.old("Studio Flavour", doc.get("flavour"))), "note": nz(doc.get("note")),
		"by": nz(ctx.old("Studio Person", doc.get("uploaded_by"))), "status": STORY_STATUS.get(doc.get("status"), "new"),
		"statusBy": nz(by), "statusByName": nz((ctx.people or {}).get(by)) if by else "", "statusAt": utc(doc.get("status_at")),
		"created": utc(doc.get("creation")),
	}  # fmt: skip
