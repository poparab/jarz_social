"""Studio Round and Studio Ad (8.1, 8.2), and Studio Task (6.4). Ad numbers (st_metric) are not carried."""

from __future__ import annotations

from jarz_social.migrate.common import Problems, Ref, blank, cairo_dt, cint, date_of, jload, nn, num, owner_split, ref, stamps, text, time_of
from jarz_social.migrate.source import Export

AD_STATES = {"": None, "testing": "Testing", "winner": "Winner", "one_more": "One more round", "off": "Off", "cbo": "In scale"}


def build_rounds(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs = []
	for r in src.rows("st_round"):
		rid = text(r.get("id"))
		ld = date_of(r.get("launch_date"))
		if not ld:
			P.add("st_round", rid, "round_no_date", "round has no launch date; skipped")
			continue
		assignee, _t, problem = owner_split(r.get("owner"), None, ctx.people)
		if problem:
			P.add("st_round", rid, "owner_unknown", problem)
		meta = text(r.get("meta"))
		d = {
			"doctype": "Studio Round",
			"legacy_id": rid,
			"round_code": rid,
			"title": nn(text(r.get("title"))),
			"launch_date": ld,
			"assignee": assignee,
			"note": nn(text(r.get("note"))),
			"meta_json": None if meta in ("", "{}") else meta,
			"archived": 1 if cint(r.get("archived")) else 0,
		}
		d.update(stamps(r))
		docs.append(d)
	return docs, P.items


def _meta_ad_ids(src: Export) -> dict:
	best: dict = {}
	for r in src.rows("st_metric"):
		if r.get("src") != "meta":
			continue
		ads = (jload(r.get("body"), {}) or {}).get("ads")
		aid = text(ads[0].get("ad_id")) if isinstance(ads, list) and ads and isinstance(ads[0], dict) else ""
		if aid and (r["ad_id"] not in best or text(r.get("date")) >= best[r["ad_id"]][0]):
			best[r["ad_id"]] = (text(r.get("date")), aid)
	return {k: v[1] for k, v in best.items()}


def _headlines(ad: dict) -> tuple[str | None, str | None]:
	ar, en = nn(text(ad.get("headline_ar"))), nn(text(ad.get("headline_en")))
	h = text(ad.get("headline"))
	if h and not ar and not en:
		if any("؀" <= ch <= "ۿ" for ch in h):
			ar = h
		else:
			en = h
	return ar, en


def build_ads(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	rounds = {r["id"] for r in src.rows("st_round") if date_of(r.get("launch_date"))}
	meta_ids = _meta_ad_ids(src)
	docs = []
	for r in src.rows("st_ad"):
		aid = text(r.get("id"))
		name = text(r.get("name"))
		if not name:
			P.add("st_ad", aid, "ad_no_name", "ad has no name; skipped")
			continue
		state = AD_STATES.get(text(r.get("state")))
		if text(r.get("state")) not in AD_STATES:
			P.add("st_ad", aid, "ad_state_unknown", f"state {r.get('state')!r}; imported with no state")
		pid = text(r.get("piece_id"))
		if pid and pid not in ctx.piece_rows:
			P.add("st_ad", aid, "ad_piece_missing", f"piece {pid} does not exist; link left empty")
			pid = ""
		mid = text(r.get("media_id"))
		version, legacy_media = None, None
		lid = ctx.version_of_item.get(mid) if mid else None
		if lid and (not pid or ctx.versions[lid]["piece"] == pid):
			version = Ref("Studio Version", lid)
		elif mid:
			legacy_media = mid
			if lid:
				P.add("st_ad", aid, "ad_version_other_piece", f"file {mid} is a version of another piece; kept as the old file id only")
		rid = text(r.get("round_id"))
		if rid and rid not in rounds:
			P.add("st_ad", aid, "ad_round_missing", f"round {rid} does not exist; link left empty")
			rid = ""
		if state and not rid:
			P.add("st_ad", aid, "ad_state_no_round", f"state {state} but no round (the 8.2 rule asks for one); imported as is")
		ad = (ctx.item_body.get(mid, {}) or {}).get("ad") if mid else None
		ad = ad if isinstance(ad, dict) else {}
		ar, en = _headlines(ad)
		d = {
			"doctype": "Studio Ad",
			"legacy_id": aid,
			"ad_name": name,
			"piece": ref("Studio Piece", pid),
			"version": version,
			"round": ref("Studio Round", rid),
			"adset": nn(text(r.get("adset"))),
			"meta_ad_id": nn(text(r.get("meta_ad_id"))) or meta_ids.get(r.get("id")),
			"state": state,
			"cbo_on": date_of(r.get("cbo_on")),
			"headline_ar": ar,
			"headline_en": en,
			"primary_text": nn(text(ad.get("primary"))),
			"legacy_media_id": legacy_media,
			"archived": 1 if cint(r.get("archived")) else 0,
		}
		d.update(stamps(r))
		docs.append(d)
	return docs, P.items


def build_tasks(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	shoots = {r["id"] for r in src.rows("st_shoot") if not cint(r.get("archived"))}
	docs = []
	for r in src.rows("st_task"):
		tid = text(r.get("id"))
		kind = text(r.get("kind"))
		if kind in ("story", "tick"):
			continue  # story tasks become pieces (13.4); ticks are derived (14)
		if kind not in ("todo", "prep"):
			P.add("st_task", tid, "task_kind_unknown", f"kind {kind!r}; skipped")
			continue
		assignee, team, problem = owner_split(r.get("owner"), r.get("team"), ctx.people)
		if problem:
			P.add("st_task", tid, "owner_unknown", problem)
		shoot = text(r.get("shoot_id"))
		if shoot and shoot not in shoots:
			P.add("st_task", tid, "task_shoot_not_imported", f"shoot {shoot} is archived or missing; link left empty")
			shoot = ""
		if kind == "prep" and not shoot:
			P.add("st_task", tid, "prep_shoot_not_imported", "a prep task of an archived or missing shoot; not imported")
			continue
		piece = text(r.get("piece_id"))
		if piece and piece not in ctx.piece_rows:
			P.add("st_task", tid, "task_piece_missing", f"piece {piece} does not exist; link left empty")
			piece = ""
		post = text(r.get("post_id"))
		if post and post not in ctx.live_post_ids:
			P.add("st_task", tid, "task_post_not_imported", f"post {post} is not imported; link left empty")
			post = ""
		done, skipped = (1 if cint(r.get("done")) else 0), (1 if cint(r.get("skipped")) else 0)
		if done and skipped:
			P.add("st_task", tid, "task_done_and_skipped", "both done and skipped; imported as done")
			skipped = 0
		by = text(r.get("done_by"))
		# The old Studio kept no tick time for some done tasks. The best true time left is when the task was made (the
		# table has no later stamp); a done task is never left without one, so the controller never has to invent "now".
		done_at = (cairo_dt(r.get("done_at")) or cairo_dt(r.get("created"))) if done else None
		d = {
			"doctype": "Studio Task",
			"legacy_id": tid,
			"kind": kind,
			"text": text(r.get("text")) or f"Task {tid}",
			"assignee": assignee,
			"assignee_team": team,
			"due": date_of(r.get("due")),
			"due_time": time_of(r.get("time")),
			"done": done,
			"skipped": skipped,
			"done_by": ref("Studio Person", by) if done and by in ctx.people else None,
			"done_at": done_at,
			"shoot": ref("Studio Shoot", shoot),
			"piece": ref("Studio Piece", piece),
			"post": ref("Social Post", post),
			"src_key": nn(text(r.get("src_key"))),
			"note": nn(text(r.get("note"))),
			"sort_order": num(r.get("ord")),
			"archived": 1 if cint(r.get("archived")) else 0,
		}
		if by and by not in ctx.people:
			P.add("st_task", tid, "person_not_in_people", f"done by {by!r}, who is not a person; left empty")
		d.update(stamps(r, "created", "created"))
		docs.append(d)
	return docs, P.items
