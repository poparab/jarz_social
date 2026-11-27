"""TikTok photo drafts: a static or carousel with the TikTok part is sent to the founder's TikTok drafts inbox AHEAD of its
slot (``is_draft`` true), where he adds a sound and posts it. Port of the old Studio's ``tt_publish.py`` photo path.

Window: from ``AHEAD_H`` (3 h) before the slot to the grace window (``trial_grace_h``, 3 h) after it. More than that past
the slot is MISSED and never sent. A photo the system cannot or may not send stays By hand and the card says why
(``tiktok_error``, and one notification worded in the reader's language).

Guards (nothing here weakens them): the kill switch, the host guard (``studio_publish_host``, so staging never posts),
Studio mode Live and the approval (``checks.check_post``, which also compares the approval hash with the content), the
approval itself (``approved_by`` and matching hashes), ``tiktok_enabled``, once per piece (``tiktok_part_wanted`` plus a
check that no other live post of the piece already has a draft), and the dedupe id. ``tiktok.publish_photo_draft`` writes
the pending mark BEFORE the request; a pending mark that was never settled blocks any further send of that post.
This module never writes a field of the approval hash.

Image rules (TikTok): JPG/JPEG/WebP, at most 1080x1920 (or 1920x1080) and 20 MB each, at most 35 photos. A PNG, or any image
over the limits, is converted at send time to a JPG (Pillow, quality 92, same aspect, shrunk only as far as needed), stored
under ``review/tiktok-photo/`` in the Studio media bucket and served from the Media CDN base.

Verified prefixes: TikTok pulls each picture from a URL whose prefix is verified in the TikTok developer app. The app has no
settings field for that, so the list is read from site config ``studio_tiktok_verified_prefixes`` (a list, or comma-separated
text). Empty or missing means nothing is verified and every photo stays By hand; nothing is guessed from the CDN domain.
"""

from __future__ import annotations

import hashlib
import io
from datetime import timedelta

import frappe
import requests
from frappe.utils import cint, cstr, get_datetime, now_datetime

from jarz_social.services import tiktok
from jarz_social.services.studio import words
from jarz_social.services.studio.publish import checks, config as publish_config, tell

POST = "Social Post"
AHEAD_H = 3.0
DEFAULT_GRACE_H = 3.0
VERIFIED_KEY = "studio_tiktok_verified_prefixes"
PHOTO_EXT = (".jpg", ".jpeg", ".webp")
IN_EXT = PHOTO_EXT + (".png",)  # a PNG is converted to a JPG at send time
OK_FORMATS = ("JPEG", "WEBP")
KNOWN_FORMATS = ("JPEG", "WEBP", "PNG")
MAX_SIDE_LONG, MAX_SIDE_SHORT = 1920, 1080
MAX_BYTES = 19 * 1024 * 1024  # TikTok's limit is 20 MB; one MB of margin
MAX_DOWNLOAD = 60 * 1024 * 1024
MAX_PHOTOS = 35
CAPTION_MAX = 4000
KEY_PREFIX = "review/tiktok-photo/"
DEFAULT_MAX_ATTEMPTS = 5
PREPARE_STEP = "photo_prepare"


class ByHand(Exception):
	"""The draft cannot be sent: the post stays By hand. ``code`` is the key under ``tiktok.why.``."""

	def __init__(self, code, detail=""):
		super().__init__(code)
		self.code = code
		self.detail = cstr(detail)


# --------------------------------------------------------------------------- pure rules


def _dt(value):
	return get_datetime(value)


def window_state(slot, now, grace_h=DEFAULT_GRACE_H, ahead_h=AHEAD_H) -> str:
	"""``early`` before ``ahead_h`` ahead of the slot, ``send`` from there to ``grace_h`` after it (inclusive), ``missed`` after."""
	slot, now = _dt(slot), _dt(now)
	if now < slot - timedelta(hours=ahead_h):
		return "early"
	if now <= slot + timedelta(hours=grace_h):
		return "send"
	return "missed"


def _norm_prefixes(value) -> list[str]:
	if isinstance(value, str):
		value = value.replace("\n", ",").split(",")
	return [cstr(p).strip() for p in (value or []) if cstr(p).strip().startswith("https://")]


def verified_prefixes() -> list[str]:
	return _norm_prefixes(publish_config.conf_value(VERIFIED_KEY))


def is_verified(url: str, prefixes) -> bool:
	return bool(url) and any(cstr(url).startswith(p) for p in prefixes or ())


def url_ext(url: str) -> str:
	path = cstr(url).split("?")[0].split("#")[0].lower()
	return path[path.rfind(".") :] if "." in path.rsplit("/", 1)[-1] else ""


def target_size(w: int, h: int) -> tuple[int, int]:
	"""The size the picture is sent at: unchanged when it fits 1080x1920 (portrait) or 1920x1080 (landscape), else scaled
	down to fit, same aspect."""
	mw, mh = (MAX_SIDE_SHORT, MAX_SIDE_LONG) if h >= w else (MAX_SIDE_LONG, MAX_SIDE_SHORT)
	scale = min(1.0, mw / w, mh / h)
	if scale >= 1.0:
		return w, h
	return max(1, round(w * scale)), max(1, round(h * scale))


def needs_conversion(url: str, fmt: str, w: int, h: int, nbytes: int) -> bool:
	"""False only for a JPG/JPEG/WebP file that already fits the size and weight limits."""
	return not (url_ext(url) in PHOTO_EXT and fmt in OK_FORMATS and target_size(w, h) == (w, h) and nbytes <= MAX_BYTES)


def inspect_image(data: bytes) -> dict:
	from PIL import Image

	try:
		im = Image.open(io.BytesIO(data))
		im.load()
	except Exception:
		raise ByHand("format") from None
	if im.format not in KNOWN_FORMATS:
		raise ByHand("format")
	return {"format": im.format, "w": im.size[0], "h": im.size[1]}


def to_jpeg(data: bytes) -> bytes:
	"""A TikTok-ready JPG of ``data``: transparency on white, orientation applied, shrunk only as far as the limit needs,
	quality 92 (lowered only when the file would still be too heavy)."""
	from PIL import Image, ImageOps

	im = Image.open(io.BytesIO(data))
	try:
		im = ImageOps.exif_transpose(im)
	except Exception:
		pass
	w, h = im.size
	nw, nh = target_size(w, h)
	if (nw, nh) != (w, h):
		im = im.resize((nw, nh), Image.LANCZOS)
	if im.mode in ("RGBA", "LA", "P"):
		im = im.convert("RGBA")
		bg = Image.new("RGB", im.size, (255, 255, 255))
		bg.paste(im, mask=im.split()[-1])
		im = bg
	else:
		im = im.convert("RGB")
	for quality in (92, 85, 75, 65):
		buf = io.BytesIO()
		im.save(buf, "JPEG", quality=quality, optimize=True)
		if buf.tell() <= MAX_BYTES:
			break
	return buf.getvalue()


def converted_key(data: bytes) -> str:
	return KEY_PREFIX + hashlib.sha1(data).hexdigest()[:20] + ".jpg"


def cdn_base() -> str:
	try:
		return cstr(frappe.get_cached_doc("Studio Settings").get("media_cdn_base")).strip().rstrip("/")
	except Exception:
		return ""


def _download(url: str) -> bytes:
	resp = requests.get(url, headers={"User-Agent": "jarz-social"}, timeout=60)
	resp.raise_for_status()
	if len(resp.content) > MAX_DOWNLOAD:
		raise ByHand("convert")
	return resp.content


def prepare_photos(urls: list[str]) -> tuple[list[str], list[tuple[str, bytes]]]:
	"""``(final urls, uploads)``: the URLs TikTok will pull, and the ``(key, jpeg bytes)`` of every converted picture that
	still has to be stored. Nothing is uploaded here."""
	base = cdn_base()
	final, uploads = [], []
	for url in urls:
		data = _download(url)
		info = inspect_image(data)
		if not needs_conversion(url, info["format"], info["w"], info["h"], len(data)):
			final.append(url)
			continue
		if not base:
			raise ByHand("not_verified")  # nowhere to put the converted file
		try:
			jpg = to_jpeg(data)
		except Exception:
			raise ByHand("convert") from None
		key = converted_key(data)
		final.append(f"{base}/{key}")
		uploads.append((key, jpg))
	return final, uploads


def store_uploads(uploads) -> None:
	from jarz_social.services.studio import s3

	for key, body in uploads:
		if not s3.head(key):
			s3.put_object(key, body, "image/jpeg")


# --------------------------------------------------------------------------- the post


def _g(row, key, default=None):
	return row.get(key, default) if isinstance(row, dict) else getattr(row, key, default)


def _set(name, **fields):
	frappe.db.set_value(POST, name, fields, update_modified=True)
	frappe.db.commit()


def _max_attempts() -> int:
	try:
		return int(publish_config.rule_number("post_max_attempts"))
	except Exception:
		return DEFAULT_MAX_ATTEMPTS


def _grace_h() -> float:
	try:
		return publish_config.grace_hours()
	except Exception:
		return DEFAULT_GRACE_H


def _transient(err) -> bool:
	status = getattr(err, "http_status", None)
	return bool(status and (status >= 500 or status == 429))


def by_hand(name, code, detail="", assignee=None) -> str:
	"""Leave the TikTok part By hand and say why: ``tiktok_error`` holds the English reason, one notification worded for
	each reader. The same reason is not written or sent twice."""
	why = words.line("tiktok.why." + code, detail=detail)
	text = words.plain(why)[:900]
	cur = frappe.db.get_value(POST, name, ["tiktok_status", "tiktok_error"], as_dict=True) or {}
	if cur.get("tiktok_status") == "By hand" and cur.get("tiktok_error") == text:
		return "by_hand"
	_set(name, tiktok_status="By hand", tiktok_error=text)
	tell.tiktok_by_hand(name, why, assignee)
	return "by_hand"


def _asset_urls(doc):
	assets = sorted(list(_g(doc, "assets") or []), key=lambda a: cint(_g(a, "idx", 0)))
	return assets, [cstr(_g(a, "url")) for a in assets]


def _utf16_len(text) -> int:
	return len(cstr(text).encode("utf-16-le")) // 2


def process_post(name, now=None) -> str:
	"""Send (or refuse, or skip) the draft of one post. Returns what happened: ``sent``, ``by_hand``, ``retry``, ``early``,
	``missed``, ``blocked``, ``skipped`` or ``not_photo``. Safe to call twice."""
	now = now or now_datetime()
	doc = frappe.get_doc(POST, name)
	if not cint(_g(doc, "post_to_tiktok")):
		return "skipped"  # not the post that carries the TikTok part (one per piece)
	if _g(doc, "tiktok_publish_id"):
		return "skipped"  # dedupe
	assets, urls = _asset_urls(doc)
	if not assets or any(cstr(_g(a, "media_type")).upper() != "IMAGE" for a in assets):
		return "not_photo"  # a reel goes through the publisher
	slot = _g(doc, "slot_time")
	if not slot:
		return "skipped"
	state = window_state(slot, now, _grace_h())
	if state != "send":
		return state
	assignee = _g(doc, "assignee")
	if cstr(_g(doc, "status")) != "Scheduled":
		return "blocked"
	if checks.check_post(doc):  # kill switch, host guard, Shadow, version, approval outcome, approval hash, gate
		return "blocked"
	from jarz_social.services.publisher import approval_ok

	if not approval_ok(doc):
		return "blocked"
	s = frappe.get_single("Social Account Settings")
	if not cint(s.get("tiktok_enabled")) or not tiktok.is_connected(s):
		return "skipped"
	piece = _g(doc, "studio_piece")
	if piece and frappe.db.exists(POST, {"studio_piece": piece, "name": ["!=", name], "status": ["!=", "Cancelled"], "tiktok_publish_id": ["is", "set"]}):
		return "skipped"  # a piece goes to TikTok once
	if tiktok.pending_photo_sends(name) > 0:
		return by_hand(name, "unconfirmed", assignee=assignee)
	if tiktok.photo_attempts(name) >= _max_attempts():
		return "skipped"  # already given up and said why
	try:
		share_id = _send(doc, urls)
	except ByHand as exc:
		return by_hand(name, exc.code, exc.detail, assignee)
	except tiktok.TikTokError as exc:
		if exc.code == "unconfirmed":
			return by_hand(name, "unconfirmed", assignee=assignee)
		if _transient(exc):
			if tiktok.photo_attempts(name) >= _max_attempts():
				return by_hand(name, "api_retries", cstr(exc)[:200], assignee)
			return "retry"
		return by_hand(name, "api", cstr(exc)[:200], assignee)
	except Exception as exc:
		from jarz_social.services.studio import errors

		if isinstance(exc, errors.StudioGateError):
			return "blocked"
		frappe.log_error(title="jarz_social: TikTok photo draft failed", message=frappe.get_traceback())
		if tiktok.pending_photo_sends(name) > 0:  # the request may have gone out: never send again
			return by_hand(name, "unconfirmed", assignee=assignee)
		tiktok._log(name, PREPARE_STEP, "tiktok_photo.prepare", {}, {"error": type(exc).__name__}, 0, "prepare")
		if tiktok.photo_attempts(name) >= _max_attempts():
			return by_hand(name, "convert", assignee=assignee)
		return "retry"
	_set(name, tiktok_status="Draft sent", tiktok_error="")
	tell.tiktok_draft_sent(name, assignee)
	return "sent" if share_id else "skipped"


def _send(doc, urls) -> str:
	"""The checks of the files, the conversion and storage, the verified-prefix check, then the one send."""
	caption = cstr(_g(doc, "caption")).strip()
	if not urls:
		raise ByHand("no_files")
	if len(urls) > MAX_PHOTOS:
		raise ByHand("too_many")
	if _utf16_len(caption) > CAPTION_MAX:
		raise ByHand("caption_long")
	if any(url_ext(u) not in IN_EXT for u in urls):
		raise ByHand("format")
	prefixes = verified_prefixes()
	if not prefixes:
		raise ByHand("not_verified")  # nothing is verified at TikTok for us: do not guess from the CDN domain
	final, uploads = prepare_photos(urls)
	if not all(is_verified(u, prefixes) for u in final):
		raise ByHand("not_verified")
	store_uploads(uploads)
	return tiktok.publish_photo_draft(doc, final)


def on_draft_failed(name, reason) -> None:
	"""TikTok reported FAILED on a draft it had accepted: the card goes back to By hand with the reason. The publish id
	stays, so the same photo is never sent again."""
	if frappe.db.get_value(POST, name, "tiktok_status") != "Draft sent":
		return
	by_hand(name, "failed", cstr(reason or "unknown")[:200], frappe.db.get_value(POST, name, "assignee"))


# --------------------------------------------------------------------------- the job


def send_due() -> dict:
	"""Cron every 5 minutes: send the draft of every photo post inside its window. Does nothing while publishing is
	off, on a site that is not the posting host, or while TikTok is off or not connected."""
	if not checks.kill_switch_on():
		return {"skipped": "kill switch off"}
	if not tiktok.posting_host_ok():
		return {"skipped": "not the posting host"}
	s = frappe.get_single("Social Account Settings")
	if not cint(s.get("tiktok_enabled")) or not tiktok.is_connected(s):
		return {"skipped": "TikTok off or not connected"}
	now = now_datetime()
	rows = frappe.get_all(
		POST,
		filters={
			"post_to_tiktok": 1,
			"status": "Scheduled",
			"tiktok_publish_id": ["is", "not set"],
			"tiktok_status": ["not in", ["Sent", "Draft sent", "Failed"]],
			"slot_time": ["between", [now - timedelta(hours=_grace_h()), now + timedelta(hours=AHEAD_H)]],
		},
		fields=["name"],
		order_by="slot_time asc",
		limit_page_length=50,
	)
	out: dict = {}
	for row in rows:
		try:
			result = process_post(row["name"], now)
		except Exception:
			frappe.log_error(title="jarz_social: TikTok photo draft job")
			result = "error"
		out[result] = out.get(result, 0) + 1
	return out
