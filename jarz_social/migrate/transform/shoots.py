"""Studio Shoot (6.1) and Studio Shot with its served pieces (6.2). Archived shoots and shots are not imported."""

from __future__ import annotations

from jarz_social.migrate.common import Problems, Ref, blank, cairo_dt, cint, date_of, jload, nn, num, owner_split, ref, stamps, text, time_of

STATUSES = ("Idea", "Prep", "Ready", "Shot", "Done", "Skipped")
BRIEF = ("why", "frame", "light", "action", "sound", "copy", "avoid", "check", "takes")


def build_shoots(src, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	cx = {r["id"]: jload(r.get("body"), {}) or {} for r in src.rows("cxshoot")}
	docs = []
	for r in src.rows("st_shoot"):
		sid = text(r.get("id"))
		if cint(r.get("archived")):
			continue
		status = text(r.get("status"))
		if status not in STATUSES:
			P.add("st_shoot", sid, "shoot_status_unknown", f"status {status!r}; imported as Idea")
			status = "Idea"
		assignee, team, problem = owner_split(r.get("owner"), r.get("team"), ctx.people)
		if problem:
			P.add("st_shoot", sid, "owner_unknown", problem)
		d = {
			"doctype": "Studio Shoot",
			"legacy_id": sid,
			"title": text(r.get("title")) or sid,
			"shoot_date": date_of(r.get("date")),
			"shoot_time": time_of(r.get("time")),
			"status": status,
			"place": nn(text(r.get("place"))),
			"people": nn(text(r.get("people"))),
			"kit": nn(text(r.get("kit"))),
			"notes": nn(text(r.get("notes"))),
			"footage": nn(text(cx.get(sid, {}).get("footage"))),
			"assignee": assignee,
			"assignee_team": team,
			"source_key": nn(text(r.get("key"))),
			"legacy_cal": nn(text(r.get("legacy_cal"))),
			"archived": 0,
		}
		if status == "Ready" and not d["shoot_date"]:
			P.add("st_shoot", sid, "shoot_ready_no_date", "status Ready needs a date; imported as Prep")
			d["status"] = "Prep"
		d.update(stamps(r))
		docs.append(d)
	return docs, P.items


def build_shots(src, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	live_shoots = {r["id"] for r in src.rows("st_shoot") if not cint(r.get("archived"))}
	serves: dict[int, list[str]] = {}
	for r in src.rows("st_shot_piece"):
		serves.setdefault(r.get("shot_id"), []).append(r.get("piece_id"))
	docs = []
	for r in src.rows("st_shot"):
		sid = text(r.get("id"))
		if cint(r.get("archived")):
			continue
		if r.get("shoot_id") not in live_shoots:
			P.add("st_shot", sid, "shot_shoot_missing", f"shoot {r.get('shoot_id')} is archived or missing; shot not imported")
			continue
		brief = jload(r.get("brief"), {}) or {}
		d = {
			"doctype": "Studio Shot",
			"legacy_id": sid,
			"shoot": Ref("Studio Shoot", r["shoot_id"]),
			"setup": nn(text(r.get("setup"))),
			"sort_order": num(r.get("ord")),
			"what": nn(text(r.get("what"))),
			"len_s": num(r.get("len_s")),
			"note": nn(text(r.get("note"))),
			"ar": nn(text(r.get("ar"))),
			"en": nn(text(r.get("en"))),
			"done": 1 if cint(r.get("done")) else 0,
		}
		for k in BRIEF:
			d["brief_" + k] = nn(text(brief.get(k)))
		if d["done"]:
			by = text(r.get("done_by"))
			d["done_by"] = ref("Studio Person", by) if by in ctx.people else None
			d["done_at"] = cairo_dt(r.get("done_at"))
		pieces, seen = [], set()
		for pid in serves.get(r.get("id"), []):
			if pid not in ctx.piece_rows:
				P.add("st_shot_piece", sid, "shot_piece_missing", f"piece {pid} does not exist; row skipped")
			elif pid not in seen:
				seen.add(pid)
				pieces.append({"piece": Ref("Studio Piece", pid)})
		d["pieces"] = pieces
		d["archived"] = 0
		d.update(stamps({"updated": r.get("updated")}, "x", "updated"))
		docs.append(d)
	return docs, P.items
