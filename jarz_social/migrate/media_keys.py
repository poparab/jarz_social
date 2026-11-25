"""The one place that says where a media file lives and where it will live (DATA_MODEL 4.3 and 13).

Pure (no frappe): the importer, the plan CLI and the later copy job (Colab, 16 parallel streams) all import
``planned_s3_key`` so a file copied from the review server lands on exactly the key the importer wrote on
the Studio Media row.

A file is in one of two places in the old data:

* on S3 behind CloudFront: ``https://d2kmxpqxfsin2u.cloudfront.net/review/<key>`` -> ``s3_key = review/<key>``;
* on the old review server: a path relative to the media folder (``2026-11-10-feed-fixes-f-.../x.jpg``) or the
  absolute form ``/review/media/<rel>`` (references), served from ``https://erp.orderjarz.com/review/media/<rel>``.
  Its planned key is ``<prefix>/<rel>`` with ``<prefix>`` = ``review/legacy-<16 hex>``: one random value generated
  once for the whole copy, so the folder cannot collide with the existing ``review/<batch>-<hex>/`` uploads.
  The prefix is always a parameter (``legacy_media_prefix``), never a constant.
"""

from __future__ import annotations

import re

CLOUDFRONT_BASE = "https://d2kmxpqxfsin2u.cloudfront.net/"
CLOUDFRONT_PREFIX = CLOUDFRONT_BASE + "review/"
SERVER_BASE = "https://erp.orderjarz.com/review/media/"
SERVER_PATH_PREFIX = "/review/media/"
S3_PREFIX = "review/"


def is_cloudfront(a: str | None) -> bool:
	return bool(a) and str(a).startswith(CLOUDFRONT_PREFIX)


def server_rel_path(a: str) -> str:
	"""The path of an old-server file relative to the media folder (never starts with a slash)."""
	a = str(a or "").strip()
	for p in (SERVER_BASE, SERVER_PATH_PREFIX):
		if a.startswith(p):
			a = a[len(p):]
			break
	return a.lstrip("/")


PREFIX_RE = re.compile(r"^review/legacy-[0-9a-f]{16}$")


def check_prefix(prefix: str | None) -> str:
	if not prefix or not PREFIX_RE.match(str(prefix)):
		raise ValueError("legacy media prefix must look like review/legacy-<16 hex>")
	return str(prefix)


def planned_s3_key(server_rel_path_: str, prefix: str) -> str:
	"""The S3 key a review-server file gets when the copy job uploads it: ``<prefix>/<relative path>``.

	The relative path is kept exactly (forward slashes, no leading slash); a ``..`` segment is refused.
	Never key by file name alone: 665 names repeat in different folders.
	"""
	prefix = check_prefix(prefix)
	rel = server_rel_path(server_rel_path_).replace("\\", "/")
	if not rel:
		raise ValueError("an empty server path has no S3 key")
	if any(seg == ".." for seg in rel.split("/")):
		raise ValueError(f"a path with '..' is refused: {rel!r}")
	return f"{prefix}/{rel}"


def locate(a: str | None, prefix: str | None = None) -> dict | None:
	"""Where one old ``a`` / ``t`` / ``p`` value points: ``{storage, s3_key, cdn_url, server_rel, planned_s3_key}``.

	``s3_key`` is only set for files already on S3; ``planned_s3_key`` is always set for files we can copy
	(equal to ``s3_key`` for the ones already on S3; None for a server file when no ``prefix`` is given).
	Returns None for an empty value.
	"""
	a = str(a or "").strip()
	if not a:
		return None
	if is_cloudfront(a):
		key = S3_PREFIX + a[len(CLOUDFRONT_PREFIX):]
		return {"storage": "s3", "s3_key": key, "cdn_url": a, "server_rel": None, "planned_s3_key": key}
	if a.startswith("http://") or a.startswith("https://"):
		if not a.startswith(SERVER_BASE):
			return {"storage": "external", "s3_key": None, "cdn_url": a, "server_rel": None, "planned_s3_key": None}
	rel = server_rel_path(a)
	return {
		"storage": "review_server",
		"s3_key": None,
		"cdn_url": SERVER_BASE + rel,
		"server_rel": rel,
		"planned_s3_key": planned_s3_key(rel, prefix) if prefix else None,
	}


def url_of(a: str | None) -> str | None:
	"""The https URL an old ``t`` / ``p`` value is served from (for thumb_url / poster_url)."""
	loc = locate(a)
	return loc["cdn_url"] if loc else None
