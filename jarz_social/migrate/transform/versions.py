"""Studio Version (4.4, 13.3), Studio Asset (4.10) and the review outcome stored on the Version (4.6)."""

from __future__ import annotations

from jarz_social.migrate.common import (
	Problems, Ref, blank, cairo_dt, cint, dedupe, jload, nn, owner_split, ref, stamps, text,
)  # fmt: skip
from jarz_social.migrate.source import Export
from jarz_social.services.studio.current_version import compute_is_current

AD_ROUTES = ("ads + feed", "ad only", "feed only", "hold", "off")
POST_STAGES = ("Approved", "Scheduled", "Posted", "Read")
CATEGORIES = ("customers", "delivery", "jars", "kitchen", "other", "team")
KIND_MAP = {"video": "video", "static": "static", "image": "static", "carousel": "carousel"}


def _tags(b: dict) -> str | None:
	out = []
	for k in ("tags", "xtags"):
		v = b.get(k)
		if isinstance(v, list):
			out += [text(x) for x in v if text(x)]
	return "\n".join(dedupe(out)) or None


def _route(P, table, lid, b):
	r = text(b.get("route"))
	if not r:
		return None
	if r in AD_ROUTES:
		return r
	if r == "ads":
		return "ads + feed"
	if r != "library":  # 'library' is the old shelf marker, not a route
		P.add(table, lid, "route_unknown", f"route {r!r} is not an ad route; left empty")
	return None


def _common(P, table, lid, row, b, ctx) -> dict:
	return {
		"title": text(b.get("title")) or lid,
		"rating_open": 1 if text(row.get("status")) == "open" else 0,
		"hidden": 1 if b.get("hide") else 0,
		"ad_route": _route(P, table, lid, b),
		"theme": nn(text(b.get("theme"))),
		"tags": _tags(b),
		"rate_prompt": nn(text(b.get("note"))),
		"team_note": nn(text(b.get("xnote"))),
		"batch": nn(text(b.get("batch"))),
		"batch_name": nn(text(b.get("batchName"))),
		"legacy_group": nn(text(b.get("group"))),
		"legacy_v": cint(b.get("v")) if b.get("v") is not None else None,
		"legacy_where": nn(text(b.get("where"))),
	}


def current_version(ctx, pid: str) -> str | None:
	"""The is_current version of a piece (section 10) as a version legacy id: ``versions.compute_is_current`` on the
	piece's versions, the same function the site uses (the last version goes out; hidden does not matter)."""
	rows = []
	for no, lid, created in ctx.piece_versions(pid):
		b = ctx.item_body.get(ctx.versions[lid]["item"], {})
		rows.append({"name": lid, "version_no": no, "creation": created, "hidden": 1 if b.get("hide") else 0, "tags": _tags(b), "piece": pid})
	return compute_is_current(rows, piece_owned=True)


def review_outcomes(src: Export, ctx, P: Problems) -> dict[str, dict]:
	"""``{version legacy id: {outcome, by, at, reason}}`` from st_review and the piece stage (4.4)."""
	out: dict[str, dict] = {}
	for r in sorted(src.rows("st_review"), key=lambda x: cint(x.get("id"))):
		oc = text(r.get("outcome"))
		if oc not in ("approved", "auto", "fixed"):
			continue  # '' and withdrawn are dropped (14)
		gate = jload(r.get("gate"), {}) or {}
		mid = text(gate.get("media_id"))
		lid = ctx.version_of_item.get(mid)
		if not lid or ctx.versions.get(lid, {}).get("piece") != r.get("piece_id"):
			P.add("st_review", r.get("id"), "review_no_version", f"review of {r.get('piece_id')} names file {mid!r}, which is not one of its versions; outcome not carried")
			continue
		out[lid] = {
			"outcome": "Fix" if oc == "fixed" else "Approved",
			"by": nn(text(r.get("outcome_by"))),
			"at": cairo_dt(r.get("outcome_at")),
			"reason": nn(text(r.get("note"))),
		}
	for pid, pr in ctx.piece_rows.items():
		if pr.get("stage") in POST_STAGES:
			cur = current_version(ctx, pid)
			if cur and cur not in out:
				out[cur] = {"outcome": "Approved", "by": None, "at": None, "reason": None}
	return out


def build_versions(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	outcomes = review_outcomes(src, ctx, P)
	voted = {r.get("item") for r in src.rows("votes")}
	verdict_lids = {ctx.verdict_version(r) for r in src.rows("st_verdict") if r.get("phase") == "final"}
	docs = []
	for lid, v in ctx.versions.items():
		item = v["item"]
		row, b = ctx.item_rows[item], ctx.item_body[item]
		kind = KIND_MAP.get(text(b.get("kind")))
		if kind is None:
			P.add("items", item, "version_kind_unknown", f"kind {b.get('kind')!r}; imported as static")
			kind = "static"
		media = [{"media": ctx.media.ref(m), "lang": l} for m, l in ctx.item_media.get(item, []) if ctx.media.ref(m)]
		if not media:
			P.add("items", item, "version_no_media", "item has no media files; imported with an empty Files table")
		d = {"doctype": "Studio Version", "legacy_id": lid, "piece": Ref("Studio Piece", v["piece"]), "version_no": v["no"], "kind": kind, "media": media}
		d.update(_common(P, "items", item, row, b, ctx))
		orig = b.get("orig") if isinstance(b.get("orig"), dict) else {}
		if orig.get("a"):
			mid = ctx.media.add(f"orig:{item}", orig.get("a"), table="items", source="legacy_item", kind="image", w=orig.get("w"), h=orig.get("h"))
			d["origin_media"] = ctx.media.ref(mid)
		d["origin_brand"] = nn(text(orig.get("brand")))
		d["origin_reach"] = nn(text(orig.get("reach")))
		d["prev_vote_note"] = nn(text(b.get("prev")))
		ad = b.get("ad") if isinstance(b.get("ad"), dict) else {}
		d["ad_primary"] = nn(text(ad.get("primary")))
		oc = outcomes.get(lid)
		if oc:
			d["review_outcome"] = oc["outcome"]
			if oc["outcome"] == "Fix":
				d["review_reason"] = oc["reason"] or "Sent back (migrated, no reason recorded)"
			d["reviewed_at"] = oc["at"]
			d["legacy_reviewed_by"] = oc["by"]
		piece = ctx.piece_rows[v["piece"]]
		d["locked"] = 1 if (item in voted or lid in verdict_lids or oc or (piece.get("stage") in ("Posted", "Read") and current_version(ctx, v["piece"]) == lid)) else 0
		d.update(stamps({"created": b.get("created"), "updated": row.get("updated")}))
		docs.append(d)
	return docs, P.items


def asset_kind(b: dict) -> str:
	lib = text(b.get("lib"))
	if lib == "kitchen":
		return "Kitchen shot"
	if lib == "template":
		return "Template"
	if lib == "calendar":
		return "Old creative"
	if "story" in [text(t) for t in (b.get("tags") or [])]:
		return "Story frame"
	return "Old creative"


def build_assets(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs = []
	for item, lid in ctx.asset_of_item.items():
		row, b = ctx.item_rows[item], ctx.item_body[item]
		kind = asset_kind(b)
		base = {"doctype": "Studio Asset", "kind": kind, "status": "New", "archived": 0}
		base.update(_common(P, "items", item, row, b, ctx))
		base.update(stamps({"created": b.get("created"), "updated": row.get("updated")}))
		entries = [ctx.media.ref(m) for m, _l in ctx.item_media.get(item, [])]
		entries = [e for e in entries if e]
		if not entries:
			P.add("items", item, "item_no_media", "item has no media files; asset imported without a file")
			entries = [None]
		title = base["title"]
		for n, m in enumerate(entries):
			d = dict(base)
			d["legacy_id"] = item if n == 0 else f"{item}#{n}"
			if n:
				d["title"] = f"{title} ({n + 1})"
				P.add("items", item, "asset_extra_media", f"media entry {n + 1} of {len(entries)} imported as its own asset {d['legacy_id']}")
			d["media"] = m
			docs.append(d)
	people = ctx.people
	for r in src.rows("story"):
		b = jload(r.get("body"), {}) or {}
		sid = r["id"]
		kind = "Clip" if text(b.get("kind")) == "video" else "Story photo"
		cat = text(b.get("cat"))
		status = {"new": "New", "used": "Used", "skip": "Skipped"}.get(text(r.get("status")))
		if status is None:
			P.add("story", sid, "story_status_unknown", f"status {r.get('status')!r}; imported as New")
			status = "New"
		fl = text(b.get("flavour"))
		if fl and fl not in ctx.flavours:
			P.add("story", sid, "flavour_missing", f"flavour {fl!r} does not exist; left empty")
			fl = ""
		by = text(b.get("statusBy"))
		if by and by not in people:
			P.add("story", sid, "person_not_in_people", f"status set by {by!r}, who is not a person; left empty")
			by = ""
		up = text(b.get("by"))
		if up and up not in people:
			up = ""  # 'claude' uploads: no person row
		d = {
			"doctype": "Studio Asset",
			"legacy_id": sid,
			"title": text(b.get("note"))[:140] or f"Story inbox {sid}",
			"kind": kind,
			"media": ctx.media.ref(ctx.story_media.get(sid)),
			"flavour": ref("Studio Flavour", fl),
			"category": cat if cat in CATEGORIES else None,
			"status": status,
			"status_by": ref("Studio Person", by),
			"status_at": cairo_dt(b.get("statusAt")),
			"note": nn(text(b.get("note"))),
			"uploaded_by": ref("Studio Person", up),
			"rating_open": 0,
			"hidden": 0,
			"archived": 0,
		}
		d.update(stamps(r, "created", "created"))
		docs.append(d)
	return docs, P.items
