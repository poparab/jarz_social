"""Studio Piece with its script lines and flavours (DATA_MODEL 4.2). Stages are kept exactly as they were (12.1)."""

from __future__ import annotations

from jarz_social.migrate.common import Problems, Ref, blank, cairo_dt, cint, nn, owner_split, ref, stamps, text
from jarz_social.migrate.source import Export

STAGES = ("Idea", "Script", "To shoot", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read")
WAIVER_FROM = STAGES.index("In review")
USES = ("Feed only", "Feed + paid", "Trial only", "Trial + paid", "Paid only", "Stories only")
PERSONAS = ("Household", "Self-treater")
SITUATIONS = ("Jars for the house", "One jar for me", "Guests are coming", "A gift to send", "Office lunch", "Other")
LAYERS = ("Hero", "Hub", "Hygiene")
ROUTES = ("Real shoot", "Flow 3D static", "AI video")
FORMATS = ("reel", "trial", "static", "carousel", "story")
LANG_ORDER = {"ar": 0, "broll": 1, "en": 2}


def _select(P: Problems, table: str, lid: str, field: str, value, allowed) -> str | None:
	v = text(value)
	if not v:
		return None
	if v not in allowed:
		P.add(table, lid, "select_value_unknown", f"{field} {v!r} is not an allowed value; left empty")
		return None
	return v


def waived(stage: str) -> int:
	return 1 if stage in STAGES and STAGES.index(stage) >= WAIVER_FROM else 0


def build(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	people = ctx.people
	lines: dict[str, list[dict]] = {}
	for r in src.rows("st_script_line"):
		lines.setdefault(r.get("piece_id"), []).append(r)
	flav: dict[str, list[str]] = {}
	for r in src.rows("st_piece_flavour"):
		flav.setdefault(r.get("piece_id"), []).append(r.get("flavour_id"))
	moments = {r["id"] for r in src.rows("st_moment")}
	docs = []
	for pid, r in ctx.piece_rows.items():
		fmt = text(r.get("fmt"))
		if fmt not in FORMATS:
			P.add("st_piece", pid, "format_unknown", f"fmt {fmt!r}; imported as reel")
			fmt = "reel"
		stage = text(r.get("stage"))
		if stage not in STAGES:
			P.add("st_piece", pid, "stage_unknown", f"stage {stage!r}; imported at Idea")
			stage = "Idea"
		assignee, team, problem = owner_split(r.get("owner"), r.get("team"), people)
		if problem:
			P.add("st_piece", pid, "owner_unknown", problem)
		level = cint(r.get("level"), 0)
		if r.get("level") is None or level < 1 or level > 5:
			if r.get("level") is not None:
				P.add("st_piece", pid, "level_out_of_range", f"level {r.get('level')!r} is not 1 to 5; left empty")
			level = None
		launch = text(r.get("launch_id"))
		if launch and launch not in moments:
			P.add("st_piece", pid, "launch_missing", f"launch moment {launch} does not exist; link left empty")
			launch = ""
		d = {
			"doctype": "Studio Piece",
			"legacy_id": pid,
			"title": text(r.get("title")) or pid,
			"title_ar": nn(text(r.get("title_ar"))),
			"format": fmt,
			"use": _select(P, "st_piece", pid, "use", r.get("use"), USES),
			"series": nn(text(r.get("series"))),
			"persona": _select(P, "st_piece", pid, "persona", r.get("persona"), PERSONAS),
			"situation": _select(P, "st_piece", pid, "situation", r.get("situation"), SITUATIONS),
			"layer": _select(P, "st_piece", pid, "layer", r.get("layer"), LAYERS),
			"level": level,
			"no_flavour": 1 if cint(r.get("no_flavour")) else 0,
			"launch": ref("Studio Moment", launch),
			"stage": stage,
			"parked": nn(text(r.get("parked"))),
			"parked_by": nn(text(r.get("parked_by"))),
			"parked_at": cairo_dt(r.get("parked_at")),
			"assignee": assignee,
			"assignee_team": team,
			"route": _select(P, "st_piece", pid, "route", r.get("route"), ROUTES),
			"lane": nn(text(r.get("lane"))),
			"batch": nn(text(r.get("batch"))),
			"legacy_gate_waived": waived(stage),
			"script_len": nn(text(r.get("script_len"))),
			"script_opening": nn(text(r.get("script_opening"))),
			"script_screen_ar": nn(text(r.get("script_screen_ar"))),
			"script_screen_en": nn(text(r.get("script_screen_en"))),
			"script_block": nn(text(r.get("script_block"))),
			"script_holds": nn(text(r.get("script_holds"))),
			"script_notes": nn(text(r.get("script_notes"))),
			"own_text": nn(text(r.get("own_text"))),
			"ad_copy": nn(text(r.get("ad_copy"))),
			"note": nn(text(r.get("note"))),
			"flag": nn(text(r.get("flag"))),
			"why": nn(text(r.get("why"))),
			"score": nn(text(r.get("score"))),
			"source_key": nn(text(r.get("key"))),
			"archived": 1 if cint(r.get("archived")) else 0,
		}
		rows = []
		for ln in sorted(lines.get(pid, []), key=lambda x: (LANG_ORDER.get(x.get("lang"), 9), cint(x.get("ord")), cint(x.get("id")))):
			if blank(ln.get("line")) or ln.get("lang") not in LANG_ORDER:
				P.add("st_script_line", ln.get("id"), "script_line_bad", f"piece {pid}: empty line or unknown lang {ln.get('lang')!r}; skipped")
				continue
			rows.append({"lang": ln["lang"], "t": nn(text(ln.get("t"))), "line": ln["line"]})
		d["script_lines"] = rows
		fl, seen = [], set()
		for fid in flav.get(pid, []):
			if fid not in ctx.flavours:
				P.add("st_piece_flavour", pid, "flavour_missing", f"flavour {fid} does not exist; row skipped")
			elif fid not in seen:
				seen.add(fid)
				fl.append({"flavour": Ref("Studio Flavour", fid)})
		d["flavours"] = fl
		d.update(stamps(r))
		docs.append(d)
	for pid in lines:
		if pid not in ctx.piece_rows:
			P.add("st_script_line", pid, "script_piece_missing", "script lines of a piece that does not exist; skipped")
	return docs, P.items
