"""Direct-to-S3 uploads and downloads (API_CONTRACT 1.8, 3.10; DATA_MODEL 4.3).

Nothing passes through the server: ``begin_upload`` hands the client presigned S3 URLs, ``complete_upload``
checks the object is there (HEAD) and writes the Studio Media row. Upload state lives in the cache for the life
of the presigned URLs; there is no DocType for it. All S3 calls go through ``s3.py``.
"""

from __future__ import annotations

import math
import re
import secrets
import time
from datetime import datetime, timedelta

import frappe

from jarz_social.services.studio import actor, s3
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioValidationError,
)
from jarz_social.services.studio.settings import get_settings
from jarz_social.services.studio.timefmt import iso_dt
from jarz_social.services.studio.wire import media as media_wire

MIB = 1024 * 1024
SINGLE_MAX = 16 * MIB  # contract 1.8: up to 16 MB is one presigned PUT
PART_SIZE = 8 * MIB
MAX_PARTS = 10000  # S3 limit
STORY_CLIP_MAX_BYTES = 80 * MIB  # the contract is silent: story clips <= 80 MB and <= 60.5 s
STORY_CLIP_MAX_SECONDS = 60.5
MAX_BYTES = 2 * 1024 * MIB  # sanity ceiling where the contract gives no size (not a contract number)
URL_SECONDS = 2 * 60 * 60  # presigned PUT / part URLs live 2 hours (expires_at)
STATE_SECONDS = URL_SECONDS + 10 * 60
DONE_SECONDS = 24 * 60 * 60
DOWNLOAD_SECONDS = 10 * 60
RATE_WINDOW_SECONDS = 60 * 60
RATE_LIMIT = 200  # begin_upload calls per person per hour; the Colab robot (Studio Uploader) and the bot (Studio Service) are exempt

PURPOSES = ("version_file", "story_frame", "asset", "consent_proof", "reference_image", "thumb")
IMAGE_ONLY_PURPOSES = ("consent_proof", "reference_image", "thumb")  # thumb (1.19): a small JPEG the media-thumbs job makes
# Sound files (the listen-back check of a rendered reel). Stored as Studio Media ``kind = "audio"``: that kind is
# refused wherever a file joins the library (Studio Asset), a version, a reference, a consent proof or a post, so it
# never reaches the library, the rating feed or a post. Only the uploader and service roles may send one, and only
# with purpose ``asset``.
AUDIO_TYPES = (
	"audio/ogg", "audio/opus", "audio/wav", "audio/x-wav", "audio/vnd.wave", "audio/mp4", "audio/x-m4a", "audio/m4a",
	"audio/mpeg", "audio/mp3",
)  # fmt: skip
AUDIO_PURPOSE = "asset"
AUDIO_MAX_BYTES = 25 * MIB
IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp", "image/heic", "image/heif")
VIDEO_TYPES = ("video/mp4", "video/quicktime", "video/webm", "video/x-m4v")
EXT_OF_TYPE = {
	"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/heic": ".heic",
	"image/heif": ".heif", "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm",
	"video/x-m4v": ".m4v", "audio/ogg": ".opus", "audio/opus": ".opus", "audio/wav": ".wav", "audio/x-wav": ".wav",
	"audio/vnd.wave": ".wav", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/m4a": ".m4a", "audio/mpeg": ".mp3",
	"audio/mp3": ".mp3",
}  # fmt: skip
_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")

MEDIA = "Studio Media"


# ---- rules (pure) ----------------------------------------------------------------------------


def media_kind(content_type: str) -> str:
	ct = str(content_type)
	return "video" if ct.startswith("video/") else "audio" if ct.startswith("audio/") else "image"


def safe_filename(filename: str, content_type: str) -> str:
	"""A key-safe file name: no path, ASCII only, 100 characters at most, an extension that matches the type."""
	base = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
	stem, dot, ext = base.rpartition(".")
	if not dot:
		stem, ext = base, ""
	stem = _SAFE.sub("_", stem).strip("._-")[:80] or "file"
	ext = _SAFE.sub("", ext).lower()[:8]
	if not ext:
		ext = EXT_OF_TYPE.get(content_type, "").lstrip(".")
	return f"{stem}.{ext}" if ext else stem


def upload_errors(filename, content_type, size, purpose, sha256) -> list[tuple[str, str]]:
	"""``[(field, message)]`` for a begin_upload request. Empty list = fine."""
	out: list[tuple[str, str]] = []
	if blank(filename):
		out.append(("filename", "Give the file name."))
	if purpose not in PURPOSES:
		out.append(("purpose", "purpose must be one of: " + ", ".join(PURPOSES) + "."))
	ct = str(content_type or "").strip().lower()
	if ct in AUDIO_TYPES:
		if purpose != AUDIO_PURPOSE:
			out.append(("purpose", f"A sound file is uploaded with purpose {AUDIO_PURPOSE}."))
	elif ct not in IMAGE_TYPES + VIDEO_TYPES:
		out.append(("content_type", "This file type is not supported. Use a JPEG, PNG, WebP or HEIC photo, or an MP4 or MOV video."))
	elif purpose in IMAGE_ONLY_PURPOSES and ct not in IMAGE_TYPES:
		out.append(("content_type", "This needs a photo, not a video."))
	if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
		out.append(("bytes", "bytes must be the size of the file, more than 0."))
	elif ct in AUDIO_TYPES and size > AUDIO_MAX_BYTES:
		out.append(("bytes", f"A sound file can be {AUDIO_MAX_BYTES // MIB} MB at most. This one is {size // MIB} MB."))
	elif size > MAX_BYTES:
		out.append(("bytes", f"This file is too large ({size // MIB} MB). The most Studio takes is {MAX_BYTES // MIB} MB."))
	elif purpose == "story_frame" and ct in VIDEO_TYPES and size > STORY_CLIP_MAX_BYTES:
		out.append(("bytes", f"A story clip can be 80 MB at most. This one is {size // MIB} MB: trim or compress it."))
	if not blank(sha256) and not _SHA256.match(str(sha256).strip()):
		out.append(("sha256", "sha256 must be 64 hex characters."))
	return out


def story_clip_errors(purpose, kind, duration_s) -> list[str]:
	"""A story clip is 60.5 s at most. Nothing sends a duration at upload time; the media service calls this
	once it has probed the file."""
	if purpose == "story_frame" and kind == "video" and duration_s and float(duration_s) > STORY_CLIP_MAX_SECONDS:
		return [f"A story clip can be {STORY_CLIP_MAX_SECONDS:g} seconds at most."]
	return []


def part_sizes(size: int) -> list[int]:
	"""Bytes of each 8 MiB part; the last is the remainder."""
	n = math.ceil(size / PART_SIZE)
	return [PART_SIZE] * (n - 1) + [size - PART_SIZE * (n - 1)]


def build_key(purpose: str, filename: str, today: str, token: str) -> str:
	"""``review/<date>-<purpose>-<12 hex>/<file>``: the existing ``review/<batch>-<hex>/...`` layout, folder unguessable."""
	slug = purpose.replace("_", "-")
	return f"review/{today}-{slug}-{token}/{filename}"


def parts_errors(parts, expected: int) -> str | None:
	"""A message when the client's ``parts`` are not exactly parts 1..expected with an ETag each."""
	if not isinstance(parts, list) or not parts:
		return "parts is needed for a big file: a list of {part_no, etag}, one for every part."
	seen = set()
	for p in parts:
		if not isinstance(p, dict):
			return "Each part must be {part_no, etag}."
		try:
			no = int(p.get("part_no"))
		except (TypeError, ValueError):
			return "Each part needs a whole part_no."
		if blank(p.get("etag")):
			return f"Part {no} has no etag."
		seen.add(no)
	if len(seen) != len(parts) or seen != set(range(1, expected + 1)):
		return f"This file has {expected} parts: send part 1 to {expected}, each once."
	return None


# ---- upload state ----------------------------------------------------------------------------


def _state_key(upload_id: str) -> str:
	return f"studio_upload|{upload_id}"


def _load(upload_id) -> dict:
	"""The state of an upload the caller started; anything else is NOT_FOUND (never says whose it is)."""
	state = frappe.cache().get_value(_state_key(str(upload_id or "").strip()))
	if not state or state.get("user") != frappe.session.user:
		raise StudioNotFoundError("This upload is no longer there. Start it again.")
	return state


def _check_rate() -> None:
	have = set(actor.user_roles())
	if actor.UPLOADER in have or actor.is_service(have):  # volume exemption: the Colab robot and the bot send hundreds of files in a run
		return
	key = f"studio_upload_rate|{frappe.session.user}"
	now = time.time()
	box = frappe.cache().get_value(key) or {"n": 0, "start": now}
	if now - box["start"] >= RATE_WINDOW_SECONDS:
		box = {"n": 0, "start": now}
	if box["n"] >= RATE_LIMIT:
		raise frappe.RateLimitExceededError("Too many uploads this hour.")
	box["n"] += 1
	frappe.cache().set_value(key, box, expires_in_sec=max(1, int(RATE_WINDOW_SECONDS - (now - box["start"]))))


def _today() -> str:
	return frappe.utils.nowdate()


def _now() -> datetime:
	return frappe.utils.now_datetime()


# ---- begin / complete / abort ----------------------------------------------------------------


def begin_upload(filename, content_type, size, purpose, sha256=None) -> dict:
	problems = upload_errors(filename, content_type, size, purpose, sha256)
	if problems:
		field, message = problems[0]
		raise StudioValidationError(message, field=field)
	ct = str(content_type).strip().lower()
	if ct in AUDIO_TYPES:
		roles = set(actor.user_roles())
		if actor.UPLOADER not in roles and not actor.is_service(roles):
			raise StudioNotPermittedError("Sound files are sent by the uploader robot and the Studio bot only.")
	_check_rate()
	s3.ensure_configured()
	name = safe_filename(filename, ct)
	key = build_key(purpose, name, _today(), secrets.token_hex(6))
	upload_id = "UPL-" + secrets.token_hex(5)
	expires = _now() + timedelta(seconds=URL_SECONDS)
	state = {
		"user": frappe.session.user,
		"key": key,
		"filename": name,
		"content_type": ct,
		"bytes": size,
		"purpose": purpose,
		"kind": media_kind(ct),
		"sha256": str(sha256).strip().lower() if not blank(sha256) else None,
		"mode": "single" if size <= SINGLE_MAX else "multipart",
		"s3_upload_id": None,
		"n_parts": 1,
		"media_id": None,
	}
	out = {
		"upload_id": upload_id,
		"mode": state["mode"],
		"media_kind": state["kind"],
		"expires_at": iso_dt(expires),
		"part_size": None,
		"put": None,
		"parts": [],
	}
	if state["mode"] == "single":
		out["put"] = s3.presign_put(key, ct, URL_SECONDS)
	else:
		sizes = part_sizes(size)
		if len(sizes) > MAX_PARTS:
			raise StudioValidationError("This file is too large to upload.", field="bytes")
		state["s3_upload_id"] = s3.create_multipart(key, ct)
		state["n_parts"] = len(sizes)
		out["part_size"] = PART_SIZE
		out["parts"] = [
			{"part_no": i, "url": s3.presign_part(key, state["s3_upload_id"], i, URL_SECONDS), "size": sz}
			for i, sz in enumerate(sizes, 1)
		]
	frappe.cache().set_value(_state_key(upload_id), state, expires_in_sec=STATE_SECONDS)
	return out


def media_wire_for(name: str) -> dict:
	row = frappe.get_all(MEDIA, filters={"name": name}, fields=MEDIA_FIELDS, limit_page_length=1)
	if not row:
		raise StudioNotFoundError("This file is no longer there.")
	return media_wire.media(row[0])


MEDIA_FIELDS = [
	"name", "kind", "s3_key", "cdn_url", "thumb_url", "poster_url", "feed_url", "width", "height", "duration_s",
	"storage",
]  # fmt: skip


def complete_upload(upload_id, parts=None, sha256=None) -> dict:
	state = _load(upload_id)
	if state.get("media_id"):
		raise StudioAlreadyDoneError(current=media_wire_for(state["media_id"]))
	if not blank(sha256) and not _SHA256.match(str(sha256).strip()):
		raise StudioValidationError("sha256 must be 64 hex characters.", field="sha256")
	given = str(sha256).strip().lower() if not blank(sha256) else None
	if given and state.get("sha256") and given != state["sha256"]:
		raise StudioValidationError("The checksum does not match the one given when the upload began.", field="sha256")
	if state["mode"] == "multipart":
		message = parts_errors(parts, state["n_parts"])
		if message:
			raise StudioValidationError(message, field="parts")
	cdn_base = str(get_settings().get("media_cdn_base") or "").strip()
	if not cdn_base:
		raise s3.S3ConfigError("Studio Settings has no Media CDN Base. Set media_cdn_base before uploads can finish.")
	key = state["key"]
	if state["mode"] == "multipart":
		ordered = sorted(({"part_no": int(p["part_no"]), "etag": str(p["etag"])} for p in parts), key=lambda p: p["part_no"])
		try:
			s3.complete_multipart(key, state["s3_upload_id"], ordered)
		except s3.S3Error as exc:
			if exc.code in ("InvalidPart", "InvalidPartOrder", "EntityTooSmall"):
				raise StudioValidationError(
					"One of the parts did not reach storage correctly. Upload the missing parts again and finish.",
					field="parts",
				) from None
			if exc.code == "NoSuchUpload":
				raise StudioNotFoundError("This upload is no longer there. Start it again.") from None
			raise
	found = s3.head(key)
	if found is None:
		raise StudioValidationError("The file has not reached storage yet. Finish uploading it, then try again.", field="upload_id")
	if int(found["bytes"]) != int(state["bytes"]):
		if state["mode"] == "single":
			s3.delete(key)  # a wrong file under this key: remove it so the client can send the right one
		raise StudioValidationError(
			f"The stored file is {found['bytes']} bytes but {state['bytes']} were announced. Upload it again.",
			field="upload_id",
		)
	doc = frappe.get_doc(
		{
			"doctype": MEDIA,
			"kind": state["kind"],
			"s3_key": key,
			"cdn_url": cdn_base.rstrip("/") + "/" + key,
			"sha256": given or state.get("sha256"),
			"bytes": int(found["bytes"]),
			"storage": "s3",
			"source": "upload",
		}
	)
	doc.insert(ignore_permissions=True)
	state["media_id"] = doc.name
	frappe.cache().set_value(_state_key(str(upload_id).strip()), state, expires_in_sec=DONE_SECONDS)
	return media_wire_for(doc.name)


def abort_upload(upload_id) -> dict:
	state = _load(upload_id)
	if state.get("media_id"):
		raise StudioValidationError("This upload is already finished; its file cannot be cancelled.", field="upload_id")
	try:
		if state["mode"] == "multipart":
			s3.abort_multipart(state["key"], state["s3_upload_id"])
		else:
			s3.delete(state["key"])
	except s3.S3Error as exc:
		if exc.code != "NoSuchUpload":
			raise
	frappe.cache().delete_value(_state_key(str(upload_id).strip()))
	return {"ok": True}


# ---- download --------------------------------------------------------------------------------


def download_name(row) -> str:
	source = str(row.get("s3_key") or row.get("cdn_url") or "").split("?")[0]
	return source.rsplit("/", 1)[-1] or f"{row.get('name')}"


def disposition(filename: str, attachment: bool) -> str:
	ascii_name = _SAFE.sub("_", filename) or "file"
	return f'{"attachment" if attachment else "inline"}; filename="{ascii_name}"'


def download_link(media_id, purpose=None) -> dict:
	mode = (purpose or "download").strip().lower()
	if mode not in ("download", "view"):
		raise StudioValidationError("purpose must be download or view.", field="purpose")
	rows = frappe.get_all(MEDIA, filters={"name": str(media_id or "").strip()}, fields=MEDIA_FIELDS, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError("This file is no longer there.")
	row = rows[0]
	filename = download_name(row)
	expires = _now() + timedelta(seconds=DOWNLOAD_SECONDS)
	if row.get("storage") == "s3" and row.get("s3_key"):
		url = s3.presign_get(row["s3_key"], DOWNLOAD_SECONDS, disposition(filename, mode == "download"))
	else:
		url = row.get("cdn_url") or ""  # still on the review server: its own https URL, no presigning possible
	return {"url": url, "expires_at": iso_dt(expires), "filename": filename}



# ---- the file itself, same origin (a browser cannot read a CloudFront or S3 object cross-origin) ----


MAX_FILE_BYTES = 250 * 1024 * 1024  # the whole file goes through the server's memory; a bigger one is saved from its link
_GUESS = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".heic": "image/heic",
	".mp4": "video/mp4", ".mov": "video/quicktime", ".m4v": "video/x-m4v", ".webm": "video/webm"}  # fmt: skip


def _allowed_hosts(url: str) -> set[str]:
	"""Hosts a stored file may be fetched from: the file's own host and the Media CDN Base host (the review server
	now answers its old ``/review/media/`` URLs with a redirect to CloudFront)."""
	from urllib.parse import urlsplit

	hosts = {urlsplit(str(url)).hostname or ""}
	cdn = str(get_settings().get("media_cdn_base") or "").strip()
	if cdn:
		hosts.add(urlsplit(cdn).hostname or "")
	return {h.lower() for h in hosts if h}


def _review_server_file(url: str) -> dict:
	"""A file fetched by its own https URL (a file still on the review server, or an S3 file by its CDN URL when this
	site has no S3 keys). Capped; at most 3 redirects, each to https on an allowed host, never to anywhere else."""
	from urllib.parse import urljoin, urlsplit

	import requests

	allowed = _allowed_hosts(url)
	for _hop in range(4):
		parts = urlsplit(str(url))
		if parts.scheme.lower() != "https" or (parts.hostname or "").lower() not in allowed:
			raise StudioValidationError("This file cannot be sent from here. Save it from its link.", field="media_id")
		resp = requests.get(url, timeout=60, stream=True, allow_redirects=False)
		if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
			url = urljoin(url, resp.headers["Location"])
			resp.close()
			continue
		break
	else:
		raise StudioNotFoundError("This file is no longer there.")
	if resp.status_code != 200:
		raise StudioNotFoundError("This file is no longer there.")
	body, size = [], 0
	for chunk in resp.iter_content(1024 * 1024):
		size += len(chunk)
		if size > MAX_FILE_BYTES:
			raise StudioValidationError("This file is too big to send from here. Save it from its link.", field="media_id")
		body.append(chunk)
	return {"body": b"".join(body), "content_type": resp.headers.get("Content-Type")}


def serve_file(media_id, purpose=None) -> None:
	"""The bytes of a Studio Media file, from this server's own address (the share sheet and the save-to-device button
	need a Blob, and CloudFront sends no CORS header). Sets Frappe's file response: ``Content-Type`` from the stored
	object, ``Content-Disposition`` attachment (``purpose=download``, the default) or inline (``view``). Returns None."""
	mode = (purpose or "download").strip().lower()
	if mode not in ("download", "view"):
		raise StudioValidationError("purpose must be download or view.", field="purpose")
	rows = frappe.get_all(MEDIA, filters={"name": str(media_id or "").strip()}, fields=MEDIA_FIELDS, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError("This file is no longer there.")
	row = rows[0]
	filename = download_name(row)
	try:
		if row.get("storage") == "s3" and row.get("s3_key"):
			try:
				got = s3.get_object(row["s3_key"], MAX_FILE_BYTES)
			except s3.S3ConfigError:
				got = _review_server_file(row.get("cdn_url") or "")  # a site without S3 keys reads it by its CDN URL
		else:
			got = _review_server_file(row.get("cdn_url") or "")
	except s3.S3Error as exc:
		if exc.code in ("NoSuchKey", "404", "NotFound"):
			raise StudioNotFoundError("This file is no longer there.") from None
		if exc.code == "TooLarge":
			raise StudioValidationError("This file is too big to send from here. Save it from its link.", field="media_id") from None
		raise
	ctype = str(got.get("content_type") or "").split(";")[0].strip().lower()
	if not ctype.startswith(("image/", "video/", "audio/")):
		ctype = _GUESS.get(("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else "", "application/octet-stream")
	response = frappe.local.response
	response["filename"] = _SAFE.sub("_", filename) or "file"
	response["filecontent"] = got["body"]
	response["content_type"] = ctype
	response["display_content_as"] = "attachment" if mode == "download" else "inline"
	response["type"] = "download"
