"""The ``story_overlay_from_notes`` data job: copy each upcoming story's typed lines out of its note into its frames
(Abdelrahman, 12 Dec 2026).

The note of a story post tells the team what to type on each frame; the system now types it itself (it renders the line
into the clip, ``publish/story_bake.py``), so the line has to live on the frame. ``story_note.parse`` reads the note; this
job writes ``overlay_text`` / ``overlay_small`` on the Studio Version Frame at that position. A frame that already has a
line is left as it is unless ``overwrite`` is true. A sticker named in the note (poll, question, quiz, link, slider) cannot
be added through the Instagram API: it is dropped and its text is kept in the item (``sticker``) so the run log records it.
The one exception is the order link (``link: ...``, e.g. اطلب على واتساب): it is baked as a typed line (founder, 12 Dec
2026): the small line under a main line, or the main line of a frame that has none (a screenshot as it is). A frame whose
note already gives both lines has no third line to put it in (a frame holds a main and a small line only), so the link is
dropped and listed (``link_dropped``).

Params: ``days`` (look-ahead, default 30), ``overwrite`` (default false), ``post_ids`` (optional list, to narrow it).
Items are frames: ``id`` = ``<post>#<position>``, ``changes`` = was and now of each line.
"""

from __future__ import annotations

import frappe
from frappe.utils import add_days, now_datetime

from jarz_social.services.studio import story_note
from jarz_social.services.studio.publish import story_bake

POST = "Social Post"
FRAME = "Studio Version Frame"
OPEN = ("Draft", "Checked", "Scheduled", "Failed")


def _plan(posts, overwrite) -> tuple[list[dict], dict]:
	"""``(items, counts)``: ``posts`` are dicts with ``name``, ``title``, ``studio_version``, ``studio_note`` and ``frames``
	(``story_bake.version_frames`` output). Pure given its input."""
	items = []
	counts = {"posts": 0, "frames": 0, "kept": 0, "unchanged": 0, "stickers_dropped": 0, "links_baked": 0, "links_dropped": 0, "lines_without_frame": 0}
	for p in posts:
		lines = story_note.parse(p.get("studio_note"))
		if not lines:
			continue
		counts["posts"] += 1
		frames = p["frames"]
		for ln in lines:
			if not 1 <= ln["position"] <= len(frames):
				counts["lines_without_frame"] += 1
				continue
			if ln["sticker"]:
				counts["stickers_dropped"] += 1
			fr = frames[ln["position"] - 1]
			text, small, link, link_state = ln["overlay_text"], ln["overlay_small"], ln.get("link") or "", None
			if link:
				if text and small:
					counts["links_dropped"] += 1
					link_state = "dropped"
				elif text:
					small, link_state = link, "small"
				else:
					text, link_state = link, "main"
			if not text and not small:
				continue  # a screenshot as it is: no line
			have = (fr.get("overlay_text") or "", fr.get("overlay_small") or "")
			want = (text, small)
			if have == want:
				counts["unchanged"] += 1
				continue
			if any(have) and not overwrite:
				counts["kept"] += 1
				continue
			items.append(
				{
					"id": f"{p['name']}#{ln['position']}", "kind": "story_frame", "post_id": p["name"], "position": ln["position"],
					"title": p.get("title"), "thumb": None, "frame": fr["name"], "version": p["studio_version"], "media": fr.get("media"),
					"sticker": ln["sticker"] or None, "link": link or None, "link_line": link_state,
					"changes": [
						{"field": "overlay_text", "label": "Typed line", "was": have[0] or None, "now": want[0] or None},
						{"field": "overlay_small", "label": "Smaller line", "was": have[1] or None, "now": want[1] or None},
					],
				}
			)  # fmt: skip
			counts["frames"] += 1
			if link_state in ("small", "main"):
				counts["links_baked"] += 1
	return items, counts


def run(dry_run: bool, days=30, overwrite=False, post_ids=None, **_params) -> dict:
	days = max(1, min(int(days or 30), 90))
	now = now_datetime()
	filters = {
		"studio_channel": "Story", "status": ["in", list(OPEN)], "studio_version": ["is", "set"],
		"slot_time": ["between", [add_days(now, -1), add_days(now, days)]],
	}  # fmt: skip
	if post_ids:
		filters = {"name": ["in", [str(x) for x in post_ids]], "studio_channel": "Story", "studio_version": ["is", "set"]}
	rows = frappe.get_all(
		POST, filters=filters, fields=["name", "title", "studio_version", "studio_note", "slot_time"], order_by="slot_time asc", limit_page_length=0
	)
	posts = [{**dict(r), "frames": story_bake.version_frames(r["studio_version"])} for r in rows]
	items, counts = _plan(posts, bool(overwrite))
	counts["checked_posts"] = len(posts)
	thumbs = {}
	media = [i["media"] for i in items if i.get("media")]
	if media:
		thumbs = {
			m["name"]: m.get("thumb_url") or m.get("poster_url") or m.get("cdn_url")
			for m in frappe.get_all("Studio Media", filters={"name": ["in", media]}, fields=["name", "thumb_url", "poster_url", "cdn_url"], limit_page_length=0)
		}
	for it in items:
		it["thumb"] = thumbs.get(it.pop("media", None))
	if not dry_run:
		versions = {}
		for it in items:
			versions.setdefault(it["version"], story_bake.lines_digest(it["version"]))
		for it in items:
			frappe.db.set_value(
				FRAME, it["frame"],
				{"overlay_text": it["changes"][0]["now"], "overlay_small": it["changes"][1]["now"]},
				update_modified=False,
			)  # fmt: skip
		for v, old_digest in versions.items():
			story_bake.clear_stale(v)
			# the lines are copied from the note the post was approved with: a first fill keeps an approved post approved
			story_bake.sync_posts(v, old_digest, first_fill=True)
	for it in items:
		it.pop("frame", None)
		it.pop("version", None)
	return {"counts": counts, "items": items}
