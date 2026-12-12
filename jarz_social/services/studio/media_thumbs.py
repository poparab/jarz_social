"""Small renditions of Studio media (contract 1.19): which files lack a thumb or poster, and filing the ones the job made.

Why: the Studio web app shows a tile from ``thumb_url`` (a 480 px JPEG). A file with no real thumb makes the tile load the
full original, which is what pushes an iPhone out of memory. A "real" thumb is one that is set and is not the original
itself: some old rows were filled with the original's own link as their thumb (``thumb_url == cdn_url``), which is the same
as none.

* ``media.missing_thumbs`` (read, bot): pages of the files that still need a thumb (images, videos) or a poster (videos).
* ``service.media_thumb_set`` (write, bot): files a thumb and/or poster the ``media-thumbs`` job uploaded (purpose ``thumb``).
  The server never reads or resizes a file; it copies the CDN link of the uploaded image onto the original's row.
  It fills gaps only: a field that already has a real value is left alone.
"""

from __future__ import annotations

import re

import frappe

from jarz_social.services.studio import media_api, paging
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import StudioAlreadyDoneError, StudioNotFoundError, StudioValidationError
from jarz_social.services.studio.wire import media as media_wire

MEDIA = "Studio Media"
KINDS = ("image", "video")
_THUMB_KEY = re.compile(r"^review/\d{4}-\d{2}-\d{2}-thumb-[0-9a-f]+/")  # media_api.build_key("thumb", ...)
SCAN = 400  # rows read per query while looking for gaps


def real(value, original) -> bool:
	"""A thumb or poster link that is set and is not the original file's own link."""
	value = str(value or "").strip()
	return bool(value) and value != str(original or "").strip()


def needs(row) -> tuple[bool, bool]:
	"""``(needs_thumb, needs_poster)`` of a Studio Media row (a dict). Audio, rows without a file link and the thumb pictures themselves need nothing."""
	if row.get("kind") not in KINDS or blank(row.get("cdn_url")) or _THUMB_KEY.match(str(row.get("s3_key") or "")):
		return False, False  # a thumb itself (uploaded with purpose thumb) never needs a thumb
	url = row.get("cdn_url")
	return (not real(row.get("thumb_url"), url), row.get("kind") == "video" and not real(row.get("poster_url"), url))


def missing_thumbs(after=None, limit=None, kind=None) -> dict:
	"""``Page<MediaGap>`` in name order. ``after`` is the cursor of the last row seen; ``kind`` narrows to image or video."""
	n = paging.clamp_limit(limit, default=40)
	if kind not in (None, "") and kind not in KINDS:
		raise StudioValidationError("kind is image or video.", field="kind")
	last = paging.decode_cursor(after)[1] if after else ""
	items: list[dict] = []
	while True:
		kinds = [kind] if kind else list(KINDS)
		rows = frappe.get_all(
			MEDIA,
			filters={"kind": ["in", kinds], "name": [">", last]} if last else {"kind": ["in", kinds]},
			fields=[*media_api.MEDIA_FIELDS],
			order_by="name asc",
			limit_page_length=SCAN,
		)
		for r in rows:
			last = r["name"]
			t, p = needs(r)
			if t or p:
				items.append({"media": media_wire.media(r), "needs_thumb": t, "needs_poster": p})
				if len(items) == n:
					return {"items": items, "next": paging.encode_cursor("", last)}
		if len(rows) < SCAN:
			return {"items": items, "next": None}


def _uploaded_image(media_id, field):
	row = frappe.db.get_value(MEDIA, str(media_id or "").strip(), ["name", "kind", "cdn_url"], as_dict=True) if not blank(media_id) else None
	if not row:
		raise StudioValidationError("That picture is not uploaded.", field=field)
	if row.get("kind") != "image" or blank(row.get("cdn_url")):
		raise StudioValidationError("A thumb or poster is an uploaded picture (purpose thumb).", field=field)
	return row


def thumb_set(media_id, thumb_media_id=None, poster_media_id=None) -> dict:
	row = frappe.db.get_value(MEDIA, str(media_id or "").strip(), ["name", *media_api.MEDIA_FIELDS[1:]], as_dict=True) if not blank(media_id) else None
	if not row or row.get("kind") not in KINDS:
		raise StudioNotFoundError("There is no image or video with that id.")
	if blank(thumb_media_id) and blank(poster_media_id):
		raise StudioValidationError("Give thumb_media_id, poster_media_id or both.", field="thumb_media_id")
	if not blank(poster_media_id) and row["kind"] != "video":
		raise StudioValidationError("Only a video has a poster.", field="poster_media_id")
	want_thumb, want_poster = needs(row)
	values: dict = {}
	if not blank(thumb_media_id):
		src = _uploaded_image(thumb_media_id, "thumb_media_id")
		if want_thumb and src["name"] != row["name"]:
			values["thumb_url"] = src["cdn_url"]
	if not blank(poster_media_id):
		src = _uploaded_image(poster_media_id, "poster_media_id")
		if want_poster and src["name"] != row["name"]:
			values["poster_url"] = src["cdn_url"]
	if not values:
		raise StudioAlreadyDoneError(current=media_wire.media(row))
	frappe.db.set_value(MEDIA, row["name"], values, update_modified=False)
	return media_api.media_wire_for(row["name"])
