"""Story frames written by ``studio-bot`` (API_CONTRACT 3.18): ``story_frame_overlay_set`` and ``story_frame_bake_set``.

A story frame may carry a typed line (``overlay_text``, an optional ``overlay_small`` under it). The Instagram API cannot
type on a story, so the ``story-bake`` job renders the frame into a clip with the line burned in (a photo becomes a 5 s
still) and files it here with the key it was made under. See ``publish/story_bake.py``.

* ``story_frame_overlay_set``: set or clear the two lines of one frame of a story post. A clip made under other lines is
  cleared at once (it can never be posted).
* ``story_frame_bake_set``: file the rendered clip (a Studio Media video) on the Post Asset of that frame. The key must be
  the one the server computes now for that frame; anything else is STALE and the renderer starts again.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import post_rules
from jarz_social.services.studio.calendar_api import post_get
from jarz_social.services.studio.errors import StudioAlreadyDoneError, StudioNotFoundError, StudioStaleError, StudioValidationError
from jarz_social.services.studio.publish import story_bake

POST = "Social Post"
FRAME = "Studio Version Frame"


def _story_post(post_id) -> dict:
	row = (
		frappe.db.get_value(POST, post_id, ["name", "studio_channel", "studio_version", "status"], as_dict=True) if post_id else None
	)
	if not row or row.get("studio_channel") != "Story":
		raise StudioNotFoundError("There is no story post with that id.")
	if not row.get("studio_version"):
		raise StudioValidationError("This story has no frames yet.", field="post_id")
	if row.get("status") in ("Published", "Cancelled"):
		raise StudioAlreadyDoneError(current=post_get(post_id), message="This story is already closed.")
	return row


def _position(frames, position) -> dict:
	try:
		pos = int(position)
	except (TypeError, ValueError):
		raise StudioValidationError("position must be a number.", field="position") from None
	if not 1 <= pos <= len(frames):
		raise StudioValidationError(f"This story has {len(frames)} frames: pick 1 to {len(frames)}.", field="position")
	return frames[pos - 1]


def _line(value, field):
	if value is not None and not isinstance(value, str):
		raise StudioValidationError(f"{field} must be text.", field=field)
	text = story_bake.clean_line(value)
	if value and len(" ".join(str(value).split())) > story_bake.MAX_LINE:
		raise StudioValidationError(f"{field} is at most {story_bake.MAX_LINE} characters.", field=field)
	return text


def overlay_set(post_id, position, overlay_text, overlay_small) -> dict:
	row = _story_post(post_id)
	frames = story_bake.version_frames(row["studio_version"])
	frame = _position(frames, position)
	text, small = _line(overlay_text, "overlay_text"), _line(overlay_small, "overlay_small")
	if small and not text:
		raise StudioValidationError("A smaller line needs a main line.", field="overlay_text")
	if frame["overlay_text"] == text and frame["overlay_small"] == small:
		raise StudioAlreadyDoneError(current=post_get(post_id))
	old_digest = story_bake.lines_digest(row["studio_version"])
	frappe.db.set_value(FRAME, frame["name"], {"overlay_text": text or None, "overlay_small": small or None}, update_modified=False)
	story_bake.clear_stale(row["studio_version"])
	story_bake.sync_posts(row["studio_version"], old_digest)  # a line edited after approval needs approval again
	return post_get(post_id)


def _probe_clip(media: dict) -> dict:
	"""Fill missing dimensions/duration on a newly uploaded story clip by probing its URL once."""
	if media.get("width") and media.get("height") and media.get("duration_s"):
		return media
	url = media.get("feed_url") or media.get("cdn_url")
	if not url:
		return media
	try:
		from jarz_social.services import media_probe

		info = media_probe.probe_video(url)
	except Exception:
		return media
	if not info.get("ok"):
		return media
	updates = {k: info[k] for k in ("width", "height", "duration_s") if not media.get(k) and info.get(k)}
	if updates:
		frappe.db.set_value("Studio Media", media["name"], updates, update_modified=False)
		return {**media, **updates}
	return media


def bake_set(post_id, position, media_id, bake_key) -> dict:
	row = _story_post(post_id)
	frames = story_bake.version_frames(row["studio_version"])
	frame = _position(frames, position)
	spec = next((s for s in story_bake.frame_specs(post_id, frames=frames) if s["position"] == frame["position"]), None)
	if spec is None:
		raise StudioValidationError("This frame has no file on the post yet.", field="position")
	if not spec["key"]:
		raise StudioValidationError("This frame is posted as it is; it needs no rendered clip.", field="position")
	key = str(bake_key or "").strip()
	if key != spec["key"]:
		raise StudioStaleError(post_get(post_id), message="The frame changed while the clip was made. Render it again.")
	media = frappe.db.get_value(
		"Studio Media",
		str(media_id or "").strip(),
		["name", "kind", "width", "height", "duration_s", "feed_url", "cdn_url"],
		as_dict=True,
	)
	if not media:
		raise StudioValidationError("That clip is not uploaded.", field="media_id")
	if media.get("kind") != "video":
		raise StudioValidationError("A rendered story clip is a video.", field="media_id")
	if spec["row"].get("baked_media") == media["name"] and spec["row"].get("bake_key") == key:
		raise StudioAlreadyDoneError(current=post_get(post_id))
	media = _probe_clip(media)
	problems = post_rules.story_auto_problems(
		[{"media_type": "VIDEO", "width": media.get("width"), "height": media.get("height"), "duration_s": media.get("duration_s")}]
	)
	if problems:
		raise StudioValidationError("The clip is not a postable story: " + problems[0], field="media_id")
	frappe.db.set_value(
		"Post Asset", spec["row"]["name"], {"baked_media": media["name"], "bake_key": key}, update_modified=False
	)
	return post_get(post_id)
