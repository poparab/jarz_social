"""Studio Competitor (7.1), Studio Reference (7.2) and Studio Ref Link (6.3). ``hist`` is not migrated (14)."""

from __future__ import annotations

from jarz_social.migrate.common import Problems, Ref, blank, cairo_dt, cint, date_of, jdump, jload, nn, num, ref, stamps, text
from jarz_social.migrate.source import Export

GROUPS = ("eg-dessert", "eg-cafe", "oom")
MARKETS = ("EG", "GCC", "MENA", "UK", "EU", "US", "IN", "AU", "TR", "OTHER")
STATUS = {"new": "New", "short": "Shortlisted", "queued": "For a shoot", "made": "Remade", "retired": "Dropped"}
SRC_TYPES = ("meta_ad", "tiktok_ad", "ig_post", "ig_reel", "other")
MEDIA = ("static", "reel", "carousel")
PERSONAS = ("household", "self", "both")
SITUATIONS = ("house", "me", "guests", "gift", "office", "other")
LAYERS = ("hero", "hub", "hygiene")
KINDS = ("Aesthetic", "Founder", "Product", "UGC")
FEAS = ("inbox", "can", "needs", "cant", "used")
METRIC_KEYS = ("copies", "days", "engagement", "lift", "likes", "rank", "reach", "survivor", "usual", "views")


def _sel(P, table, lid, field, v, allowed):
	v = text(v)
	if not v:
		return None
	if v not in allowed:
		P.add(table, lid, "select_value_unknown", f"{field} {v!r} is not an allowed value; left empty")
		return None
	return v


def _rng(P, table, lid, field, v, lo, hi):
	if v is None or v == "":
		return None
	n = cint(v, -999)
	if not lo <= n <= hi:
		P.add(table, lid, "number_out_of_range", f"{field} {v!r} is not {lo} to {hi}; left empty")
		return None
	return n


def _notes(v) -> list[dict]:
	out = []
	for n in v if isinstance(v, list) else []:
		if isinstance(n, dict) and not blank(n.get("c")):
			out.append({"author_key": nn(text(n.get("k"))), "author_name": nn(text(n.get("n"))), "at": cairo_dt(n.get("t")), "text": n["c"]})
	return out


def build_competitors(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs = []
	for r in src.rows("comp"):
		k = text(r.get("k"))
		b = jload(r.get("body"), {}) or {}
		group = text(b.get("group"))
		if group not in GROUPS:
			P.add("comp", k, "competitor_group_unknown", f"group {group!r}; imported as oom")
			group = "oom"
		stats = b.get("stats") if isinstance(b.get("stats"), dict) else {}
		removed = b.get("removed") if isinstance(b.get("removed"), dict) and b.get("removed") else None
		added = b.get("added") if isinstance(b.get("added"), dict) else {}
		d = {
			"doctype": "Studio Competitor",
			"legacy_id": k,
			"competitor_key": k,
			"competitor_name": text(b.get("name")) or k,
			"competitor_group": group,
			"market": _sel(P, "comp", k, "market", b.get("market"), MARKETS),
			"tier": _sel(P, "comp", k, "tier", b.get("tier"), ("A", "B")),
			"ig_handle": nn(text(b.get("ig"))),
			"tiktok_handle": nn(text(b.get("tiktok"))),
			"site": nn(text(b.get("site"))),
			"adlib_url": nn(text(b.get("adlib"))),
			"needs_page_id": 1 if b.get("needs_page_id") else 0,
			"summary": nn(text(b.get("summary"))),
			"followers": None if stats.get("followers") is None else cint(stats.get("followers")),
			"live_ads": None if stats.get("live_ads") is None else cint(stats.get("live_ads")),
			"outliers": None if stats.get("outliers") is None else cint(stats.get("outliers")),
			"survivors": None if stats.get("survivors") is None else cint(stats.get("survivors")),
			"image": ctx.media.ref(ctx.comp_image.get(k)),
			"competitor_status": "Removed" if removed else "Active",
			"added_by": nn(text(added.get("k"))),
			"added_at": cairo_dt(added.get("t")),
			"notes": _notes(b.get("notes")),
		}
		if removed:
			d["removed_by"] = nn(text(removed.get("k")))
			d["removed_at"] = cairo_dt(removed.get("t"))
			d["removed_why"] = text(removed.get("why")) or "(no reason recorded)"
			if blank(removed.get("why")):
				P.add("comp", k, "removed_no_reason", "removed with no reason; a placeholder reason is stored")
		d.update(stamps({"updated": r.get("updated")}, "x", "updated"))
		docs.append(d)
	return docs, P.items


def build_references(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	comps = {r["k"] for r in src.rows("comp")}
	docs = []
	for r in src.rows("ref"):
		rid = text(r.get("id"))
		b = jload(r.get("body"), {}) or {}
		status = STATUS.get(text(r.get("status")))
		if status is None:
			P.add("ref", rid, "reference_status_unknown", f"status {r.get('status')!r}; imported as New")
			status = "New"
		comp = text(b.get("comp"))
		if comp and comp not in comps:
			P.add("ref", rid, "competitor_missing", f"competitor {comp!r} does not exist; link left empty")
			comp = ""
		links = [
			{"label": nn(text(x.get("l"))), "url": x["u"]}
			for x in (b.get("links") if isinstance(b.get("links"), list) else [])
			if isinstance(x, dict) and not blank(x.get("u"))
		]
		made, seen = [], set()
		for mid in b.get("made") if isinstance(b.get("made"), list) else []:
			t = ctx.item_target(text(mid))
			if t is None:
				P.add("ref", rid, "made_item_missing", f"remade as {mid!r}, which does not exist; row skipped")
			elif (t[1] not in seen):
				seen.add(t[1])
				made.append({t[0]: t[1]})
		if made and status not in ("Remade", "Dropped"):
			P.add("ref", rid, "reference_status_forced", f"has made rows, so status {status} becomes Remade (the 7.2 rule)")
			status = "Remade"
		metrics = b.get("metrics") if isinstance(b.get("metrics"), dict) else {}
		metrics = {k: v for k, v in metrics.items() if k in METRIC_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool)}
		remake = text(b.get("remake"))
		d = {
			"doctype": "Studio Reference",
			"legacy_id": rid,
			"reference_id": rid,
			"title": text(b.get("title")) or rid,
			"brand": nn(text(b.get("brand"))),
			"competitor": ref("Studio Competitor", comp),
			"status": status,
			"src": nn(text(b.get("src"))),
			"src_type": _sel(P, "ref", rid, "src_type", b.get("src_type"), SRC_TYPES),
			"media_type": _sel(P, "ref", rid, "media", b.get("media"), MEDIA),
			"url": nn(text(b.get("url"))),
			"source_date": date_of(b.get("date")),
			"text": nn(text(b.get("text"))),
			"why": nn(text(b.get("why"))),
			"take": nn(text(b.get("take"))),
			"remake": remake if remake in ("ok", "learn") else None,
			"market": _sel(P, "ref", rid, "market", b.get("market"), MARKETS),
			"format_no": _rng(P, "ref", rid, "format", b.get("format"), 1, 14),
			"hook_no": _rng(P, "ref", rid, "hook", b.get("hook"), 1, 12),
			"aware": _rng(P, "ref", rid, "aware", b.get("aware"), 1, 5),
			"persona": _sel(P, "ref", rid, "persona", b.get("persona"), PERSONAS),
			"situation": _sel(P, "ref", rid, "situation", b.get("situation"), SITUATIONS),
			"layer": _sel(P, "ref", rid, "layer", b.get("layer"), LAYERS),
			"kind": _sel(P, "ref", rid, "kind", b.get("kind"), KINDS),
			"feasibility": _sel(P, "ref", rid, "feas", b.get("feas"), FEAS),
			"feasibility_block": nn(text(b.get("feas_block"))),
			"feasibility_by": nn(text(b.get("feas_by"))),
			"feasibility_make": nn(text(b.get("feas_make"))),
			"image": ctx.media.ref(ctx.ref_image.get(rid)),
			"metrics_json": jdump(metrics) if metrics else None,
			"locked": 1 if b.get("locked") else 0,
			"added_by": nn(text(b.get("by"))),
			"links": links,
			"made": made,
			"notes": _notes(b.get("notes")),
		}
		if status == "Dropped" and not d["notes"]:
			P.add("ref", rid, "dropped_no_note", "Dropped with no note (the 7.2 rule asks for one); imported as is")
		d.update(stamps(r))
		docs.append(d)
	return docs, P.items


def build_ref_links(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	refs = {r["id"] for r in src.rows("ref")}
	live_shots = {r["id"] for r in src.rows("st_shot") if not cint(r.get("archived"))}
	live_shoots = {r["id"] for r in src.rows("st_shoot") if not cint(r.get("archived"))}
	shot_ok = {r["id"] for r in src.rows("st_shot") if r["id"] in live_shots and r.get("shoot_id") in live_shoots}
	docs, seen = [], set()
	for r in src.rows("st_ref_link"):
		lid = text(r.get("id"))
		if r.get("ref_id") not in refs:
			P.add("st_ref_link", lid, "ref_link_reference_missing", f"reference {r.get('ref_id')} does not exist; skipped")
			continue
		shot, piece = r.get("shot_id"), r.get("piece_id")
		if shot is not None and shot not in shot_ok:
			P.add("st_ref_link", lid, "ref_link_shot_not_imported", f"shot {shot} is archived or missing; link skipped")
			continue
		if piece is not None and piece not in ctx.piece_rows:
			P.add("st_ref_link", lid, "ref_link_piece_missing", f"piece {piece} does not exist; link skipped")
			continue
		key = (r["ref_id"], shot, piece)
		if key in seen:
			P.add("st_ref_link", lid, "ref_link_duplicate", "same reference and target already linked; skipped")
			continue
		seen.add(key)
		grade = text(r.get("grade"))
		by = nn(text(r.get("judged_by")))
		if grade and not by:
			by = "claude"
			P.add("st_ref_link", lid, "ref_link_grade_no_judge", "graded with no judge named; judge set to claude")
		d = {
			"doctype": "Studio Ref Link",
			"legacy_id": lid,
			"reference": Ref("Studio Reference", r["ref_id"]),
			"shot": Ref("Studio Shot", text(shot)) if shot is not None else None,
			"piece": Ref("Studio Piece", piece) if piece is not None else None,
			"grade": grade if grade in ("strong", "weak") else None,
			"real": 1 if cint(r.get("real"), 1) else 0,
			"judged_by": by,
			"judged_at": cairo_dt(r.get("judged_at")),
			"note": nn(text(r.get("note"))),
		}
		docs.append(d)
	return docs, P.items
