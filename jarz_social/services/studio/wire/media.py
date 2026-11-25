"""Media (API_CONTRACT 2.2): the one object every file in a response uses."""

from __future__ import annotations

from jarz_social.services.studio.wire._fmt import text_or_none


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
