"""Posted history: what the old system already put out must survive the import (DATA_MODEL 13, item ``used`` dropped).

The old API ``st/posted-pieces`` answers "which library files went out, where and when" (its code:
``scripts/team-review/server/app/studio.py::posted_pieces``). It is built from two sources, and so is this module:

* every posted ``st_post`` that has a piece: one entry per version of the piece (``where`` = feed / trial / tiktok by channel);
* every done story task: one entry per frame that was not skipped (``where`` = story).

Each entry becomes a fact in the new model:

* a version entry whose post is imported: that Social Post is the fact (Published, with ``published_at`` and permalink);
  when the post went out with another version than this one, a historic Published Social Post is added for this version;
* a version entry with no imported post: a historic Published Social Post for the version (channel from ``where`` and the
  piece's format, time and link from the entry);
* an entry for a library file (a story frame or any item that is not a piece version): the Asset's ``status`` is Used and
  ``used_count`` counts its postings.

The item field ``used`` (``where`` / ``links`` / ``at``) carries more than that list: files used for a feed or trial post
with no calendar post (``kit-*``, ``sty-*``), Facebook links and paid use. Those are carried the same way (``used`` extras)
and paid use is checked against the Studio Ads.

A historic post is never due and never notified: it is Published, hand-posted, ``posted_by = legacy``, with a Publish Log row
(step ``legacy_posted``, the remote id when the link has one) so the exactly-once check knows it. The report is on
``Built.history``: one row per entry with how it was carried, or why it was not.
"""

from __future__ import annotations

import re

from jarz_social.migrate.common import Problems, Ref, cairo_dt, cint, jdump, jload, nn, slot, text
from jarz_social.migrate.transform.posts import BY_HAND_CHANNELS, channel_fields

FAMILY = {"Feed reel": "feed", "Feed static": "feed", "Feed carousel": "feed", "Trial reel": "trial", "Trial reel → feed": "trial", "TikTok": "tiktok"}
FEED_CHANNEL_OF = {"reel": "Feed reel", "trial": "Feed reel", "static": "Feed static", "carousel": "Feed carousel"}
TRIAL_CHANNEL = "Trial reel"
NOTE = "Imported history: posted in the old Studio. Not a planned post; nothing is sent or scheduled for it."
_IG_CODE = re.compile(r"instagram\.com/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)")


def _when(at: str, fallback: str = "") -> str | None:
	"""A naive Cairo ``YYYY-MM-DD HH:MM:SS`` from an entry's ``at`` (a timestamp or a bare date; a bare date is 12:00)."""
	s = text(at) or text(fallback)
	if len(s) == 10:
		return slot(s, "")
	return cairo_dt(s) or slot(s[:10], "")


def _code(link: str) -> str | None:
	m = _IG_CODE.search(link or "")
	return m.group(1) if m else None


def entries(src, ctx) -> list[dict]:
	"""The old ``posted_pieces`` list, rebuilt from the export: ``{media_id, where, at, link, source, piece_id, post_id, task_id}``."""
	actual_link: dict[str, str] = {}
	for a in sorted(src.rows("st_actual"), key=lambda r: text(r.get("posted_at"))):
		pid, link = text(a.get("post_id")), text(a.get("permalink"))
		if pid and link and pid not in actual_link:
			actual_link[pid] = link
	out = []
	for pid, p in ctx.post_rows.items():
		if text(p.get("status")) != "posted" or not p.get("piece_id") or p["piece_id"] not in ctx.piece_rows:
			continue
		where = FAMILY.get(text(p.get("channel")), "feed")
		for _no, lid, _c in ctx.piece_versions(p["piece_id"]):
			out.append({
				"media_id": ctx.versions[lid]["item"], "where": where, "at": text(p.get("posted_at")) or text(p.get("date")),
				"link": actual_link.get(pid, ""), "source": "post", "piece_id": p["piece_id"], "post_id": pid, "version": lid,
			})  # fmt: skip
	for tid, t in ctx.story_tasks.items():
		if not cint(t.get("done")):
			continue
		for m in src.rows("st_task_media"):
			if m.get("task_id") == tid and text(m.get("status")) != "skipped":
				out.append({
					"media_id": text(m.get("media_id")), "where": "story", "at": text(t.get("done_at")) or text(t.get("due")),
					"link": "", "source": "story", "piece_id": f"task:{tid}", "post_id": f"task:{tid}", "version": None,
				})  # fmt: skip
	return out


def _historic_post(legacy_id, title, piece, version, channel, when, link, persona=None, situation=None, assignee_team=None) -> dict:
	d = {
		"doctype": "Social Post",
		"legacy_id": legacy_id,
		"title": (title or legacy_id)[:140],
		"slot_time": when,
		"studio_piece": Ref("Studio Piece", piece),
		"studio_version": Ref("Studio Version", version),
		"studio_channel": channel,
		"posting_mode": "By hand",
		"studio_note": NOTE,
		"persona": persona,
		"situation": situation,
		"status": "Published",
		"workflow_state": "Published",
		"published_at": when,
		"posted_by": "legacy",
		"posted_how": "hand",
		"ig_permalink": nn(link) if "instagram.com" in (link or "") else None,
	}
	d.update(channel_fields(channel))
	if "facebook.com" in (link or ""):
		d["fb_permalink"] = link
	return d


def _log(post_legacy_id: str, channel: str, link: str, via: str) -> dict:
	return {
		"doctype": "Publish Log",
		"legacy_id": f"hist:{post_legacy_id}",
		"social_post": Ref("Social Post", post_legacy_id),
		"channel": "TikTok" if channel == "TikTok" else "Instagram",
		"step": "legacy_posted",
		"ok": 1,
		"ext_id": _code(link),
		"permalink": nn(link),
		"response": jdump({"source": via}),
	}


def apply(src, ctx, by_group: dict) -> tuple[list[dict], list[dict]]:
	"""Add the historic posts and publish logs to ``by_group``, set the assets' used fields, return ``(report rows, problems)``."""
	P = Problems()
	posts = by_group.setdefault("posts", [])
	logs = by_group.setdefault("publish_log", [])
	post_by_id = {d["legacy_id"]: d for d in posts}
	piece_by_id = {d["legacy_id"]: d for d in by_group.get("pieces", [])}
	asset_docs: dict[str, list[dict]] = {}
	for a in by_group.get("assets", []):
		asset_docs.setdefault(str(a["legacy_id"]).split("#")[0], []).append(a)
	ad_versions = {d["version"].key for d in by_group.get("ads", []) if isinstance(d.get("version"), Ref)}
	report: list[dict] = []
	made: set[tuple[str, str]] = set()  # (version legacy id, family) that now has a Published post
	for d in posts:
		if d.get("status") == "Published" and isinstance(d.get("studio_version"), Ref):
			made.add((d["studio_version"].key, FAMILY.get(d.get("studio_channel"), "story" if d.get("studio_channel") == "Story" else "feed")))
	used: dict[str, int] = {}

	def row(e, how, reason=None, ref=None):
		report.append({"media_id": e["media_id"], "where": e["where"], "at": e["at"], "how": how, "reason": reason, "ref": ref})

	def mark_asset(e) -> bool:
		tgt = ctx.item_target(e["media_id"])
		docs = asset_docs.get(tgt[1].key if tgt and tgt[0] == "asset" else "")
		if not docs:
			row(e, "not carried", f"{e['media_id']} is not an imported asset")
			return False
		used[tgt[1].key] = used.get(tgt[1].key, 0) + 1
		row(e, "asset used", ref=tgt[1].key)
		return True

	for e in entries(src, ctx):
		tgt = ctx.item_target(e["media_id"])
		if tgt is None:
			row(e, "not carried", f"item {e['media_id']} does not exist in the export")
			P.add("posted_pieces", e["media_id"], "posted_item_missing", "posted in the old list but the item is not in the export; not carried")
			continue
		if e["source"] == "story" or tgt[0] == "asset":
			mark_asset(e)
			continue
		lid, pid = e["version"] or tgt[1].key, e["piece_id"]
		post = post_by_id.get(e["post_id"])
		if post is not None and isinstance(post.get("studio_version"), Ref) and post["studio_version"].key == lid and post.get("status") == "Published":
			if not post.get("published_at"):
				post["published_at"] = _when(e["at"])
			if e["link"] and not post.get("ig_permalink") and "instagram.com" in e["link"]:
				post["ig_permalink"] = e["link"]
			made.add((lid, e["where"]))
			row(e, "post", ref=post["legacy_id"])
			continue
		piece = piece_by_id.get(pid) or {}
		channel = (post or {}).get("studio_channel") or (TRIAL_CHANNEL if e["where"] == "trial" else FEED_CHANNEL_OF.get(text(piece.get("format")), "Feed reel"))
		when = _when(e["at"]) or (post or {}).get("slot_time")
		if not when or pid not in piece_by_id:
			row(e, "not carried", "the piece or the time is missing")
			P.add("posted_pieces", e["media_id"], "posted_no_time", "posted entry with no usable time or piece; not carried")
			continue
		hid = f"hist:{e['post_id']}:{lid}"
		hist = _historic_post(hid, piece.get("title"), pid, lid, channel, when, e["link"] or (post or {}).get("ig_permalink") or "",
		                      piece.get("persona"), piece.get("situation"))  # fmt: skip
		if post is not None and post.get("status") == "Published" and not hist.get("ig_permalink"):
			hist["ig_permalink"] = post.get("ig_permalink")
		posts.append(hist)
		post_by_id[hid] = hist
		logs.append(_log(hid, channel, hist.get("ig_permalink") or "", "st/posted-pieces"))
		made.add((lid, e["where"]))
		row(e, "historic post", ref=hid)

	# ``used`` on the item (DATA_MODEL 13 drops it): what it says beyond the list above is carried the same way.
	extras = 0
	for iid, body in ctx.item_body.items():
		u = body.get("used") if isinstance(body, dict) else None
		if not isinstance(u, dict):
			continue
		tgt = ctx.item_target(iid)
		wheres = [w for w in (u.get("where") or []) if isinstance(w, str)]
		links = [l for l in (u.get("links") or []) if isinstance(l, dict)]
		real = [w for w in wheres if w != "paid"]
		if tgt is None:
			continue
		if "paid" in wheres:
			ok = tgt[0] == "version" and tgt[1].key in ad_versions
			if not ok and tgt[0] == "asset" and asset_docs.get(tgt[1].key):
				# a library file that ran as a paid ad: no ad record is invented; the Asset is marked Used, the place
				# ("Paid", in legacy_where) and the date (status_at) are the old data's
				when = _when(next((l.get("at") for l in links if l.get("w") == "paid"), None) or u.get("at") or "")
				for a in asset_docs[tgt[1].key]:
					a["status"] = "Used"
					a["used_count"] = max(cint(a.get("used_count")), 1, used.get(tgt[1].key, 0))
					a["legacy_where"] = (text(a.get("legacy_where")) + chr(10) if a.get("legacy_where") else "") + f"Used in: Paid ({(when or '')[:10]})"
					if when and not a.get("status_at"):
						a["status_at"] = when
				used.setdefault(tgt[1].key, 0)
				extras += 1
				ok = True
			if not ok:
				P.add("items", iid, "used_paid_no_ad", "used for paid in the old system, but no Studio Ad of this file is imported; the paid use is not carried (info)")
		if not real:
			continue
		if tgt[0] == "asset":
			docs = asset_docs.get(tgt[1].key)
			if docs and used.get(tgt[1].key, 0) < len(real):
				used[tgt[1].key] = len(real)
				extras += 1
			continue
		lid = tgt[1].key
		piece_id = ctx.versions[lid]["piece"]
		piece = piece_by_id.get(piece_id) or {}
		for w in real:
			fam = "feed" if w == "facebook" else w
			link = next((l for l in links if l.get("w") == w and l.get("u")), None) or next((l for l in links if l.get("w") == w), {})
			if w == "facebook":
				feed = next((p for p in posts if p.get("studio_version") == Ref("Studio Version", lid) and p.get("status") == "Published"), None)
				if feed is not None and not feed.get("fb_permalink") and link.get("u"):
					feed["fb_permalink"] = link["u"]
					extras += 1
				continue
			if (lid, fam) in made or fam not in ("feed", "trial", "story"):
				continue
			if fam == "story":
				P.add("items", iid, "used_story_on_version", "a piece version used in a story; no story post is created (info)")
				continue
			when = _when(link.get("at") or u.get("at") or "")
			if not when or piece_id not in piece_by_id:
				P.add("items", iid, "used_no_time", f"used for {w} with no usable time; not carried")
				continue
			channel = TRIAL_CHANNEL if fam == "trial" else FEED_CHANNEL_OF.get(text(piece.get("format")), "Feed reel")
			hid = f"hist:used:{lid}:{fam}"
			hist = _historic_post(hid, piece.get("title"), piece_id, lid, channel, when, link.get("u") or "", piece.get("persona"), piece.get("situation"))
			posts.append(hist)
			logs.append(_log(hid, channel, link.get("u") or "", "item.used"))
			made.add((lid, fam))
			extras += 1
	for item, n in used.items():
		for a in asset_docs.get(item, []):
			a["status"] = "Used"
			a["used_count"] = max(cint(a.get("used_count")), n)
	P.add("posted_history", None, "used_extras_carried", f"{extras} uses that the item field `used` holds beyond the posted list were carried (info)")
	P.items.extend(carry_ids(src, ctx, by_group))
	return report, P.items


def _code_ids(src) -> dict[str, str]:
	"""``{instagram shortcode: media id}`` from the ledgers and the old actuals (both hold the Graph media id next to the link).
	A story link has no shortcode; a code that two different ids claim is dropped (never guess)."""
	found: dict[str, set[str]] = {}
	for name, data in src.ledgers().items():
		if name == "tt_posted.json":
			continue
		for e in data.values():
			code, mid = _code(text(e.get("permalink")) if isinstance(e, dict) else ""), text(e.get("media_id")) if isinstance(e, dict) else ""
			if code and mid:
				found.setdefault(code, set()).add(mid)
	for a in src.rows("st_actual"):
		code, mid = _code(text(a.get("permalink"))), text(a.get("ext_id"))
		if text(a.get("platform")) == "instagram" and code and mid:
			found.setdefault(code, set()).add(mid)
	return {c: next(iter(ids)) for c, ids in found.items() if len(ids) == 1}


def carry_ids(src, ctx, by_group: dict) -> list[dict]:
	"""Put the platform ids the old data holds on the imported Social Posts that are already Published, so the actuals job
	links the account's posts by id (``actuals_pull.match_actuals``) instead of leaving them for a person. Only an empty id
	is filled and only a Published post is touched (status, time and everything else stay); an id goes to one post only.
	Sources, in this order:

	* the ledgers: ``posted.json`` / ``feed_posted.json`` / ``story_posted.json`` ``media_id`` -> ``ig_media_id``,
	  ``tt_posted.json`` ``share_id`` (else ``media_id``) -> ``tiktok_publish_id``. The entry key is the old post id
	  (``ev-12``) or, for the story ledger, the story task id (post ``task:139``). ``posts.build_posts`` already does this
	  for a post that is in the table; this catches the story ledger and the historic posts built here;
	* a matched old actual (``st_actual.post_id``): Instagram ``ext_id`` -> ``ig_media_id``, Facebook -> ``fb_post_id``;
	* the Instagram shortcode in the post's link, looked up in the ledgers and actuals (this is how a historic post, which
	  has a link and no old post row, gets its id).
	"""
	P = Problems()
	posts = {d["legacy_id"]: d for docs in by_group.values() for d in docs if d.get("doctype") == "Social Post"}  # posts and story posts
	owner: dict[tuple[str, str], str] = {}  # (field, id) -> legacy id of the post that holds it
	for d in posts.values():
		for fld in ("ig_media_id", "fb_post_id", "tiktok_publish_id"):
			if d.get(fld):
				owner.setdefault((fld, str(d[fld])), d["legacy_id"])
	counts = {"ig_media_id": 0, "fb_post_id": 0, "tiktok_publish_id": 0}

	def put(post_id: str, fld: str, value: str, why: str) -> None:
		d = posts.get(post_id)
		value = text(value)
		if d is None or not value or d.get("status") != "Published" or d.get(fld):
			return
		if owner.setdefault((fld, value), post_id) != post_id:
			if why != "link":  # sibling versions share one link: expected, not worth a line
				P.add("posted_history", post_id, "post_id_taken", f"{fld} {value} ({why}) is already on {owner[(fld, value)]}; left empty (info)")
			return
		d[fld] = value
		counts[fld] += 1

	for name, data in src.ledgers().items():
		for key, e in data.items():
			if not isinstance(e, dict):
				continue
			post_id = key if key in posts else f"task:{key}"
			if name == "tt_posted.json":
				put(post_id, "tiktok_publish_id", e.get("share_id") or e.get("media_id"), name)
			else:
				put(post_id, "ig_media_id", e.get("media_id"), name)
	for a in sorted(src.rows("st_actual"), key=lambda r: (text(r.get("posted_at")), text(r.get("id")))):
		post_id, plat = text(a.get("post_id")), text(a.get("platform"))
		if post_id and plat == "instagram":
			put(post_id, "ig_media_id", a.get("ext_id"), "st_actual")
		elif post_id and plat == "facebook":
			put(post_id, "fb_post_id", a.get("ext_id"), "st_actual")
		elif post_id and plat == "tiktok":
			put(post_id, "tiktok_publish_id", a.get("ext_id"), "st_actual")
	by_code = _code_ids(src)
	for d in sorted(posts.values(), key=lambda d: d["legacy_id"]):
		code = _code(d.get("ig_permalink") or "")
		if code and code in by_code and d.get("studio_channel") != "TikTok":
			put(d["legacy_id"], "ig_media_id", by_code[code], "link")
	P.add("posted_history", None, "ids_carried", f"platform ids put on Published posts: {counts} (info)")
	return P.items
