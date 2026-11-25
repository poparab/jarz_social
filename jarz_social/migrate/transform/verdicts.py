"""Studio Verdict (4.7), Studio Gate Check (4.8) and Studio Creative Reading (4.9)."""

from __future__ import annotations

from jarz_social.migrate.common import Problems, Ref, blank, cairo_dt, cint, date_of, dedupe, jdump, jload, nn, num, ref, text
from jarz_social.services.studio.fixlines import fix_line

LABELS = {"Run": "RUN", "Drop": "DROP", "Edit": "FIX", "Redo": "FIX", "Hold": None}
CHECK_KEYS = ("voice_en", "voice_ar", "facts", "type", "all")


def build_verdicts(src, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs = []
	have_final: set[str] = set()
	for r in src.rows("st_verdict"):
		vid, pid = text(r.get("id")), r.get("piece_id")
		if pid not in ctx.piece_rows:
			P.add("st_verdict", vid, "verdict_piece_missing", f"piece {pid} does not exist; skipped")
			continue
		phase = text(r.get("phase"))
		version = None
		if phase == "final":
			lid = ctx.verdict_version(r)
			if lid:
				version = Ref("Studio Version", lid)
				have_final.add(lid)
			else:
				P.add("st_verdict", vid, "verdict_no_version", f"final verdict of {pid}, which has no version; kept with no version")
		fixes = jload(r.get("fixes"), [])
		d = {
			"doctype": "Studio Verdict",
			"legacy_id": vid,
			"piece": Ref("Studio Piece", pid),
			"version": version,
			"phase": phase,
			"verdict": text(r.get("verdict")),
			"sell": num(r.get("sell")),
			"pct": num(r.get("pct")),
			"conf": nn(text(r.get("conf"))),
			"judged_on": date_of(r.get("at")) or date_of(r.get("created")),
			"batch": nn(text(r.get("batch"))),
			"why": nn(text(r.get("why"))),
			"stops": nn(text(r.get("stops"))),
			"fixes": [{"fix": line} for line in (fix_line(x) for x in (fixes if isinstance(fixes, list) else [])) if line],
			"stale": 1 if cint(r.get("stale")) else 0,
			"judged_by": nn(text(r.get("by"))) or "claude",
		}
		c = cairo_dt(r.get("created"))
		if c:
			d["creation"] = d["modified"] = c
		docs.append(d)
	# item-level labels (498 in the golden export): a Verdict on a Version that has no other final verdict
	for item, b in ctx.item_body.items():
		label = text(b.get("verdict"))
		if not label:
			continue
		if label not in LABELS:
			P.add("items", item, "item_label_unknown", f"label {label!r}; skipped")
			continue
		lid = ctx.version_of_item.get(item)
		if not lid:
			P.add("items", item, "item_label_on_asset", "the item is not a piece version and a verdict has no asset link; label not carried")
			continue
		if lid in have_final:
			continue
		pid = ctx.versions[lid]["piece"]
		d = {
			"doctype": "Studio Verdict",
			"legacy_id": f"lbl:{item}",
			"piece": Ref("Studio Piece", pid),
			"version": Ref("Studio Version", lid),
			"phase": "final",
			"verdict": LABELS[label],
			"judged_on": date_of(ctx.item_rows[item].get("updated")),
			"why": nn(text(b.get("verdictWhy"))),
			"judged_by": "review-room",
			"legacy_label": label,
			"stale": 0,
		}
		docs.append(d)
	return docs, P.items


def build_gates(src, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs = []
	for r in src.rows("st_gate"):
		gid, pid = text(r.get("id")), r.get("piece_id")
		if pid not in ctx.piece_rows:
			P.add("st_gate", gid, "gate_piece_missing", f"piece {pid} does not exist; skipped")
			continue
		key = text(r.get("check_key"))
		if key not in CHECK_KEYS or text(r.get("kind")) not in ("attest", "run"):
			P.add("st_gate", gid, "gate_key_unknown", f"kind {r.get('kind')!r} / check {key!r} not allowed; skipped")
			continue
		mid = text(r.get("media_id"))
		version = None
		if mid:
			lid = ctx.version_of_item.get(mid)
			if lid and ctx.versions[lid]["piece"] == pid:
				version = Ref("Studio Version", lid)
			else:
				P.add("st_gate", gid, "gate_file_not_a_version", f"file {mid!r} is not a version of {pid}; check kept with no version")
		ok = 1 if cint(r.get("ok")) else 0
		detail = nn(text(r.get("detail")))
		if not ok and not detail:
			detail = "(no detail recorded)"
		at = cairo_dt(r.get("at"))
		d = {
			"doctype": "Studio Gate Check",
			"legacy_id": gid,
			"piece": Ref("Studio Piece", pid),
			"version": version,
			"caption_hash": nn(text(r.get("cap_hash"))),
			"kind": text(r.get("kind")),
			"check_key": key,
			"ok": ok,
			"detail": detail,
			"checked_by": text(r.get("by")) or "claude",
			"at": at,
		}
		if at:
			d["creation"] = d["modified"] = at
		docs.append(d)
	return docs, P.items


def _flavour_rows(P, rid, raw, ctx):
	out = []
	for f in dedupe(x for x in (jload(raw, []) or []) if isinstance(x, str)):
		if f in ctx.flavours:
			out.append({"flavour": Ref("Studio Flavour", f)})
		else:
			P.add("st_shows", rid, "flavour_missing", f"flavour {f!r} does not exist; dropped from the reading")
	return out


def build_readings(src, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs, seen = [], set()
	for r in src.rows("st_shows"):
		pid, mid = r.get("piece_id"), r.get("media_id")
		rid = f"{pid}|{mid}"
		lid = ctx.version_of_item.get(mid)
		if lid and ctx.versions[lid]["piece"] == pid:
			target = ("version", Ref("Studio Version", lid))
		else:
			t = ctx.item_target(mid)
			if t is None:
				P.add("st_shows", rid, "reading_file_missing", f"file {mid!r} does not exist; skipped")
				continue
			target = t
		if target in seen:
			P.add("st_shows", rid, "reading_duplicate_target", "a reading of this file already exists; skipped")
			continue
		seen.add(target)
		label = text(r.get("label"))
		at = cairo_dt(r.get("at"))
		d = {
			"doctype": "Studio Creative Reading",
			"legacy_id": rid,
			target[0]: target[1],
			"text_ar": nn(text(r.get("text_ar"))),
			"text_en": nn(text(r.get("text_en"))),
			"flavours_named": _flavour_rows(P, rid, r.get("flavours_named"), ctx),
			"flavours_shown": _flavour_rows(P, rid, r.get("flavours_shown"), ctx),
			"prices_json": jdump(jload(r.get("prices"), [])),
			"claims_json": jdump(jload(r.get("claims"), [])),
			"date_words_json": jdump(jload(r.get("date_words"), [])),
			"date_ref": date_of(r.get("date_ref")),
			"label": label if label in ("old", "new") else None,
			"tease": 1 if cint(r.get("tease")) else 0,
			"read_by": nn(text(r.get("by"))),
			"at": at,
		}
		if at:
			d["creation"] = d["modified"] = at
		docs.append(d)
	return docs, P.items
