"""Story frames rendered into clips before the system posts them (Abdelrahman, 12 Dec 2026).

The Instagram Graph API posts a story item as a bare file: it cannot add typed text or stickers, and a story of photos
and videos cannot be posted as a mix by the system. So a frame that is a photo, or a video that carries a typed line
(``overlay_text`` on the Studio Version Frame), is rendered by the ``story-bake`` job into its own 1080x1920 clip (a
photo becomes a 5 s still; the line is burned into the picture) and the clip is stored on the Post Asset row
(``baked_media`` + ``bake_key``). The publisher posts the clip instead of the source.

``bake_key`` = hash of the source media id, the two lines and the renderer version: a clip made from anything else is
stale and is never posted. Pure functions on top, database helpers below.
"""

from __future__ import annotations

import hashlib
import json

import frappe

from jarz_social.services.studio import post_rules

RENDERER_VERSION = "2"  # bump when the look of the typed line changes: every clip is re-rendered (2: highlight boxes)
PHOTO_SECONDS = 5
MAX_LINE = 300


def clean_line(value) -> str:
	"""One typed line: single-spaced, no line breaks, at most ``MAX_LINE`` characters. Blank = no line."""
	return " ".join(str(value or "").split())[:MAX_LINE]


def bake_key(media_id, overlay_text=None, overlay_small=None, renderer=RENDERER_VERSION) -> str:
	"""The key a clip is made under. Same source and same lines and same renderer = same key."""
	payload = json.dumps(
		[str(media_id or ""), clean_line(overlay_text), clean_line(overlay_small), str(renderer)],
		ensure_ascii=False,
		separators=(",", ":"),
	)
	return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def split_frames(frames) -> tuple[list, list[dict]]:
	"""The ``frames`` argument of a version add: each entry is an asset id, or an object ``{"asset", "overlay_text",
	"overlay_small"}``. Returns ``(asset ids, [{"overlay_text", "overlay_small"}])`` in the same order. A bad entry is
	returned as is in the id list, so the caller's own check refuses it."""
	ids, lines = [], []
	for f in frames or []:
		if isinstance(f, dict):
			ids.append(f.get("asset"))
			lines.append({"overlay_text": clean_line(f.get("overlay_text")), "overlay_small": clean_line(f.get("overlay_small"))})
		else:
			ids.append(f)
			lines.append({"overlay_text": "", "overlay_small": ""})
	return ids, lines


def pair(frames, rows) -> list[tuple]:
	"""``[(frame or None, row)]``: the Post Asset rows (in order) each matched to the version frame that carries the same
	media (first unused one). ``frames``: dicts with ``media``; ``rows``: dicts with ``studio_media``."""
	pool = list(frames or ())
	out = []
	for r in rows or ():
		match = None
		for k, f in enumerate(pool):
			if f.get("media") and f.get("media") == r.get("studio_media"):
				match = pool.pop(k)
				break
		out.append((match, r))
	return out


def is_current(row, key) -> bool:
	"""The clip on this Post Asset row was rendered under ``key``."""
	return bool(key and row.get("baked_media") and (row.get("bake_key") or "") == key)


def row_key(row, frame):
	"""The key this row's clip should carry now, or None when the frame is posted as it is."""
	text = (frame or {}).get("overlay_text")
	if not post_rules.frame_needs_bake(row.get("media_type"), text):
		return None
	return bake_key(row.get("studio_media") or row.get("url"), text, (frame or {}).get("overlay_small"))


# ------------------------------------------------------------------ database


def version_frames(version) -> list[dict]:
	"""The frames of a Studio Version in order: ``position`` (1-based among all frame rows, as the API shows it),
	``media`` (the asset's Studio Media), ``overlay_text``, ``overlay_small``."""
	if not version:
		return []
	rows = frappe.get_all(
		"Studio Version Frame",
		filters={"parent": version, "parenttype": "Studio Version"},
		fields=["name", "asset", "idx", "overlay_text", "overlay_small"],
		order_by="idx asc",
		limit_page_length=0,
	)
	assets = {
		a["name"]: a.get("media")
		for a in frappe.get_all(
			"Studio Asset",
			filters={"name": ["in", sorted({r["asset"] for r in rows if r.get("asset")})]} if rows else {"name": ""},
			fields=["name", "media"],
			limit_page_length=0,
		)
	}
	return [
		{
			"position": i,
			"name": r["name"],
			"media": assets.get(r.get("asset")),
			"overlay_text": clean_line(r.get("overlay_text")),
			"overlay_small": clean_line(r.get("overlay_small")),
		}
		for i, r in enumerate(rows, 1)
	]


ROW_FIELDS = [
	"name", "parent", "idx", "url", "media_type", "width", "height", "duration_s", "studio_media", "baked_media", "bake_key",
]  # fmt: skip


def post_rows(names) -> dict[str, list[dict]]:
	rows = frappe.get_all(
		"Post Asset",
		filters={"parent": ["in", list(names)], "parenttype": "Social Post"},
		fields=ROW_FIELDS,
		order_by="idx asc",
		limit_page_length=0,
	)
	out: dict = {}
	for r in rows or ():
		out.setdefault(r.get("parent"), []).append(dict(r))
	return out


def frame_specs(name, rows=None, frames=None) -> list[dict]:
	"""What the system needs to know of each Post Asset row of a story post: the row, the version frame it carries (lines),
	the key its clip should have (``key``, None = posted as it is) and whether the stored clip is current."""
	rows = rows if rows is not None else post_rows([name]).get(name, [])
	if frames is None:
		frames = version_frames(frappe.db.get_value("Social Post", name, "studio_version"))
	out = []
	for frame, row in pair(frames, rows):
		key = row_key(row, frame)
		out.append(
			{
				"row": row,
				"frame": frame,
				"position": (frame or {}).get("position"),
				"overlay_text": (frame or {}).get("overlay_text") or "",
				"overlay_small": (frame or {}).get("overlay_small") or "",
				"key": key,
				"current": is_current(row, key),
			}
		)
	return out


def baked_rows(specs) -> dict:
	"""``{media name: Studio Media row}`` of the current clips among ``specs``."""
	names = [s["row"]["baked_media"] for s in specs if s["current"]]
	if not names:
		return {}
	rows = frappe.get_all(
		"Studio Media",
		filters={"name": ["in", names]},
		fields=["name", "kind", "feed_url", "cdn_url", "width", "height", "duration_s"],
		limit_page_length=0,
	)
	return {r["name"]: r for r in rows}


def attach_baked(doc) -> None:
	"""Before posting: give each Post Asset of the story its current clip as ``baked_url`` (an attribute for this run only,
	never saved). The publisher posts ``baked_url`` when it is set. Rows with no current clip keep posting their file."""
	specs = frame_specs(doc.name)
	clips = baked_rows(specs)
	by_name = {s["row"]["name"]: s for s in specs}
	for asset in getattr(doc, "assets", None) or []:
		s = by_name.get(getattr(asset, "name", None))
		clip = clips.get(s["row"]["baked_media"]) if s and s["current"] else None
		url = ((clip or {}).get("feed_url") or (clip or {}).get("cdn_url") or "").strip()
		asset.baked_url = url or None


def lines_digest(version) -> str:
	"""A digest of the typed lines of a version's frames, in order; "" when no frame has a line (so a story with no lines
	hashes exactly as it did before lines existed). Part of a story post's content hash: a line edited after approval
	sends the post back for approval, the way a changed file does."""
	lines = [[f["overlay_text"], f["overlay_small"]] for f in version_frames(version)]
	if not any(t or s for t, s in lines):
		return ""
	return hashlib.sha256(json.dumps(lines, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()[:24]


def sync_posts(version, old_digest, first_fill=False) -> dict:
	"""After the lines of ``version`` changed from ``old_digest`` to what they are now: every Checked or Scheduled post that
	carries it. A FIRST FILL (``first_fill``: the frames had no line before; the job copies what the approved note already
	said) keeps an approved post approved: its stored hashes are re-stamped when they matched the hash without lines. Any
	other change is a changed post: it is saved, and the controller sends an approved or checked post back to Draft
	("Changed after approval"). Returns ``{"restamped": [...], "reverted": [...]}``."""
	from jarz_social.services.studio.publish import checks

	out = {"restamped": [], "reverted": []}
	new_digest = lines_digest(version)
	if new_digest == old_digest:
		return out
	posts = frappe.get_all(
		"Social Post", filters={"studio_version": version, "status": ["in", ["Checked", "Scheduled"]]}, pluck="name", limit_page_length=0
	)
	for name in posts:
		doc = frappe.get_doc("Social Post", name)
		if first_fill and not old_digest:
			if doc.get("approval_hash") and doc.get("approval_hash") == checks.recompute_hash(doc, story_lines=""):
				new_hash = checks.recompute_hash(doc)
				frappe.db.set_value("Social Post", name, {"approval_hash": new_hash, "content_hash": new_hash}, update_modified=False)
				out["restamped"].append(name)
			continue
		doc.save(ignore_permissions=True)  # validate sees the new hash and sends it back for approval
		out["reverted"].append(name)
	return out


def clear_stale(version) -> int:
	"""After a version's frame lines or media changed: clear the clip (and key) of every Post Asset, on every post that
	carries this version, whose key is no longer the current one. Returns the number of rows cleared."""
	frames = version_frames(version)
	cleared = 0
	for post in frappe.get_all("Social Post", filters={"studio_version": version}, pluck="name", limit_page_length=0):
		for s in frame_specs(post, frames=frames):
			r = s["row"]
			if r.get("baked_media") and not s["current"]:
				frappe.db.set_value("Post Asset", r["name"], {"baked_media": "", "bake_key": ""}, update_modified=False)
				cleared += 1
	return cleared


def decorate_frames(post_name, frames_wire, loader=None, rows=None) -> list[dict]:
	"""Add ``bake_key`` and ``baked`` (the current clip as a Media, else None) to the ``StoryFrame`` wire objects of a post.
	``bake_key`` is the key a clip must be stored under (None when the frame is posted as it is). A stale clip is not shown."""
	from jarz_social.services.studio.load import Loader

	rows = rows if rows is not None else post_rows([post_name]).get(post_name, [])
	frames = [
		{
			"media": ((f.get("asset") or {}).get("media") or {}).get("id"),
			"overlay_text": clean_line(f.get("overlay_text")),
			"overlay_small": clean_line(f.get("overlay_small")),
			"wire": f,
		}
		for f in frames_wire
	]
	matched = {id(f["wire"]): r for f, r in pair(frames, rows) if f}
	loader = loader or Loader()
	for f in frames:
		w, row = f["wire"], matched.get(id(f["wire"]))
		kind = (((w.get("asset") or {}).get("media") or {}).get("kind")) or ""
		media_type = "VIDEO" if kind == "video" else "IMAGE"
		key = None
		if post_rules.frame_needs_bake(media_type, f["overlay_text"]):
			key = bake_key(f["media"], f["overlay_text"], f["overlay_small"])
		w["bake_key"] = key
		baked = None
		if row and is_current(row, key):
			baked = loader.media([row["baked_media"]]).get(row["baked_media"])
		w["baked"] = baked
	return frames_wire
