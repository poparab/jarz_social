"""Files that an old ``admin/items`` call names by URL: find or make their Studio Media rows.

The old poster could point a file at CloudFront (``<cdn>/review/<folder>/<name>``) with no upload step. The new
system keeps every file as a Studio Media row, so such a URL is accepted only when it is on the configured media
CDN base and its key passes the rules the importer applies to an already-on-S3 file (``migrate.media_keys``: key
under ``review/``, no ``..`` segment, no empty name). The row is found by its ``s3_key`` (or its url) or made once.
Any other host is refused in plain words. ``plan`` checks everything and writes nothing; ``ensure`` writes.
"""

from __future__ import annotations

from typing import Any

import frappe

from jarz_social.migrate import media_keys
from jarz_social.migrate.transform.context import media_kind
from jarz_social.services.studio.compat.errors import refused
from jarz_social.services.studio.settings import get_settings

MEDIA = "Studio Media"


def cdn_base() -> str:
	return str(get_settings().get("media_cdn_base") or "").strip().rstrip("/")


def cdn_key(url: Any, base: str | None = None) -> str | None:
	"""The S3 key of ``url`` when it is a file on the media CDN under ``review/``; ``None`` otherwise (pure)."""
	url = str(url or "").strip()
	base = (base if base is not None else cdn_base()).rstrip("/")
	if not url or not base:
		return None
	prefix = f"{base}/{media_keys.S3_PREFIX}"
	if not url.startswith(prefix) or any(c in url for c in ("?", "#", "\\", " ")):
		return None
	rest = url[len(prefix) :]
	if not rest or rest.endswith("/") or any(seg in ("", "..", ".") for seg in rest.split("/")):
		return None
	return media_keys.S3_PREFIX + rest


def _existing(url: str, key: str | None) -> str | None:
	if key:
		found = frappe.db.get_value(MEDIA, {"s3_key": key}, "name")
		if found:
			return found
	return frappe.db.get_value(MEDIA, {"cdn_url": url}, "name")


def _no_file(item_id) -> Exception:
	return refused(
		f"Posting {item_id} from a file URL",
		"The file is not in the Studio yet: send it with the media flow (media.begin_upload / complete_upload), or give its "
		"CloudFront address under the Studio's media CDN (<cdn>/review/<folder>/<file>).",
	)


def plan(item_id, entries) -> list[dict]:
	"""One spec per media entry of the old item: ``{name}`` for a row that exists, or ``{make: {...}}`` to create."""
	specs = []
	base = cdn_base()
	for m in entries or []:
		if not isinstance(m, dict):
			raise _no_file(item_id)
		url = str(m.get("a") or m.get("p") or "").strip()
		found = _existing(url, cdn_key(url, base)) if url else None
		if found:
			specs.append({"name": found})
			continue
		key = cdn_key(url, base)
		if key is None:
			raise _no_file(item_id)
		extra = {}
		for field, src in (("thumb_url", m.get("t")), ("poster_url", m.get("p") if m.get("a") else None)):
			if src:
				if cdn_key(src, base) is None:
					raise _no_file(item_id)
				extra[field] = str(src).strip()
		row = {
			"doctype": MEDIA, "kind": media_kind(m.get("k"), url), "s3_key": key, "cdn_url": url,
			"storage": "s3", "source": "upload", **extra,
		}  # fmt: skip
		for field, src in (("width", m.get("w")), ("height", m.get("h"))):
			if isinstance(src, (int, float)) and not isinstance(src, bool) and src > 0:
				row[field] = int(src)
		if m.get("l") in ("en", "ar"):
			row["lang"] = m["l"]
		specs.append({"make": row})
	return specs


def ensure(spec: dict) -> str:
	"""The Studio Media name of one planned entry; makes the row when it is not there yet (a repeat finds it)."""
	if "name" in spec:
		return spec["name"]
	row = spec["make"]
	found = _existing(row["cdn_url"], row["s3_key"])
	if found:
		return found
	doc = frappe.get_doc(dict(row))
	doc.insert(ignore_permissions=True)
	return doc.name
