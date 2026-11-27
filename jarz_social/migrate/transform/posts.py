"""Social Post (5.1), Post Results (5.3), Publish Log (5.4) and Studio Actual (5.7).

A planned post is imported as ``Draft``, except one of a piece the old Studio had scheduled: that one is imported
``Scheduled``, the state ``scheduling.advance`` leaves a post in (``legacy_status``, and ``schedule_hand_posts`` for a post
that is posted by hand). Nothing here publishes anything: ``Social Account Settings.publishing_enabled`` stays 0 (section 0).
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
ALWAYS_BY_HAND = ("Feed static", "Feed carousel")  # the founder posts them in the app, whoever the plan names as owner
SYSTEM_CHANNELS = ("Feed reel", "Trial reel", "Trial reel → feed", "TikTok")  # publish.schedule.SYSTEM_CHANNELS; a story's
# first frame type is not in the export, so a system story is left Scheduled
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
	the plan, so it is imported Scheduled and the piece keeps its stage (``gate.live_dated_post``). A hand post of such
	a piece follows once its version's outcome is known (``schedule_hand_posts``). None: unknown."""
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


def export_now(src: Export) -> str | None:
	"""The moment of the export as naive Cairo time (the export stamps it in UTC): "now" for every rule that needs
	one, so a plan is the same on any day."""
	import json
	import os

	try:
		with open(os.path.join(src.dir, "_index.json"), encoding="utf-8") as fh:
			stamp = json.load(fh).get("exported")
	except (OSError, ValueError):
		return None
	stamp = text(stamp)
	if stamp and "+" not in stamp and not stamp.endswith("Z"):
		stamp += "+00:00"
	return cairo_dt(stamp)


def grace_hours(src: Export) -> float:
	"""``trial_grace_h`` as the old data holds it (newest live row), else the seed's default."""
	rows = [r for r in src.rows("rule") if text(r.get("key")) == "trial_grace_h" and not cint(r.get("archived"))]
	for r in sorted(rows, key=lambda r: text(r.get("valid_from")), reverse=True):
		try:
			return float(r.get("value"))
		except (TypeError, ValueError):
			continue
	import json
	import os

	seed = os.path.join(os.path.dirname(__file__), "..", "..", "jarz_studio", "seed", "rules.json")
	with open(seed, encoding="utf-8") as fh:
		return float(next(r["default_value"] for r in json.load(fh) if r["rule_key"] == "trial_grace_h"))


def _past_grace(slot_time: str | None, now: str | None, grace_h: float) -> bool:
	if not slot_time or not now:
		return False
	from datetime import datetime, timedelta

	fmt = "%Y-%m-%d %H:%M:%S"
	return datetime.strptime(now, fmt) > datetime.strptime(slot_time, fmt) + timedelta(hours=grace_h)


def demote_missed(by_group: dict) -> list[str]:
	"""A piece the old system had at Scheduled whose posts are now all Missed (Failed) or closed is Approved: the plan is
	not live until a person moves a slot (``gate.live_dated_post``). Returns the legacy ids of the pieces changed."""
	from jarz_social.services.studio import gate

	by_piece: dict[str, list[dict]] = {}
	for p in by_group.get("posts", []):
		if isinstance(p.get("studio_piece"), Ref):
			by_piece.setdefault(p["studio_piece"].key, []).append(p)
	changed = []
	for pc in by_group.get("pieces", []):
		posts = by_piece.get(pc["legacy_id"], [])
		if pc.get("stage") == "Scheduled" and any(p.get("studio_fail_kind") == "Missed" for p in posts) and not gate.live_dated_post(posts):
			pc["stage"] = "Approved"
			changed.append(pc["legacy_id"])
	return changed


def schedule_hand_posts(by_group: dict) -> list[str]:
	"""A planned hand post (static, carousel, story) of a piece the old Studio had scheduled is imported ``Scheduled``,
	the state ``scheduling.advance`` leaves a hand post in, when ``post_rules.imported_hand_ready_wanted`` says so: its
	version is the piece's current one and Approved (a story needs no review outcome). No network pre-flight is faked,
	the same as for a system post of a scheduled piece (``legacy_status``): the pre-flight probes the media for Meta and
	the hand poster downloads the files in the app. Any other planned hand post stays a Draft and becomes ready through
	the normal approve path. Returns the legacy ids changed."""
	from jarz_social.services.studio import post_rules

	docs = [d for group in by_group.values() for d in group]  # a story task's piece, version and post are built in "stories"
	versions = {d["legacy_id"]: d for d in docs if d.get("doctype") == "Studio Version"}
	pieces = {d["legacy_id"]: d for d in docs if d.get("doctype") == "Studio Piece"}
	changed = []
	for p in docs:
		if p.get("doctype") != "Social Post" or p.get("status") != "Draft" or p.get("posting_mode") != "By hand":
			continue
		ver, pc = p.get("studio_version"), p.get("studio_piece")
		vkey, pkey = getattr(ver, "key", None), getattr(pc, "key", None)
		v, piece = versions.get(vkey) or {}, pieces.get(pkey) or {}
		if post_rules.imported_hand_ready_wanted(
			status="Scheduled", posting_mode=p.get("posting_mode"), studio_channel=p.get("studio_channel"),
			studio_version=vkey, version_name=v.get("legacy_id"), review_outcome=v.get("review_outcome"),
			is_current=True, piece_stage=piece.get("stage"), parked=piece.get("parked"), archived=piece.get("archived"),
		):  # fmt: skip
			p["status"] = p["workflow_state"] = "Scheduled"
			changed.append(p["legacy_id"])
	return changed


def build_posts(src: Export, ctx) -> tuple[list[dict], list[dict]]:
	from jarz_social.migrate.transform import versions as tv

	P = Problems()
	ledger = ledger_entries(src)
	moment_ids = {m["id"] for m in src.rows("st_moment")}
	now, grace_h = export_now(src), grace_hours(src)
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
		# A static or carousel is always posted by hand (publish.schedule.HAND_ONLY_CHANNELS), even when the old plan
		# names team claude as its owner. The controller rule "a hand post needs a poster, never Claude" would refuse
		# such a row, so the importer clears team claude on it (below) and the pre-flight proves no row is left in breach.
		by_hand = channel in ALWAYS_BY_HAND or (channel in BY_HAND_CHANNELS and team != "claude")
		if by_hand and team == "claude":
			# The old team on a post says who MADE the creative (Claude typesets statics), not who posts it; the old
			# "Ready to post" list ignored it and was the founder's. Claude cannot post by hand, so the poster is left
			# unassigned (the founder for a static or carousel, the story lead for a story: ``calendar_drift._is_mine``).
			P.add("st_post", pid, "post_hand_poster_cleared", "a hand-posted static or carousel named team claude (who made it); imported with no assigned poster")
			team = None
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
		if status == "Scheduled" and not by_hand and channel in SYSTEM_CHANNELS and _past_grace(st, now, grace_h):
			# The slot was already missed when the old data was exported: keep it as Failed / Missed (silently, the
			# import flag sends no notification) so the first tick after the switch is not a burst of alerts.
			status = d["status"] = d["workflow_state"] = "Failed"
			d["studio_fail_kind"] = "Missed"
			d["last_error"] = f"Missed: the slot was more than {grace_h:g} h before the old data was exported, so it was not posted. Move its slot to send it."
			P.add("st_post", pid, "post_missed_at_export", "system post whose slot was past the grace window at the export; imported as Failed (Missed)")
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
	fold_tiktok_twins(docs, P)
	backfill_tiktok_part(docs, now, P)
	return docs, P.items


def fold_tiktok_twins(docs: list[dict], P) -> int:
	"""One post, two platforms: a separate TikTok post (the old "twin", typically the Instagram slot plus an hour) that has
	not gone out is folded into the not-yet-posted Instagram post of the same piece, as ``publish`` of the live site does
	(patch ``fold_tiktok_twins``): the Instagram post gets the TikTok part and the twin is imported Cancelled, "merged into
	<old id>". A twin with no such Instagram post is imported as it is. Returns how many were folded."""
	from jarz_social.services.studio import post_rules

	rows = [
		{
			"name": d["legacy_id"],
			"studio_piece": getattr(d.get("studio_piece"), "key", None),
			"studio_channel": d.get("studio_channel"),
			"status": d.get("status"),
			"slot_time": d.get("slot_time"),
		}
		for d in docs
	]
	folds, _left = post_rules.plan_folds(rows)
	by_id = {d["legacy_id"]: d for d in docs}
	for twin, target in folds:
		t, g = by_id[twin], by_id[target]
		g["post_to_tiktok"] = 1
		g["tiktok_status"] = post_rules.tiktok_status_for(g.get("studio_channel"), 1, g.get("tiktok_status"))
		t["status"] = t["workflow_state"] = "Cancelled"
		t["skip_reason"] = f"merged into {target}"
		t.pop("studio_fail_kind", None)
		P.add("st_post", twin, "post_tiktok_twin_folded", f"TikTok twin folded into Instagram post {target}; imported Cancelled")
	return len(folds)


def backfill_tiktok_part(docs: list[dict], now: str | None, P) -> int:
	"""One post, two platforms for the imported plan: the first not-yet-posted, future Instagram post of each piece gets the
	TikTok part, by the one rule of the live site (``post_rules.plan_tiktok_backfill``; patch ``tiktok_backfill``). Runs after
	the fold, so a folded twin's target already has it. Needs the export moment; without it nothing is changed."""
	from jarz_social.services.studio import post_rules

	if not now:
		return 0
	rows = [
		{
			"name": d["legacy_id"],
			"studio_piece": getattr(d.get("studio_piece"), "key", None),
			"studio_channel": d.get("studio_channel"),
			"status": d.get("status"),
			"slot_time": d.get("slot_time"),
			"post_to_tiktok": d.get("post_to_tiktok"),
			"tiktok_status": d.get("tiktok_status"),
			"tiktok_publish_id": d.get("tiktok_publish_id"),
			"ig_media_id": d.get("ig_media_id"),
			"posted_how": d.get("posted_how"),
		}
		for d in docs
	]
	by_id = {d["legacy_id"]: d for d in docs}
	plan = post_rules.plan_tiktok_backfill(rows, now)
	for name, status in plan:
		g = by_id[name]
		g["post_to_tiktok"] = 1
		g["tiktok_status"] = status
		P.add("st_post", name, "post_tiktok_part_added", "Instagram post imported with the TikTok part (one post, two platforms)")
	return len(plan)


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
