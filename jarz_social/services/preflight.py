"""Pre-flight checks for a Social Post, run before it can reach "Checked".

``run_preflight(doc) -> (ok, report_md)``. ``ok`` is True when there are no errors
("Must fix"); warnings ("Check") do not block. The report is a markdown list with
errors first and a plain-words fix on every line. Network trouble never raises: it
becomes a "Meta could not open this link" error on the asset.

Meta limits are cited next to each constant. Sources (verified 2026-10-21):
  CP  = https://developers.facebook.com/docs/instagram-platform/content-publishing
  MED = https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
from datetime import datetime
from typing import Any

import frappe

from jarz_social.services import media_probe

# --- Meta limits ----------------------------------------------------------------
MAX_CAPTION_CHARS = 2200  # MED: caption 2,200 characters (settings may lower it)
MAX_HASHTAGS = 30  # MED: 30 hashtags
MAX_MENTIONS = 20  # MED: 20 @mentions
MAX_COLLABORATORS = 3  # MED: collaborators up to 3 usernames
MAX_ALT_TEXT = 1000  # MED: alt text up to 1,000 characters (feed + carousel images only)
MAX_IMAGE_BYTES = 8 * 1024 * 1024  # MED: JPEG 8 MB max
FEED_RATIO_MIN = 4 / 5  # MED: feed image aspect ratio 4:5 ...
FEED_RATIO_MAX = 1.91  # MED: ... to 1.91:1
RATIO_TOLERANCE = 0.005
PORTRAIT_916 = 9 / 16  # MED: 9:16 recommended (reels, stories)
REEL_RATIO_TOLERANCE = 0.01  # owner rule: reels within 1% of 9:16
REEL_MIN_S = 3  # MED: reels 3 seconds ...
REEL_MAX_S = 15 * 60  # MED: ... to 15 minutes
REEL_MAX_BYTES = 300 * 1024 * 1024  # MED: reels 300 MB max
STORY_MIN_S = 3  # MED: story video 3 to 60 seconds
STORY_MAX_S = 60
STORY_MAX_BYTES = 100 * 1024 * 1024  # MED: story video 100 MB max
STORY_MIN_FILES, STORY_MAX_FILES = 1, 20  # one story slot = 1 to 20 frames (the post's 20-file cap)
VIDEO_MAX_WIDTH = 1920  # MED: max width 1920 px
FPS_MIN, FPS_MAX = 23, 60  # MED: frame rate 23-60 FPS
CAROUSEL_MIN, CAROUSEL_MAX = 2, 20  # CP: carousels up to 20 items
FIRST_COMMENT_MAX = 2200  # same comment-length cap as a caption
OK_CODECS = media_probe.H264_FOURCCS + media_probe.HEVC_FOURCCS  # MED: HEVC or H.264

_TASHKEEL = re.compile("[ً-ٰٟۖ-ۭ]")
_ARABIC_LETTER = re.compile("[؀-ۿ]")
_HASHTAG = re.compile(r"(?<![\w&#])#[^\W_][\w]*", re.UNICODE)
_MENTION = re.compile(r"(?<![\w.@])@[\w.]{1,30}", re.UNICODE)
_E = "[\U0001F000-\U0001FAFF←-⇿⌀-⏿☀-➿⬀-⯿⤴⤵〰〽㊗㊙©®‼⁉™ℹ]"  # noqa: RUF001
_EMOJI = re.compile(
	rf"[\U0001F1E6-\U0001F1FF]{{2}}|{_E}[️\U0001F3FB-\U0001F3FF]*(?:‍{_E}[️\U0001F3FB-\U0001F3FF]*)*"
)


# --- text helpers -----------------------------------------------------------------

def normalise_arabic(text: str) -> str:
	"""Strip tashkeel + tatweel, unify alef/yaa/taa marbuta forms, casefold, collapse spaces."""
	text = unicodedata.normalize("NFKC", text or "")
	text = _TASHKEEL.sub("", text).replace("ـ", "")
	for src in "أإآٱ":
		text = text.replace(src, "ا")  # noqa: RUF001
	text = text.replace("ى", "ي").replace("ة", "ه")  # noqa: RUF001
	return re.sub(r"\s+", " ", text.casefold()).strip()


def word_matches(text_norm: str, word: str) -> bool:
	"""Arabic words match as substrings (prefixes/suffixes are glued on); English on word boundaries."""
	w = normalise_arabic(word)
	if not w:
		return False
	if _ARABIC_LETTER.search(w):
		return w in text_norm
	return re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text_norm) is not None


def find_banned(text: str, rows: list[Any]) -> list[tuple[str, str, str]]:
	"""Return [(word, kind, reason)] for each settings row found in text."""
	norm = normalise_arabic(text)
	hits = []
	for r in rows or []:
		word = _g(r, "word")
		if word and word_matches(norm, word):
			hits.append((str(word).strip(), str(_g(r, "kind") or "Banned"), str(_g(r, "reason") or "")))
	return hits


def count_emojis(text: str) -> int:
	return len(_EMOJI.findall(text or ""))


def count_hashtags(text: str) -> int:
	return len(_HASHTAG.findall(text or ""))


def count_mentions(text: str) -> int:
	return len(_MENTION.findall(text or ""))


# --- access helpers (rows/docs can be frappe docs, dicts or namespaces) ---------

def _g(obj: Any, key: str, default: Any = None) -> Any:
	if isinstance(obj, dict):
		v = obj.get(key, default)
	else:
		v = getattr(obj, key, default)
	return default if v is None else v


def _s(obj: Any, key: str, value: Any) -> None:
	if isinstance(obj, dict):
		obj[key] = value
	else:
		setattr(obj, key, value)


def _int(v: Any, default: int = 0) -> int:
	try:
		return int(float(v))
	except (TypeError, ValueError):
		return default


def _now() -> datetime:
	try:
		return frappe.utils.now_datetime()
	except Exception:
		return datetime.now()


def _abs_url(path: str) -> str:
	return frappe.utils.get_url(path)


class _Report:
	def __init__(self) -> None:
		self.errors: list[str] = []
		self.warnings: list[str] = []
		self.notes: dict[int, list[str]] = {}

	def error(self, what: str, fix: str, idx: int | None = None) -> None:
		self.errors.append(self._line(what, fix, idx))
		self._note(idx, f"Must fix: {what}")

	def warn(self, what: str, fix: str, idx: int | None = None) -> None:
		self.warnings.append(self._line(what, fix, idx))
		self._note(idx, f"Check: {what}")

	@staticmethod
	def _line(what: str, fix: str, idx: int | None) -> str:
		prefix = f"**Asset {idx}:** " if idx is not None else ""
		return f"{prefix}{what}. *Fix:* {fix}"

	def _note(self, idx: int | None, text: str) -> None:
		if idx is not None:
			self.notes.setdefault(idx, []).append(text)

	def markdown(self) -> str:
		parts = []
		if self.errors:
			parts.append("### Must fix\n" + "\n".join(f"- {e}" for e in self.errors))
		if self.warnings:
			parts.append("### Check\n" + "\n".join(f"- {w}" for w in self.warnings))
		if not parts:
			parts.append("### All checks passed\n- Nothing to fix.")
		return "\n\n".join(parts)


# --- main entry ---------------------------------------------------------------------

def run_preflight(doc: Any) -> tuple[bool, str]:
	"""Run every check on a Social Post. Mutates asset rows (dims/notes/url swap) and
	sets preflight_ok / preflight_report / preflight_at on ``doc``; the caller saves."""
	rep = _Report()
	settings = _settings()
	try:
		_check_text(doc, settings, rep)
		_check_options(doc, rep)
		_check_assets(doc, rep)
	except Exception as e:  # a bug here must not lose the whole report
		rep.error(f"Checks stopped early ({type(e).__name__}: {str(e)[:120]})", "run the checks again; if it repeats, tell the developer")
	ok = not rep.errors
	report = rep.markdown()
	for idx, row in enumerate(_g(doc, "assets", []) or [], start=1):
		_s(row, "check_note", "; ".join(rep.notes.get(idx, [])) or "OK")
	_s(doc, "preflight_ok", 1 if ok else 0)
	_s(doc, "preflight_report", report)
	_s(doc, "preflight_at", _now())
	return ok, report


def _settings() -> Any:
	try:
		return frappe.get_cached_doc("Social Account Settings")
	except Exception:
		return {}


# --- text checks ----------------------------------------------------------------------

def _check_text(doc: Any, settings: Any, rep: _Report) -> None:
	caption = str(_g(doc, "caption", "") or "")
	first_comment = str(_g(doc, "first_comment", "") or "")
	max_chars = min(_int(_g(settings, "max_caption_chars", 0)) or MAX_CAPTION_CHARS, MAX_CAPTION_CHARS)
	max_tags = min(_int(_g(settings, "max_hashtags", 0)) or MAX_HASHTAGS, MAX_HASHTAGS)
	max_emojis = _int(_g(settings, "max_emojis", 0)) or 30

	if not caption.strip():
		rep.warn("The caption is empty", "write a caption unless the post is meant to be silent")
	if len(caption) > max_chars:
		rep.error(f"The caption is {len(caption)} characters; the limit is {max_chars}", f"cut at least {len(caption) - max_chars} characters")
	tags = count_hashtags(caption)
	if tags > max_tags:
		rep.error(f"The caption has {tags} hashtags; the limit is {max_tags}", f"remove {tags - max_tags} hashtags")
	mentions = count_mentions(caption)
	if mentions > MAX_MENTIONS:
		rep.error(f"The caption has {mentions} @mentions; the limit is {MAX_MENTIONS}", f"remove {mentions - MAX_MENTIONS} mentions")
	emojis = count_emojis(caption)
	if emojis > max_emojis:
		rep.error(f"The caption has {emojis} emojis; the limit is {max_emojis}", f"remove {emojis - max_emojis} emojis")

	if len(first_comment) > FIRST_COMMENT_MAX:
		rep.error(f"The first comment is {len(first_comment)} characters; the limit is {FIRST_COMMENT_MAX}", "shorten it")
	if count_hashtags(first_comment) > max_tags:
		rep.error(f"The first comment has more than {max_tags} hashtags", "remove some hashtags")

	rows = list(_g(settings, "banned_words", []) or [])
	for label, text in (("caption", caption), ("first comment", first_comment)):
		for word, kind, reason in find_banned(text, rows):
			why = f" ({reason})" if reason else ""
			if kind.upper().startswith("HOLD"):
				rep.error(f'The {label} makes a claim that is on hold: "{word}"{why}', "remove the claim or get the owner to clear it first")
			else:
				rep.error(f'The {label} uses a banned word: "{word}"{why}', "remove or reword it")

	# Persona and situation are labels for the results, not something Instagram needs. A story is never stopped for them:
	# on 20 Dec 2026 the 124 stories of the Dec-Jan load had none, so every one stayed a Draft and never reached the
	# poster's "ready to post" list (PC-01214). For a story they are a warning; for every other post they still stop it.
	label_note = rep.warn if _g(doc, "post_type", "") == "Story" else rep.error
	if not str(_g(doc, "persona", "") or "").strip():
		label_note("Persona is empty", "fill in who this post speaks to")
	if not str(_g(doc, "situation", "") or "").strip():
		label_note("Situation is empty", "fill in the moment or situation the post is about")


def _check_options(doc: Any, rep: _Report) -> None:
	post_type = _g(doc, "post_type", "")
	collabs = [c for c in re.split(r"[,\s]+", str(_g(doc, "collaborators", "") or "")) if c]
	if len(collabs) > MAX_COLLABORATORS:
		rep.error(f"{len(collabs)} collaborators; the limit is {MAX_COLLABORATORS}", f"remove {len(collabs) - MAX_COLLABORATORS}")
	if collabs and post_type == "Story":
		rep.warn("Collaborators are ignored on stories", "clear the collaborators field or change the post type")
	alt = str(_g(doc, "alt_text", "") or "")
	if alt and post_type in ("Reel", "Story"):
		rep.warn("Alt text is ignored on reels and stories", "clear it (alt text works on images and carousels only)")
	if len(alt) > MAX_ALT_TEXT:
		rep.error(f"Alt text is {len(alt)} characters; the limit is {MAX_ALT_TEXT}", "shorten it")
	raw_tags = str(_g(doc, "user_tags", "") or "").strip()
	if raw_tags:
		try:
			tags = json.loads(raw_tags)
			if not isinstance(tags, list) or not all(isinstance(t, dict) and t.get("username") for t in tags):
				raise ValueError
			if post_type in ("Image", "Carousel") and not all("x" in t and "y" in t for t in tags):
				rep.error("A user tag has no x/y position", "give every tag an x and y between 0 and 1")
		except ValueError:
			rep.error("User tags are not a valid list", 'write them as [{"username": "name", "x": 0.5, "y": 0.5}]')
	if _g(doc, "trial_reel") and post_type != "Reel":
		rep.warn("Trial reel is ticked but this is not a reel", "untick trial reel")


# --- assets -----------------------------------------------------------------------------

def _check_assets(doc: Any, rep: _Report) -> None:
	post_type = _g(doc, "post_type", "")
	assets = list(_g(doc, "assets", []) or [])
	n = len(assets)
	if post_type in ("Reel", "Image") and n != 1:
		rep.error(f"A {post_type.lower()} needs exactly 1 file; there are {n}", "keep one file in the Assets table")
	elif post_type == "Story" and not STORY_MIN_FILES <= n <= STORY_MAX_FILES:
		# One story slot carries several frames (DATA_MODEL 5.1); the system itself posts only a one-frame story
		# (post_rules.story_auto_problems), a longer set goes by hand.
		rep.error(f"A story needs {STORY_MIN_FILES} to {STORY_MAX_FILES} files; there are {n}", "add or remove frames in the story")
	elif post_type == "Carousel" and not CAROUSEL_MIN <= n <= CAROUSEL_MAX:
		rep.error(f"A carousel needs {CAROUSEL_MIN} to {CAROUSEL_MAX} files; there are {n}", "add or remove files in the Assets table")
	elif not post_type:
		rep.error("Post type is not set", "choose Reel, Image, Carousel or Story")

	if post_type == "Reel" and assets and _g(assets[0], "media_type") != "VIDEO":
		rep.error("A reel needs a video file", "replace the file with a video", 1)
	if post_type == "Image" and assets and _g(assets[0], "media_type") != "IMAGE":
		rep.error("An image post needs an image file", "replace the file with an image", 1)

	cover = str(_g(doc, "cover_url", "") or "").strip()
	if cover:
		_check_cover(cover, rep)

	for idx, row in enumerate(assets, start=1):
		try:
			_check_asset(doc, row, idx, post_type, rep)
		except Exception as e:
			rep.error(f"Meta could not open this link ({type(e).__name__})", "check the link opens in a private browser window, then run checks again", idx)

	if post_type == "Carousel" and n >= 2:
		rep.warn("Instagram crops every slide to the shape of slide 1", "make all slides the same shape as the first one")


def _check_cover(cover: str, rep: _Report) -> None:
	res = media_probe.check_url(cover)
	if not res["ok"]:
		rep.error(f"Meta could not open the cover link ({res['error'] or 'HTTP ' + str(res['status'])})", "paste a public https link to a JPEG cover")
	elif res["content_type"] and "jpeg" not in res["content_type"]:
		rep.error(f"The cover is {res['content_type']}, not JPEG", "export the cover as JPEG")
	elif res["size"] and res["size"] > MAX_IMAGE_BYTES:
		rep.error("The cover is over 8 MB", "export a smaller JPEG")


def _check_asset(doc: Any, row: Any, idx: int, post_type: str, rep: _Report) -> None:
	url = str(_g(row, "url", "") or "").strip()
	media_type = _g(row, "media_type", "")
	if not url:
		rep.error("The file link is empty", "paste the https link of the file", idx)
		return
	if not url.lower().startswith("https://"):
		rep.error("The link is not https, so Meta cannot open it", "use an https:// link", idx)
		return
	reach = media_probe.check_url(url)
	if not reach["ok"]:
		why = reach["error"] or f"HTTP {reach['status']}"
		rep.error(f"Meta could not open this link ({why})", "make the file publicly readable, check the link in a private browser window, then run checks again", idx)
		return
	ctype = reach["content_type"]
	if media_type == "IMAGE":
		if ctype and not ctype.startswith("image/") and ctype != "application/octet-stream":
			rep.error(f"The link serves {ctype}, not an image", "link the image file itself, not a page", idx)
			return
		_check_image(doc, row, idx, post_type, url, rep)
	elif media_type == "VIDEO":
		if ctype and not ctype.startswith("video/") and ctype != "application/octet-stream":
			rep.error(f"The link serves {ctype}, not a video", "link the video file itself, not a page", idx)
			return
		if ctype == "application/octet-stream":
			rep.warn("The server labels the video as a generic download", "set the file's content-type to video/mp4 in S3", idx)
		_check_video(row, idx, post_type, url, rep)
	else:
		rep.error("Media type is not set", "choose IMAGE or VIDEO", idx)


# --- images -------------------------------------------------------------------------------

def _download_image(url: str, cap: int = 40 * 1024 * 1024) -> bytes:
	import requests

	resp = requests.get(url, headers={"User-Agent": "facebookexternalua"}, stream=True, timeout=media_probe.TIMEOUT)
	try:
		if resp.status_code != 200:
			raise OSError(f"HTTP {resp.status_code}")
		buf = b""
		for chunk in resp.iter_content(65536):
			buf += chunk
			if len(buf) > cap:
				raise OSError("image is larger than 40 MB")
		return buf
	finally:
		resp.close()


def _to_jpeg(img: Any) -> bytes:
	"""Encode a Pillow image as sRGB JPEG, keeping it under 8 MB."""
	from PIL import Image

	if img.mode in ("RGBA", "LA", "P"):
		rgba = img.convert("RGBA")
		bg = Image.new("RGB", rgba.size, (255, 255, 255))
		bg.paste(rgba, mask=rgba.getchannel("A"))
		img = bg
	elif img.mode != "RGB":
		img = img.convert("RGB")
	quality = 92
	while True:
		out = io.BytesIO()
		img.save(out, "JPEG", quality=quality, optimize=True)
		if out.tell() <= MAX_IMAGE_BYTES or quality <= 60:
			break
		quality -= 8
	data = out.getvalue()
	if len(data) > MAX_IMAGE_BYTES:
		w, h = img.size
		img = img.resize((max(1, w // 2), max(1, h // 2)))
		out = io.BytesIO()
		img.save(out, "JPEG", quality=85, optimize=True)
		data = out.getvalue()
	return data


def _save_public_file(doc: Any, filename: str, content: bytes) -> str:
	fdoc = {"doctype": "File", "file_name": filename, "content": content, "is_private": 0}
	name = _g(doc, "name", "")
	if name and not str(name).startswith("new-"):
		fdoc.update(attached_to_doctype="Social Post", attached_to_name=name)
	f = frappe.get_doc(fdoc)
	f.save(ignore_permissions=True)
	return f.file_url


def _check_image(doc: Any, row: Any, idx: int, post_type: str, url: str, rep: _Report) -> None:
	from PIL import Image, ImageOps

	try:
		data = _download_image(url)
	except Exception as e:
		rep.error(f"Meta could not open this link ({str(e)[:80]})", "make the file publicly readable and run checks again", idx)
		return
	try:
		img = Image.open(io.BytesIO(data))
		fmt = img.format
		img.load()
		img = ImageOps.exif_transpose(img)
	except Exception:
		rep.error("This file cannot be read as an image (HEIC and some formats are not supported)", "export it as JPEG or PNG and upload it again", idx)
		return
	width, height = img.size
	size = len(data)

	if fmt != "JPEG" or size > MAX_IMAGE_BYTES:
		try:
			jpeg = _to_jpeg(img)
			stem = re.sub(r"[^A-Za-z0-9_-]+", "-", url.rsplit("/", 1)[-1].rsplit(".", 1)[0])[:60] or "image"
			fname = f"{stem}-{hashlib.sha1(url.encode()).hexdigest()[:8]}.jpg"
			new_url = _abs_url(_save_public_file(doc, fname, jpeg))
		except Exception as e:
			rep.error(f"The image is {fmt or 'not JPEG'} and the automatic JPEG conversion failed ({type(e).__name__})", "export it as a JPEG under 8 MB and upload it again", idx)
			return
		if not _g(row, "original_url"):
			_s(row, "original_url", url)
		_s(row, "url", new_url)
		size = len(jpeg)
		rep.warn(f"The image was {fmt or 'not JPEG'} and was converted to JPEG", "nothing needed; the link now points to the JPEG copy", idx)
	_s(row, "width", width)
	_s(row, "height", height)
	_s(row, "codec", "JPEG")
	_s(row, "size_bytes", size)
	_s(row, "duration_s", 0)

	if size > MAX_IMAGE_BYTES:
		rep.error(f"The image is {size / 1048576:.1f} MB; the limit is 8 MB", "export it at a smaller size", idx)
	ratio = width / height if height else 0
	if post_type in ("Image", "Carousel"):
		if not (FEED_RATIO_MIN * (1 - RATIO_TOLERANCE) <= ratio <= FEED_RATIO_MAX * (1 + RATIO_TOLERANCE)):
			rep.error(f"The image shape is {width}x{height}; feed images must be between 4:5 (tall) and 1.91:1 (wide)", "crop it to 4:5, 1:1 or 1.91:1", idx)
	elif post_type == "Story" and abs(ratio - PORTRAIT_916) / PORTRAIT_916 > 0.02:
		rep.warn(f"The story image is {width}x{height}, not 9:16", "use a 1080x1920 image or it will show with borders", idx)
	if width < 320:
		rep.warn(f"The image is only {width}px wide", "use at least 320px, ideally 1080px", idx)


# --- video --------------------------------------------------------------------------------

def _check_video(row: Any, idx: int, post_type: str, url: str, rep: _Report) -> None:
	info = media_probe.probe_video(url)
	if not info["ok"]:
		rep.error(f"The video could not be read ({info['error']})", "export it again as MP4 (H.264) and upload it again", idx)
		return
	w, h, dur, codec, size = info["width"], info["height"], info["duration_s"], info["codec"], info["size_bytes"]
	_s(row, "width", w)
	_s(row, "height", h)
	_s(row, "duration_s", dur or 0)
	_s(row, "codec", codec)
	_s(row, "size_bytes", size or 0)

	if codec not in OK_CODECS:
		if codec in media_probe.DOLBY_VISION_FOURCCS:
			pass  # reported as HDR below
		else:
			rep.error(f"The video codec is {codec or 'unknown'}; Instagram needs H.264 or HEVC", "export as MP4 with H.264", idx)
	if info["hdr"]:
		rep.error(f"The video is HDR ({info['hdr']}); Instagram shows HDR video wrong or rejects it", "export it as SDR / turn off HDR on the phone before filming", idx)
	if info["vfr"]:
		rep.warn("The video has a variable frame rate, which can cause out-of-sync audio", "export at a constant frame rate (30 fps) in the editor", idx)
	fps = info.get("fps")
	if fps and not FPS_MIN <= fps <= FPS_MAX:
		rep.warn(f"The frame rate is about {fps:g} fps; Instagram wants {FPS_MIN} to {FPS_MAX}", "export at 30 fps", idx)
	if info["moov_at_end"]:
		rep.warn("The video index is at the end of the file, so it may start slowly or be refused", "export with \"fast start\" / \"optimise for web\" turned on", idx)
	if w and w > VIDEO_MAX_WIDTH:
		rep.warn(f"The video is {w}px wide; Instagram scales anything over {VIDEO_MAX_WIDTH}px down", "export at 1080x1920", idx)

	ratio = w / h if h else 0
	if post_type == "Reel":
		if dur is None or not REEL_MIN_S <= dur <= REEL_MAX_S:
			rep.error(f"The reel is {dur if dur is not None else '?'} s long; reels must be 3 s to 15 min", "trim or extend the video", idx)
		if abs(ratio - PORTRAIT_916) / PORTRAIT_916 > REEL_RATIO_TOLERANCE:
			rep.error(f"The reel is {w}x{h}, not 9:16", "export as 1080x1920 (vertical)", idx)
		if size and size > REEL_MAX_BYTES:
			rep.error(f"The reel is {size / 1048576:.0f} MB; the limit is 300 MB", "export at a lower bitrate", idx)
	elif post_type == "Story":
		if dur is None or not STORY_MIN_S <= dur <= STORY_MAX_S:
			rep.error(f"The story video is {dur if dur is not None else '?'} s long; stories must be 3 to 60 s", "trim the video", idx)
		if size and size > STORY_MAX_BYTES:
			rep.error(f"The story video is {size / 1048576:.0f} MB; the limit is 100 MB", "export at a lower bitrate", idx)
		if abs(ratio - PORTRAIT_916) / PORTRAIT_916 > 0.02:
			rep.warn(f"The story video is {w}x{h}, not 9:16", "export as 1080x1920", idx)
	elif post_type == "Carousel":
		if size and size > REEL_MAX_BYTES:
			rep.error(f"The video is {size / 1048576:.0f} MB; the limit is 300 MB", "export at a lower bitrate", idx)
		if not (FEED_RATIO_MIN * (1 - RATIO_TOLERANCE) <= ratio <= FEED_RATIO_MAX * (1 + RATIO_TOLERANCE)):
			rep.warn(f"The video shape is {w}x{h}; carousel slides should be between 4:5 and 1.91:1", "crop it to 4:5 or 1:1", idx)
