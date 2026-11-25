"""Studio Reference / Studio Competitor <-> the old ``ref`` and ``comp`` objects (``ref`` list, ``admin/ref/upsert``)."""

from __future__ import annotations

import json

from jarz_social.services.studio.compat.translate._c import Ctx, day, nz, utc

REF_STATUS = {
	"New": "new",
	"Shortlisted": "short",
	"For a shoot": "queued",
	"Remade": "made",
	"Dropped": "retired",
}


def _notes(doc):
	return [
		{"k": n.get("author_key") or "", "n": n.get("author_name") or "", "t": utc(n.get("at")), "c": n.get("text") or ""}
		for n in (doc.get("notes") or [])
	]  # fmt: skip


def _img(doc, ctx):
	m = ctx.old("Studio Media", doc.get("image"))
	url = (getattr(ctx, "media_urls", {}) or {}).get(m) if m else None
	return {"a": url, "t": url, "w": None, "h": None} if url else None


def ref_row(doc: dict, ctx: Ctx) -> dict:
	metrics = doc.get("metrics_json")
	if isinstance(metrics, str):
		try:
			metrics = json.loads(metrics)
		except ValueError:
			metrics = {}
	return {
		"id": doc.get("legacy_id") or doc.get("reference_id") or doc.get("name"), "title": nz(doc.get("title")),
		"brand": nz(doc.get("brand")), "comp": nz(ctx.old("Studio Competitor", doc.get("competitor"))),
		"status": REF_STATUS.get(doc.get("status"), "new"), "src": nz(doc.get("src")), "src_type": doc.get("src_type") or None,
		"media": doc.get("media_type") or None, "url": nz(doc.get("url")), "date": day(doc.get("source_date")) or None,
		"text": nz(doc.get("text")), "why": nz(doc.get("why")), "take": nz(doc.get("take")), "remake": doc.get("remake") or None,
		"market": doc.get("market") or None, "format": doc.get("format_no"), "hook": doc.get("hook_no"), "aware": doc.get("aware"),
		"persona": doc.get("persona") or None, "situation": doc.get("situation") or None, "layer": doc.get("layer") or None,
		"kind": doc.get("kind") or None, "feas": doc.get("feasibility") or None, "feas_block": nz(doc.get("feasibility_block")),
		"feas_by": nz(doc.get("feasibility_by")), "feas_make": nz(doc.get("feasibility_make")), "metrics": metrics or {},
		"by": nz(doc.get("added_by")), "locked": bool(doc.get("locked")), "img": _img(doc, ctx),
		"links": [{"l": x.get("label") or "", "u": x.get("url") or ""} for x in (doc.get("links") or [])],
		"made": [
			ctx.old("Studio Version", m.get("version")) or ctx.old("Studio Asset", m.get("asset")) for m in (doc.get("made") or [])
		],
		"notes": _notes(doc), "hist": [], "created": utc(doc.get("creation")), "updated": utc(doc.get("modified")),
	}  # fmt: skip


def comp_row(doc: dict, ctx: Ctx) -> dict:
	row = {
		"k": doc.get("legacy_id") or doc.get("competitor_key") or doc.get("name"), "name": nz(doc.get("competitor_name")),
		"group": doc.get("competitor_group"), "market": doc.get("market") or None, "tier": doc.get("tier") or "",
		"ig": doc.get("ig_handle") or None, "tiktok": doc.get("tiktok_handle") or None, "site": doc.get("site") or None,
		"adlib": doc.get("adlib_url") or None, "summary": nz(doc.get("summary")),
		"stats": {"followers": doc.get("followers"), "live_ads": doc.get("live_ads"), "outliers": doc.get("outliers"), "survivors": doc.get("survivors")},
		"notes": _notes(doc), "img": _img(doc, ctx), "updated": utc(doc.get("modified")),
	}  # fmt: skip
	if doc.get("needs_page_id"):
		row["needs_page_id"] = True
	if doc.get("competitor_status") == "Removed":
		by = nz(doc.get("removed_by"))
		row["removed"] = {
			"k": by,
			"n": (ctx.people or {}).get(by) or by.capitalize(),
			"t": utc(doc.get("removed_at")),
			"why": nz(doc.get("removed_why")),
		}
	if doc.get("added_by"):
		by = nz(doc.get("added_by"))
		row["added"] = {
			"k": by,
			"n": (ctx.people or {}).get(by) or by.capitalize(),
			"t": utc(doc.get("added_at")),
		}
	return row


# ---- old body -> the keys service.references_upsert / competitors_upsert accept -----------------------------------------

REF_MAP = {
	"id": "id", "title": "title", "brand": "brand", "url": "url", "text": "text", "why": "why", "take": "take", "src": "src",
	"src_type": "src_type", "media": "media_type", "market": "market", "persona": "persona", "situation": "situation",
	"layer": "layer", "kind": "kind", "format": "format_no", "hook": "hook_no", "aware": "aware", "comp": "competitor_key",
	"date": "source_date", "metrics": "metrics", "feas": "feasibility", "feas_block": "feasibility_block",
	"feas_by": "feasibility_by", "feas_make": "feasibility_make",
}  # fmt: skip
COMP_MAP = {
	"k": "key", "name": "name", "group": "competitor_group", "market": "market", "tier": "tier", "ig": "ig_handle",
	"tiktok": "tiktok_handle", "site": "site", "adlib": "adlib_url", "summary": "summary", "stats": "stats",
	"needs_page_id": "needs_page_id",
}  # fmt: skip


def _image_url(img):
	if isinstance(img, dict):
		return img.get("a") or img.get("t")
	return img if isinstance(img, str) else None


def _translate(old: dict, table: dict) -> tuple[dict, list[str]]:
	out, left = {}, []
	for k, v in old.items():
		if k in table:
			out[table[k]] = v
		elif k in ("img", "image"):
			url = _image_url(v)
			if url:
				out["image_url"] = url
		else:
			left.append(k)
	return out, left


def ref_in(old: dict) -> tuple[dict, list[str]]:
	"""``(item for references_upsert, old keys the new Studio keeps for people or derives itself)``."""
	return _translate(old, REF_MAP)


def comp_in(old: dict) -> tuple[dict, list[str]]:
	out, left = _translate(old, COMP_MAP)
	if isinstance(out.get("stats"), dict):
		keep = ("followers", "live_ads", "outliers", "survivors")
		out["stats"] = {k: v for k, v in out["stats"].items() if k in keep and v is not None}
	return out, left
