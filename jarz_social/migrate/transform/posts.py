"""Social Post (5.1), Post Results (5.3), Publish Log (5.4) and Studio Actual (5.7).

A planned post is imported as ``Draft``; ``scheduling.advance`` (another package) moves it on after the import.
Nothing here publishes anything: ``Social Account Settings.publishing_enabled`` stays 0 (section 0).
"""

from __future__ import annotations

from jarz_social.migrate.common import (
	Problems, Ref, blank, cairo_dt, cint, jdump, nn, num, owner_split, ref, slot, stamps, text,
)  # fmt: skip
from jarz_social.migrate.source import Export

CHANNELS = {
	# channel: (post_type, trial_reel, share_to_feed, post_to_instagram, post_to_tiktok, graduation_flag)
	"Feed reel": ("Reel", 0, 1, 1, 0, None),
	"Trial reel": ("Reel", 1, 0, 1, 0, None),
	"Trial reel → feed": ("Reel", 1, 0, 1, 0, "Graduate"),
	"Feed static": ("Image", 0, 0, 1, 0, None),
	"Feed carousel": ("Carousel", 0, 0, 1, 0, None),
	"TikTok": ("Reel", 0, 0, 0, 1, None),
	"Story": ("Story", 0, 0, 1, 0, None),
}
BY_HAND_CHANNELS = ("Feed static", "Feed carousel", "Story")
LEDGER_CHANNEL = {"tt_posted.json": "TikTok"}


def posted_how(by: str) -> str | None:
	by = text(by)
	if not by:
		return None
	if by in ("claude", "server"):
		return "system"
	if by == "instagram":
		return "matched"
	return "hand"


def legacy_status(old: str, piece_stage: str | None, posting_mode: str) -> str | None:
	"""Social Post status from the old post status (DATA_MODEL 5.1). A planned post is a Draft (it still has to pass
	its pre-post check), except a system-posted one of a piece the old system had at Scheduled: that one was live in
	the plan, so it is imported Scheduled and the piece keeps its stage (``gate.live_dated_post``). None: unknown."""
	status = {"planned": "Draft", "posted": "Published", "skipped": "Cancelled"}.get(old)
	if status == "Draft" and posting_mode != "By hand" and piece_stage == "Scheduled":
		return "Scheduled"
	return status


def channel_fields(channel: str) -> dict:
	pt, trial, feed, ig, tt, grad = CHANNELS[channel]
	d = {
		"post_type": pt,
		"trial_reel": trial,
		"share_to_feed": feed,
		"post_to_instagram": ig,
		"post_to_tiktok": tt,
		"post_to_facebook": 0,
	}
	if grad:
		d["graduation_flag"] = grad
	return d


def ledger_entries(src: Export) -> dict[str, tuple[str, dict]]:
	"""``{post id: (ledger file, entry)}``; the later file wins when an id is in two."""
	out = {}
	for fname, data in src.ledgers().items():
		for pid, e in data.items():
			if isinstance(e, dict):
				out[pid] = (fname, e)
	return out


def build_posts(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	from jarz_social.migrate.transform import versions as tv

	P = Problems()
	ledger = ledger_entries(src)
	moment_ids = {m["id"] for m in src.rows("st_moment")}
	docs = []
	for pid, r in ctx.post_rows.items():
		piece_id = r.get("piece_id")
		piece = ctx.piece_rows.get(piece_id)
		if piece_id and piece is None:
			P.add("st_post", pid, "post_piece_missing", f"piece {piece_id} does not exist; link left empty")
			piece_id = None
		channel = text(r.get("channel"))
		if channel not in CHANNELS:
			P.add("st_post", pid, "post_channel_unknown", f"channel {channel!r}; post skipped")
			continue
		st = slot(r.get("date"), r.get("time"))
		if st is None:
			P.add("st_post", pid, "post_no_date", "post has no date; skipped")
			continue
		old = text(r.get("status"))
		led = ledger.get(pid)
		assignee, team, problem = owner_split(r.get("owner"), r.get("team"), ctx.people)
		if problem:
			P.add("st_post", pid, "owner_unknown", problem)
		by_hand = channel in BY_HAND_CHANNELS and team != "claude"
		status = legacy_status(old, text(piece.get("stage")) if piece else None, "By hand" if by_hand else "By system")
		if status is None:
			P.add("st_post", pid, "post_status_unknown", f"status {old!r}; imported as Draft")
			status = "Draft"
		moment = text(r.get("moment_id"))
		if moment and moment not in moment_ids:
			P.add("st_post", pid, "moment_missing", f"moment {moment} does not exist; link left empty")
			moment = ""
		d = {
			"doctype": "Social Post",
			"legacy_id": pid,
			"title": text(r.get("title")) or (text(piece.get("title")) if piece else "") or pid,
			"slot_time": st,
			"caption": nn(text(r.get("caption"))),
			"studio_piece": ref("Studio Piece", piece_id),
			"studio_channel": channel,
			"posting_mode": "By hand" if by_hand else "By system",
			"post_how": nn(text(r.get("post_how"))),
			"assignee": assignee,
			"assignee_team": team,
			"moment": ref("Studio Moment", moment),
			"moment_offset_days": None if (not moment or r.get("offset_days") is None) else cint(r.get("offset_days")),
			"studio_note": nn(text(r.get("note"))),
			"persona": nn(text(piece.get("persona"))) if piece else None,
			"situation": nn(text(piece.get("situation"))) if piece else None,
			"status": status,
			"workflow_state": status,
		}
		d.update(channel_fields(channel))
		if piece_id:
			cur = tv.current_version(ctx, piece_id)
			if cur:
				d["studio_version"] = Ref("Studio Version", cur)
		if status == "Published":
			at = cairo_dt(r.get("posted_at"))
			if not at and led:
				at = cairo_dt(led[1].get("posted_at"))
			if not at:
				P.add("st_post", pid, "post_posted_no_time", "posted with no posted_at; published_at left empty")
			d["published_at"] = at
			d["posted_by"] = nn(text(r.get("posted_by")))
			d["posted_how"] = posted_how(r.get("posted_by"))
		elif status == "Cancelled":
			d["skip_reason"] = text(r.get("note")) or "Skipped in the old Studio (no reason recorded)"
			if blank(r.get("note")):
				P.add("st_post", pid, "post_skipped_no_reason", "skipped with no note; a placeholder reason is stored")
		if led:
			fname, e = led
			if old != "posted":
				P.add("st_post", pid, "ledger_post_not_posted", f"{fname} lists this post but the table says {old}")
			if fname == "tt_posted.json":
				d["tiktok_publish_id"] = nn(text(e.get("share_id") or e.get("media_id")))
			else:
				d["ig_media_id"] = nn(text(e.get("media_id")))
				d["ig_permalink"] = nn(text(e.get("permalink")))
			if not d.get("published_at"):
				d["published_at"] = cairo_dt(e.get("posted_at"))
		d.update(stamps(r))
		docs.append(d)
	return docs, P.items


def build_results(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs, seen = [], set()
	for r in src.rows("st_read"):
		rid = text(r.get("id"))
		if r.get("win") != "72h" or not r.get("post_id"):
			P.add("st_read", rid, "read_not_a_post_72h", f"window {r.get('win')!r} / ad read; not carried (ad numbers come from Social Ad Daily)")
			continue
		if r["post_id"] not in ctx.post_rows:
			P.add("st_read", rid, "read_post_missing", f"post {r['post_id']} is not imported; read skipped")
			continue
		if r["post_id"] in seen:
			P.add("st_read", rid, "read_duplicate", "a 72h read of this post exists already; skipped")
			continue
		seen.add(r["post_id"])
		watch = num(r.get("watch"))
		d = {
			"doctype": "Post Results",
			"legacy_id": rid,
			"social_post": Ref("Social Post", r["post_id"]),
			"age_bucket": "72h",
			"hold3_pct": num(r.get("hold3")),
			"avg_watch_time_ms": None if watch is None else int(round(watch * 1000)),
			"sends": None if r.get("sends") is None else cint(r.get("sends")),
			"reach": None if r.get("reach") is None else cint(r.get("reach")),
			"views": None if r.get("views") is None else cint(r.get("views")),
			"reel_len_s": num(r.get("len")),
			"entered_by": nn(text(r.get("by"))),
			"pulled_at": cairo_dt(r.get("at")),
			"source": "legacy",
		}
		if d["hold3_pct"] is None:
			P.add("st_read", rid, "read_no_hold3", "72h read with no 3-second hold")
		docs.append(d)
	return docs, P.items


def build_publish_log(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs = []
	for fname, data in src.ledgers().items():
		for pid, e in data.items():
			if pid not in ctx.post_rows:
				P.add(fname, pid, "ledger_post_missing", "ledger entry for a post that is not imported; skipped")
				continue
			tiktok = fname == "tt_posted.json"
			d = {
				"doctype": "Publish Log",
				"legacy_id": f"{fname}:{pid}",
				"social_post": Ref("Social Post", pid),
				"channel": "TikTok" if tiktok else "Instagram",
				"step": "legacy_posted",
				"ok": 1,
				"ext_id": nn(text(e.get("share_id") or e.get("media_id"))) if tiktok else nn(text(e.get("media_id"))),
				"permalink": nn(text(e.get("permalink"))),
				"response": jdump(e),
			}
			docs.append(d)
	return docs, P.items


def build_actuals(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs, seen = [], set()
	for r in src.rows("st_actual"):
		aid = text(r.get("id"))
		plat, kind = text(r.get("platform")), text(r.get("kind"))
		if plat == "meta_ads" or kind == "ad":
			continue  # unplanned ads are derived from Social Ad (14)
		ext = text(r.get("ext_id"))
		if plat not in ("instagram", "facebook", "tiktok") or kind not in ("feed", "reel", "carousel", "story") or not ext:
			P.add("st_actual", aid, "actual_bad_row", f"platform {plat!r} kind {kind!r} ext_id {ext!r}; skipped")
			continue
		if (plat, ext) in seen:
			P.add("st_actual", aid, "actual_duplicate", "same platform and id already imported; skipped")
			continue
		seen.add((plat, ext))
		match, post = text(r.get("match")), text(r.get("post_id"))
		if post and post not in ctx.live_post_ids:
			P.add("st_actual", aid, "actual_post_missing", f"post {post} is not imported (archived or missing); link and match cleared")
			post, match = "", ""
		if match in ("auto", "hand") and not post:
			P.add("st_actual", aid, "actual_match_no_post", "matched with no post; imported unmatched")
			match = ""
		if match == "ignored":
			post = ""
		d = {
			"doctype": "Studio Actual",
			"legacy_id": f"{plat}:{ext}",
			"platform": plat,
			"kind": kind,
			"ext_id": ext,
			"permalink": nn(text(r.get("permalink"))),
			"posted_at": cairo_dt(r.get("posted_at")),
			"caption": nn(text(r.get("caption"))),
			"thumb_url": nn(text(r.get("thumb_url"))),
			"post": Ref("Social Post", post) if post else None,
			"match": match or None,
			"score": num(r.get("score")),
			"synced_at": cairo_dt(r.get("at")),
		}
		docs.append(d)
	return docs, P.items
