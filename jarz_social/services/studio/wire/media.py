"""Media (API_CONTRACT 2.2): the one object every file in a response uses."""

from __future__ import annotations

from jarz_social.services.studio.wire._fmt import text_or_none


def actual_media(row) -> dict | None:
	"""A ``Media`` for the picture a platform gave a Studio Actual (its stored ``thumb_url``), or None without one.
	The platform's own link serves as thumb and original; there is no rendition of ours."""
	url = text_or_none(row.get("thumb_url"))
	if not url:
		return None
	return {
		"id": row.get("name"),
		"kind": "image",
		"thumb_url": url,
		"poster_url": None,
		"feed_url": None,
		"url": url,
		"width": None,
		"height": None,
		"duration_s": None,
	}


def media(row) -> dict:
	"""From a Studio Media row. ``url`` is the CDN original; the renditions stay null until made."""
	width, height = row.get("width"), row.get("height")
	duration = row.get("duration_s")
	video = row.get("kind") == "video"
	return {
		"id": row.get("name"),
		"kind": row.get("kind"),
		"thumb_url": text_or_none(row.get("thumb_url")),
		"poster_url": text_or_none(row.get("poster_url")) if video else None,
		"feed_url": text_or_none(row.get("feed_url")),
		"url": row.get("cdn_url") or "",
		"width": int(width) if width else None,
		"height": int(height) if height else None,
		"duration_s": float(duration) if duration and video else None,
	}
