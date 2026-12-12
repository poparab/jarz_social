"""Studio Media rules (section 4.3). A Media row is one stored file, never a Frappe File.

Renditions and probing (``media.py`` in the spec's "Changed by") are a later package and extend this module.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from jarz_social.services.studio.common import blank

KINDS = ("image", "video", "audio")  # audio: QC listen-back files only; see media_api.AUDIO_TYPES
STORAGES = ("s3", "review_server")
SOURCES = ("upload", "legacy_item", "legacy_story", "legacy_reference")
_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")

# Written once: empty to a value is allowed (the copy job sets s3_key later), a second change is not.
WRITE_ONCE = ("s3_key", "sha256", "bytes")

# (DocType, fieldname) that point at a Media row. A Media row is not deleted while any does.
REFERENCED_BY = (
	("Studio Version Media", "media"),
	("Studio Version", "origin_media"),
	("Studio Asset", "media"),
	("Studio Asset", "consent_proof"),
	("Post Asset", "studio_media"),
	("Post Asset", "baked_media"),
	("Studio Reference", "image"),
	("Studio Competitor", "image"),
)


def media_errors(doc: Mapping[str, Any], cdn_base: str | None) -> list[str]:
	out: list[str] = []
	if doc.get("kind") not in KINDS:
		out.append("A media file is an image, a video or (QC listen-back only) a sound.")
	if doc.get("storage") not in STORAGES:
		out.append("Storage is s3 or review_server.")
	if doc.get("source") not in SOURCES:
		out.append("The media source is upload, legacy_item, legacy_story or legacy_reference.")
	sha = doc.get("sha256")
	if not blank(sha) and not _SHA256.match(str(sha)):
		out.append("The SHA-256 must be 64 hex characters.")
	if doc.get("storage") == "s3":
		if blank(doc.get("s3_key")):
			out.append("A file stored on s3 needs its S3 key.")
		# Files still on the review server keep their https://erp.orderjarz.com URL until the copy job runs.
		if not blank(cdn_base) and not str(doc.get("cdn_url") or "").startswith(str(cdn_base)):
			out.append("The CDN URL must start with the media CDN base in Studio Settings.")
	return out


def change_errors(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
	"""``kind`` never changes after creation; ``s3_key``, ``sha256`` and ``bytes`` are write-once."""
	out: list[str] = []
	if before.get("kind") != after.get("kind"):
		out.append("The kind of a media file cannot change.")
	for f in WRITE_ONCE:
		b, a = before.get(f), after.get(f)
		if not (blank(b) or b == 0) and b != a:
			out.append(f"{f} is written once and cannot change.")
	return out


def in_use_errors(usage: Mapping[str, int]) -> list[str]:
	"""``usage``: label -> count of rows that point at the media."""
	used = [label for label, n in usage.items() if n]
	if used:
		return ["This file is still used by: " + ", ".join(used) + ". It cannot be deleted."]
	return []
