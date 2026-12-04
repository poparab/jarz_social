"""The Studio assistant: interpret a note into a draft, confirm it through the existing Studio endpoint, answer questions.

The design is the POS assistant's (copied, not imported: ``jarz_pos`` is a different domain):

* ``interpret``: voice (Gemini transcription, overlapped with reading the catalog) + typed text + up to 4 photos are ONE
  message to one structured-output Claude call (``schema.ASSISTANT_SCHEMA``, flat, no unions, prompt-cached system and
  catalog blocks). The answer becomes drafts (``draft.py``); the model's ids are checked, never trusted. Questions go to a
  read-only tool loop (``ask.py``); the briefing is deterministic (``briefing.py``).
* ``confirm``: the (edited) draft is re-validated, then posted by calling the EXISTING Studio endpoint as the person, with
  ``request_id`` = the request's name (one step) or ``<name>.<n>`` (several), so a second tap replays instead of repeating.
  On an error envelope the draft is kept and the request is ``Failed`` with the envelope's message; a retry resumes after
  the steps that already went through.

The Studio endpoints are reached through ``registry`` (``api/studio/assistant.py`` builds it): an endpoint function is only
ever called by the API layer (api/studio/README.md), and the registry also answers "may this person call it?" from the
endpoint's own role list, which is the gate of each kind. Nothing here imports ``jarz_pos``, ``jarz_courier`` or Woo.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import time
from datetime import date
from typing import Any

import frappe

from jarz_social.services.studio import settings as studio_settings
from jarz_social.services.studio.errors import (
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioValidationError,
)
from jarz_social.services.studio_assistant import ask as ask_mod
from jarz_social.services.studio_assistant import briefing as briefing_mod
from jarz_social.services.studio_assistant import catalog, creative, lines, nudges, threads, transcribe
from jarz_social.services.studio_assistant import draft as drafts
from jarz_social.services.studio_assistant import schema as sc
from jarz_social.services.studio_assistant.lines import T

REQUEST = "Studio Assistant Request"
SETTINGS_DOCTYPE = "Jarz Chat Settings"
DEFAULT_MODEL = "claude-sonnet-5-5"
ALLOWED_MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5")
POSTING_LIVE_SECONDS = 120
CONFIRMED = "Confirmed"


# ---- settings (read as data from Jarz Chat Settings; never imported from jarz_pos) ---------


def read_settings() -> dict[str, Any]:
	"""The AI keys and models, read from ``Jarz Chat Settings``. Never raises; a missing doctype gives empty keys."""
	try:
		doc = frappe.get_cached_doc(SETTINGS_DOCTYPE)
	except Exception:
		return {}

	def password(field: str) -> str:
		try:
			return str(doc.get_password(field, raise_exception=False) or "").strip()
		except Exception:
			return ""

	def plain(field: str) -> str:
		try:
			return str(doc.get(field) or "").strip()
		except Exception:
			return ""

	model = plain("draft_model")
	return {
		"anthropic_api_key": password("anthropic_api_key"),
		"gemini_api_key": password("gemini_api_key"),
		"draft_model": model if model in ALLOWED_MODELS else DEFAULT_MODEL,
		"transcription_model": plain("transcription_model"),
	}


# ---- kinds ---------------------------------------------------------------------------------


def kinds_for(registry: Any) -> dict[str, bool]:
	"""Which kinds this person may use: a kind is on when EVERY endpoint it posts through accepts their role (or, for a kind
	with alternative operations such as ``piece_edit``, when every endpoint of ANY of its sets does; the operation drafted
	is re-gated on its own endpoint at confirm)."""

	def on(kind: str) -> bool:
		sets = (sc.KIND_ENDPOINTS[kind], *sc.KIND_ALTERNATIVES.get(kind, ()))
		return any(all(registry.allowed(ep) for ep in eps) for eps in sets)

	return {kind: on(kind) for kind in sc.KIND_ENDPOINTS}


def bootstrap(user: str, registry: Any, lang: str | None = None) -> dict[str, Any]:
	people = catalog.people()
	me = next((p for p in people if p.get("user") == user), None)
	kinds = kinds_for(registry)
	person = (me or {}).get("lang") or ""
	reply = lines.resolve(None, lang, person)
	today = catalog.today_str()
	return {
		"kinds": kinds,
		"shadow": not studio_settings.is_live(),
		"today": today,
		"lang": reply,
		"me": {"key": me["key"], "name": me["name"], "role": me["role"]} if me else None,
		"people": [{"key": p["key"], "name": p["name"]} for p in people],
		"flavours": [{"id": f["id"], "name": f["name"]} for f in catalog.flavours()] if (kinds.get("idea") or kinds.get("piece_new")) else [],
		"max_audio_seconds": sc.MAX_AUDIO_SECONDS,
		"max_photos": sc.MAX_PHOTOS,
		"configured": bool(read_settings().get("anthropic_api_key")),
		# phase 5: the spoken brief is deterministic (no model), ready whenever the person may ask for a briefing
		"brief_ready": bool(kinds.get("briefing")),
		"brief_week_ready": bool(kinds.get("briefing")) and date.fromisoformat(today).weekday() == 6,
		"second_confirm_kinds": list(sc.SECOND_CONFIRM_KINDS) if any(kinds.get(k) for k in sc.SECOND_CONFIRM_KINDS) else [],
		"nudges": nudges.pending(user, reply),
	}


# ---- input ---------------------------------------------------------------------------------


def decode(data: Any, limit: int, what: str, too_large: str | None = None) -> bytes:
	raw = str(data or "")
	if raw.startswith("data:") and "," in raw[:80]:
		raw = raw.split(",", 1)[1]
	try:
		content = base64.b64decode(raw, validate=False)
	except (binascii.Error, ValueError):
		raise StudioValidationError(f"The {what} could not be read.") from None
	if not content:
		raise StudioValidationError(f"The {what} is empty.")
	if len(content) > limit:
		raise StudioValidationError(too_large or f"The {what} is too large (max {limit // (1024 * 1024)} MB).")
	return content


def sniff_mime(content: bytes) -> str | None:
	if content[:3] == b"\xff\xd8\xff":
		return "image/jpeg"
	if content[:8] == b"\x89PNG\r\n\x1a\n":
		return "image/png"
	if content[:6] in (b"GIF87a", b"GIF89a"):
		return "image/gif"
	if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
		return "image/webp"
	return None


def image_block(content: bytes, mime: str) -> dict[str, Any]:
	return {"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(content).decode("ascii")}}


def photo_inputs(images: Any) -> list[str]:
	"""The base64 photos of one call (a list, or a JSON string of one; each a string or ``{"data": ...}``), at most 4."""
	if isinstance(images, str):
		try:
			images = json.loads(images) if images.strip() else None
		except ValueError:
			raise StudioValidationError("The photos are not valid.", field="images") from None
	found: list[str] = []
	if images:
		if not isinstance(images, (list, tuple)):
			raise StudioValidationError("The photos are not valid.", field="images")
		for entry in images:
			data = entry.get("data") if isinstance(entry, dict) else entry
			if not isinstance(data, str) or not data:
				raise StudioValidationError("The photos are not valid.", field="images")
			found.append(data)
	if len(found) > sc.MAX_PHOTOS:
		raise StudioValidationError(f"Up to {sc.MAX_PHOTOS} photos.", field="images")
	return found


def audio_ext(mime: Any) -> str:
	mime = str(mime or "").lower()
	for key, ext in (("wav", "wav"), ("webm", "webm"), ("ogg", "ogg"), ("mpeg", "mp3"), ("mp3", "mp3")):
		if key in mime:
			return ext
	return "m4a"


def attach(request: str, content: bytes, file_name: str) -> str | None:
	"""Keep an input (the voice note or a photo) as a private File on the request; returns its url."""
	doc = frappe.get_doc(
		{
			"doctype": "File",
			"is_private": 1,
			"content": content,
			"file_name": file_name,
			"attached_to_doctype": REQUEST,
			"attached_to_name": request,
		}
	)
	doc.insert(ignore_permissions=True)
	return getattr(doc, "file_url", None)


# ---- the model call ------------------------------------------------------------------------

MULTI_INPUT_GUIDANCE = (
	"The inputs are ONE message. Typically the voice note says WHAT to do and the typed text / photos hold the MATERIAL "
	"(a list, a link, a screenshot). Use every item of a typed or photographed list (one task per line, one shot per "
	"line). If voice and text conflict, the voice wins and say so in `note`."
)


def revision_text(revision: dict[str, Any]) -> str:
	parts = ["This message CORRECTS an open draft; output the complete corrected action (same kind), not a diff."]
	if revision.get("draft"):
		parts.append("Previous draft: " + json.dumps(revision["draft"], ensure_ascii=False, default=str)[:2500])
	if revision.get("ask_back"):
		parts.append(f"The assistant asked: {revision['ask_back']} (the message may be the answer)")
	return "\n".join(parts)


def user_prompt_text(
	text: str | None,
	kind: str | None,
	transcript: str | None,
	photos: int,
	personal: str = "",
	revision: dict[str, Any] | None = None,
	history: str | None = None,
) -> str:
	"""The user turn: who is asking, the typed words and/or the transcript fenced as data, the photo count."""
	parts = [personal] if personal else []
	if history:
		parts.append(history)
	if revision:
		parts.append(revision_text(revision))
	if kind:
		parts.append(f"Forced kind: {kind}")
	if photos == 1:
		parts.append("A photo is attached (read it fully).")
	elif photos > 1:
		parts.append(f"{photos} photos are attached (read them all, in order).")
	if sum(1 for present in (transcript, text, photos) if present) > 1:
		parts.append(MULTI_INPUT_GUIDANCE)
	if transcript:
		parts.append(f"Voice note transcript:\n<user_input>{transcript}</user_input>")
	if text:
		parts.append(f"Typed text:\n<user_input>{text}</user_input>")
	parts.append("Answer with the JSON object only.")
	return "\n\n".join(parts)


def parse_model_json(text: str) -> dict[str, Any]:
	"""The JSON object in the model's text block (tolerates a code fence)."""
	text = (text or "").strip()
	if text.startswith("```"):
		text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
	data = json.loads(text)
	if not isinstance(data, dict):
		raise ValueError("The model did not return a JSON object")
	return data


def call_claude(
	api_key: str,
	model: str,
	catalog_text: str,
	user_text: str,
	images: list[dict[str, Any]] | None,
	timeout: float = 45.0,
) -> dict[str, Any]:
	"""One structured-output call. Returns the parsed object plus latency and token counts.

	The system prompt and the catalog are two system blocks, the catalog marked for prompt caching; the photos go before
	the text in the user turn, so the cached blocks are untouched by them.
	"""
	import anthropic

	client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=1)
	blocks = [b for b in (images or []) if b]
	content: str | list[dict[str, Any]] = [*blocks, {"type": "text", "text": user_text}] if blocks else user_text
	started = time.monotonic()
	resp = client.messages.create(
		model=model,
		max_tokens=sc.MAX_TOKENS,
		system=[
			{"type": "text", "text": sc.SYSTEM_PROMPT},
			{"type": "text", "text": catalog_text, "cache_control": {"type": "ephemeral"}},
		],
		messages=[{"role": "user", "content": content}],
		extra_body={
			"output_config": {
				"effort": "medium" if blocks else "low",
				"format": {"type": "json_schema", "schema": sc.ASSISTANT_SCHEMA},
			}
		},
	)
	latency = int((time.monotonic() - started) * 1000)
	texts = [b.text for b in resp.content if getattr(b, "type", None) == "text" and getattr(b, "text", None)]
	if not texts:
		reason = " (it ran out of tokens)" if getattr(resp, "stop_reason", None) == "max_tokens" else ""
		raise ValueError("The model returned no answer" + reason)
	usage = getattr(resp, "usage", None)
	return {
		"data": parse_model_json(texts[-1]),
		"latency_ms": latency,
		"input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
		"output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
	}


# ---- requests ------------------------------------------------------------------------------


def loads(value: Any) -> dict[str, Any]:
	if isinstance(value, dict):
		return value
	try:
		data = json.loads(value) if value else {}
	except (TypeError, ValueError):
		return {}
	return data if isinstance(data, dict) else {}


def loads_any(value: Any) -> Any:
	if isinstance(value, (dict, list)):
		return value
	try:
		return json.loads(value) if value else None
	except (TypeError, ValueError):
		return None


def dumps(value: Any) -> str:
	return json.dumps(value, ensure_ascii=False, default=str)


def load_request(name: Any, user: str, lock: bool = False) -> Any:
	"""The caller's OWN request, else "not found" (a stranger's id is never confirmed or leaked, a System Manager's neither)."""
	name = str(name or "").strip()
	if not name:
		raise StudioNotFoundError("Request not found.")
	try:
		# ``for_update`` reads the row fresh and takes the row lock: a second simultaneous tap waits here, then sees the
		# first one's status (Posting / Confirmed) instead of a stale copy. A lock error is raised, never swallowed.
		doc = frappe.get_doc(REQUEST, name, for_update=True) if lock else frappe.get_doc(REQUEST, name)
	except frappe.DoesNotExistError:
		raise StudioNotFoundError("Request not found.") from None
	if doc.get("user") != user:
		raise StudioNotFoundError("Request not found.")
	return doc


def is_answered(out: dict[str, Any]) -> bool:
	return out["kind"] in sc.ANSWER_KINDS or out["draft"] is None


def stored_draft(out: dict[str, Any]) -> str:
	return dumps(out["draft"] if out["draft"] is not None else out["rows"])


def view_meta(out: dict[str, Any], images: int = 0) -> str:
	"""What ``get_request`` needs to rebuild the interpret response, and what a follow-up revises."""
	return dumps(
		{
			"warnings": out["warnings"],
			"say": out.get("say"),
			"ask_back": out.get("ask_back"),
			"tools": out.get("tools"),
			"images": images,
			"lang": out.get("lang") or lines.current(),
		}
	)


def conversation_fields(doc: Any) -> dict[str, Any]:
	created = doc.get("creation")
	if hasattr(created, "strftime"):
		created = created.strftime("%Y-%m-%d %H:%M:%S")
	meta = loads(doc.get("view_json"))
	count = int(meta.get("images") or (1 if doc.get("image_file") else 0))
	return {
		"thread": doc.get("thread") or doc.get("name"),
		"created_at": str(created)[:19] if created else None,
		"input_text": doc.get("input_text") or None,
		"has_image": count > 0,
		"image_count": count,
	}


def request_view(doc: Any) -> dict[str, Any]:
	"""A stored request in the shape ``interpret`` returns an action in (also ``get_request`` and the thread)."""
	view = loads(doc.get("view_json"))
	stored = loads_any(doc.get("draft_json"))
	status, kind = doc.get("status"), doc.get("kind")
	answered = status == "Answered" or kind in sc.ANSWER_KINDS
	draft = None if answered else (stored if isinstance(stored, dict) else None)
	if status == CONFIRMED:
		final = loads(doc.get("final_json")).get("draft")
		draft = final if isinstance(final, dict) else draft
	out: dict[str, Any] = {
		"request": doc.get("name"),
		"kind": kind,
		"status": status,
		"transcript": doc.get("transcript") or None,
		"answer": doc.get("answer"),
		"warnings": view.get("warnings") or [],
		"draft": draft,
		"rows": stored if answered and isinstance(stored, list) else None,
		"say": view.get("say") or (doc.get("answer") if answered else None),
		"ask_back": view.get("ask_back") if status in ("Draft", "Failed") else None,
		"tools": view.get("tools"),
		"batch": doc.get("batch") or doc.get("name"),
		"more": [],
		"lang": view.get("lang") or lines.DEFAULT,
		**conversation_fields(doc),
	}
	if status == CONFIRMED:
		out["result_doctype"] = doc.get("result_doctype")
		out["result_name"] = doc.get("result_name")
	if status == "Failed":
		out["error"] = doc.get("error")
	posted = [d for d in (loads(doc.get("final_json")).get("done") or []) if isinstance(d, dict)]
	if posted and status != CONFIRMED:
		# steps that already went through: the app shows them as done and read-only; they cannot be edited or discarded
		out["posted"] = [{"endpoint": d.get("endpoint"), "id": d.get("id"), "label": d.get("label")} for d in posted]
	return out


def get_request(user: str, request: str) -> dict[str, Any]:
	return request_view(load_request(request, user))


def get_thread(user: str, thread: str) -> dict[str, Any]:
	names = threads.thread_names(user, thread)
	return {"thread": threads.require_conversation(user, thread), "turns": [request_view(frappe.get_doc(REQUEST, n)) for n in names]}


# ---- interpret -----------------------------------------------------------------------------


def _secrets() -> list[str]:
	cfg = read_settings()
	return [cfg.get("anthropic_api_key") or "", cfg.get("gemini_api_key") or ""]


def _redact(text: Any) -> str:
	"""Error text with API keys cut out, before it is stored, logged or returned."""
	return transcribe.redact(text, *_secrets())


def _fail(doc: Any, message: str, user_message: str | None = None) -> None:
	doc.status = "Failed"
	doc.error = _redact(message)[:1000]
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	raise StudioValidationError(user_message or message)


def _soft_fail(doc: Any, message: str, user_message: str | None = None) -> None:
	"""A failed follow-up leaves the draft exactly as it was: only the caller is told."""
	frappe.log_error(title="studio assistant: follow-up failed", message=_redact(f"{doc.get('name')} {message}")[:500])
	raise StudioValidationError(user_message or message)


def action_view(doc: Any, out: dict[str, Any]) -> dict[str, Any]:
	"""One action as ``interpret`` returns it."""
	return {
		"request": doc.get("name"),
		"kind": out["kind"],
		"status": doc.get("status"),
		"transcript": doc.get("transcript") or None,
		"answer": out["answer"],
		"warnings": out["warnings"],
		"draft": out["draft"],
		"rows": out["rows"],
		"say": out.get("say"),
		"ask_back": out.get("ask_back"),
		"tools": out.get("tools"),
		"batch": doc.get("batch") or doc.get("name"),
		"more": [],
		"lang": out.get("lang") or lines.current(),
		**conversation_fields(doc),
	}


def _answer_outputs(
	outs: list[dict[str, Any]],
	registry: Any,
	ctx: dict[str, Any],
	settings: dict[str, Any],
	model: str,
	user: str,
	history: str | None,
	deadline: float | None = None,
) -> None:
	"""Fill ``ask`` and ``briefing`` outputs (read-only; one failing answer never fails the note)."""
	for out in outs:
		if out["kind"] in ("ask", "study"):
			question = out.pop("ask_question", None)
			if not question:
				res = ask_mod.failed(T("ask_empty_question"))
			else:
				try:
					res = ask_mod.answer(registry, ctx, question, settings.get("anthropic_api_key") or "", model, history, None if deadline is None else deadline - time.monotonic(), out["kind"] == "study")
				except Exception as exc:
					frappe.log_error(title="studio assistant: ask failed", message=_redact(f"{type(exc).__name__}: {exc}")[:500])
					res = ask_mod.failed()
			out.update(
				answer=res["answer"],
				say=res["say"],
				rows=res["rows"],
				tools=res["tools"],
				tokens=(res.get("input_tokens", 0), res.get("output_tokens", 0)),
			)
		elif out["kind"] == "briefing":
			brief = briefing_mod.build(registry, ctx["today"], (ctx.get("me") or {}).get("key"), ctx.get("lang"))
			text, rows = briefing_mod.as_answer(brief)
			out.update(answer=text, say=brief["say"], rows=rows)


INTERPRET_BUDGET_SECONDS = 100.0


def interpret(
	user: str,
	registry: Any,
	text: str | None = None,
	audio_data: str | None = None,
	audio_mime: str | None = None,
	images: Any = None,
	kind: str | None = None,
	thread: str | None = None,
	follow_up_of: str | None = None,
	lang: str | None = None,
) -> dict[str, Any]:
	"""``_interpret`` with a safety net: whatever goes wrong after the row exists, a new request ends Failed, never a
	half-filled Draft (a lost lock, a save that raised, a worker error)."""
	holder: dict[str, Any] = {}
	try:
		return _interpret(holder, user, registry, text, audio_data, audio_mime, images, kind, thread, follow_up_of, lang)
	except Exception as exc:
		name = holder.get("name")
		if name:
			try:
				frappe.db.rollback()
				row = frappe.get_doc(REQUEST, name)
				if row.get("status") == "Draft":
					row.status = "Failed"
					row.error = _redact(f"{type(exc).__name__}: {exc}")[:1000]
					row.save(ignore_permissions=True)
					frappe.db.commit()
			except Exception:
				pass
		raise


def _interpret(
	holder: dict[str, Any],
	user: str,
	registry: Any,
	text: str | None = None,
	audio_data: str | None = None,
	audio_mime: str | None = None,
	images: Any = None,
	kind: str | None = None,
	thread: str | None = None,
	follow_up_of: str | None = None,
	lang: str | None = None,
) -> dict[str, Any]:
	"""Turn one input into a draft (or an answer). Creates the request row first and fills it as it goes.

	``follow_up_of`` (an open Draft / Failed request of this person) revises THAT request: the answer to its ask-back
	question or a spoken edit. ``thread`` continues one of the caller's own conversations; without it (and without
	``follow_up_of``) the first request created becomes a new conversation.
	"""
	t_start = time.monotonic()
	text = (text or "").strip()[: sc.MAX_TEXT_CHARS] or None
	person_lang = catalog.person_lang(user)
	lang = lines.norm(lang)
	reply = lines.use(lines.resolve(text, lang, person_lang))  # typed words decide now; a voice note decides once it is read
	photo_data = photo_inputs(images)
	if not (text or audio_data or photo_data):
		raise StudioValidationError(T("e_empty_input"))
	if kind and kind not in (*sc.ACTION_KINDS, *sc.QUESTION_KINDS):
		raise StudioValidationError(T("e_unknown_kind"), field="kind")
	allowed = kinds_for(registry)
	if not any(allowed.values()):
		raise StudioNotPermittedError(T("e_not_available"))
	if kind and not allowed.get(kind):
		raise StudioNotPermittedError(T("e_not_allowed_fn"))
	prior = None
	conversation: str | None = None
	if follow_up_of:
		prior = load_request(follow_up_of, user)
		if prior.get("status") not in ("Draft", "Failed") or prior.get("kind") not in sc.ACTION_KINDS:
			raise StudioValidationError(T("e_only_open_draft"), field="follow_up_of")
		if photo_data:
			raise StudioValidationError(T("e_correction_typed"), field="images")
		kind = prior.get("kind")
		if not allowed.get(kind):  # a correction is re-gated by the draft's own kind, with a plain refusal
			raise StudioNotPermittedError(T("e_not_allowed_fn"))
		if not text and not lang:  # a spoken correction keeps the language of the draft it corrects
			reply = lines.use(lines.norm(loads(prior.get("view_json")).get("lang")) or reply)
		conversation = prior.get("thread") or prior.get("name")
	elif thread:
		conversation = threads.require_conversation(user, thread)
	audio = decode(audio_data, sc.MAX_AUDIO_BYTES, "voice note") if audio_data else None
	photos: list[tuple[bytes, str]] = []
	total = 0
	for raw_photo in photo_data:
		picture = decode(raw_photo, sc.MAX_IMAGE_BYTES, "photo", T("e_photo_big"))
		total += len(picture)
		if total > sc.MAX_PHOTO_TOTAL_BYTES:
			raise StudioValidationError(T("e_photos_big"), field="images")
		mime = sniff_mime(picture)
		if not mime:
			raise StudioValidationError(T("e_photo_type"), field="images")
		photos.append((picture, mime))

	settings = read_settings()
	api_key, model = settings.get("anthropic_api_key"), settings.get("draft_model") or DEFAULT_MODEL
	if not api_key:
		raise StudioValidationError(T("e_not_configured"))

	# Transcription is pure HTTP: start it now and read the catalog meanwhile.
	transcribing = transcribe.Transcription(settings, audio, audio_mime, f"voice.{audio_ext(audio_mime)}") if audio else None
	ctx = catalog.load(user)

	if prior:
		doc, fail = prior, _soft_fail
	else:
		doc = frappe.get_doc(
			{
				"doctype": REQUEST,
				"user": user,
				"status": "Draft",
				"kind": kind or "unsupported",
				"input_text": text,
				"model": model,
				"thread": conversation,
			}
		)
		doc.insert(ignore_permissions=True)
		frappe.db.commit()
		holder["name"] = doc.get("name")
		fail = _fail
	if not conversation:
		conversation = doc.get("name")
		doc.thread = conversation
	# What was said earlier in this conversation (own requests only); the request being made is never its own context.
	history_block = threads.conversation_block(user, conversation, doc.get("name"))
	history = threads.history_for_model(history_block) if history_block else None
	started = time.monotonic()

	try:
		if audio:
			url = attach(doc.get("name"), audio, f"{doc.get('name')}{'-edit' if prior else ''}.{audio_ext(audio_mime)}")
			if not prior:
				doc.audio_file = url
		for number, (picture, mime) in enumerate(photos, start=1):
			url = attach(doc.get("name"), picture, f"{doc.get('name')}{'' if number == 1 else f'-{number}'}.{mime.split('/')[1]}")
			if number == 1:
				doc.image_file = url
		if not prior:
			doc.save(ignore_permissions=True)
		frappe.db.commit()  # the row and its files are durable before any model or tool call (a refused read rolls back)
	except Exception as exc:
		frappe.log_error(title="studio assistant: attaching input failed", message=f"{doc.get('name')} {type(exc).__name__}")
		fail(doc, f"Saving the input failed: {type(exc).__name__}", T("e_save_failed"))

	transcript = None
	if transcribing is not None:
		try:
			transcript, used = transcribing.result()
			if not prior:
				doc.transcription_model = used
		except Exception as exc:
			fail(
				doc,
				f"Transcription failed: {type(exc).__name__}: {_redact(exc)[:300]}",
				T("e_transcribe_failed"),
			)
		if not prior:
			doc.transcript = (transcript or "")[:1000]
		if not (transcript or "").strip() and not (text or photos):
			fail(doc, "Empty transcript", T("e_silent"))
	ctx["input_text"] = " ".join(x for x in (transcript, text) if x) or None
	if not prior or text or transcript:  # the words decide the language (a voice note only now, once it is read)
		prior_lang = loads(prior.get("view_json")).get("lang") if prior else None  # a typed correction keeps the draft's language
		reply = lines.use(lines.resolve(ctx["input_text"], lang, prior_lang or person_lang, keep=prior_lang))
	ctx["lang"] = reply

	revision = None
	if prior:
		stored = loads_any(prior.get("draft_json"))
		revision = {"draft": stored if isinstance(stored, dict) else None, "ask_back": loads(prior.get("view_json")).get("ask_back")}
	result = {"data": {}, "input_tokens": 0, "output_tokens": 0}
	try:
		if kind in ("ask", "study") and not prior:
			# a forced question needs no classifying call: straight to the tool loop
			outs = [{**drafts._out(kind, None, [], [], {}), "ask_question": ctx["input_text"]}]
		else:
			left = INTERPRET_BUDGET_SECONDS - (time.monotonic() - t_start)
			if left < 12:
				raise TimeoutError("not enough time left to read this")
			result = call_claude(
				api_key,
				model,
				catalog.shared_text(ctx),
				user_prompt_text(text, kind, transcript, len(photos), catalog.personal_text(ctx), revision, history),
				[image_block(pic, mime) for pic, mime in photos] or None,
				timeout=max(8.0, min(45.0, (left - 5) / 2)),
			)
			outs = drafts.postprocess_all(result["data"], ctx, allowed, kind, bool(photos))
			creative.fill(outs, ctx, registry, api_key, model, t_start + INTERPRET_BUDGET_SECONDS)
		_answer_outputs(outs, registry, ctx, settings, model, user, history, t_start + INTERPRET_BUDGET_SECONDS)
	except Exception as exc:
		frappe.log_error(title="studio assistant: model call failed", message=_redact(f"{doc.get('name')} {type(exc).__name__}: {str(exc)[:500]}"))
		fail(doc, f"{type(exc).__name__}: {_redact(exc)[:500]}", T("e_could_not_read"))

	was_failed = False
	if prior:
		# A correction never creates requests: its first action replaces the draft of the SAME request.
		outs = outs[:1]
		doc = load_request(follow_up_of, user, lock=True)
		if doc.get("status") not in ("Draft", "Failed") or doc.get("kind") not in sc.ACTION_KINDS:
			raise StudioValidationError(T("e_only_open_draft"), field="follow_up_of")
		was_failed = doc.get("status") == "Failed"
		doc.transcript = f"{doc.get('transcript') or doc.get('input_text') or ''}\n{transcript or text or ''}".strip()[:2000]
	for o in outs:
		o["lang"] = reply
	out = outs[0]
	doc.kind = out["kind"]
	doc.status = "Answered" if is_answered(out) else ("Failed" if was_failed else "Draft")
	doc.answer = out["answer"]
	doc.draft_json = stored_draft(out)
	doc.view_json = view_meta(out, len(photos))
	doc.latency_ms = int((time.monotonic() - started) * 1000)
	doc.input_tokens = result["input_tokens"] + sum(o["tokens"][0] for o in outs)
	doc.output_tokens = result["output_tokens"] + sum(o["tokens"][1] for o in outs)
	if not doc.get("transcript") and out.get("transcript_note"):
		doc.transcript = out["transcript_note"][:1000]
	if not prior:
		doc.batch = doc.get("name")
	doc.save(ignore_permissions=True)
	more_docs = []
	for extra in outs[1:]:  # one request per action; they share the transcript and point at the first one through batch
		more = frappe.get_doc(
			{
				"doctype": REQUEST,
				"user": user,
				"status": "Answered" if is_answered(extra) else "Draft",
				"kind": extra["kind"],
				"input_text": text,
				"transcript": doc.get("transcript"),
				"answer": extra["answer"],
				"draft_json": stored_draft(extra),
				"view_json": view_meta(extra, len(photos)),
				"model": model,
				"transcription_model": doc.get("transcription_model"),
				"batch": doc.get("name"),
				"thread": conversation,
			}
		)
		more.insert(ignore_permissions=True)
		more_docs.append(more)
	frappe.db.commit()
	return {**action_view(doc, out), "more": [action_view(d, o) for d, o in zip(more_docs, outs[1:], strict=True)]}


# ---- confirm / discard ---------------------------------------------------------------------


def _posting_is_live(doc: Any) -> bool:
	"""True while another confirm of this request is plausibly still running (it marked the row Posting under 2 minutes ago)."""
	try:
		age = (frappe.utils.now_datetime() - frappe.utils.get_datetime(doc.get("modified"))).total_seconds()
	except Exception:
		return False
	return 0 <= age < POSTING_LIVE_SECONDS


def _load_draft(draft: Any) -> dict[str, Any]:
	if isinstance(draft, str):
		try:
			draft = json.loads(draft)
		except ValueError:
			raise StudioValidationError(T("draft_bad"), field="draft") from None
	if not isinstance(draft, dict):
		raise StudioValidationError(T("draft_bad"), field="draft")
	return {k: v for k, v in draft.items() if not str(k).startswith("_")}


def _failed(doc: Any, data: dict[str, Any], done: list[dict[str, Any]], error: dict[str, Any]) -> dict[str, Any]:
	"""The endpoint refused: keep the (edited) draft and the steps that went through, store the envelope's message."""
	message = str(error.get("message") or error.get("code") or T("e_refused"))
	if error.get("code") == "STALE":  # the version / piece / post changed after the card was made: say it plainly
		message = T("stale")
	if doc.get("kind") in sc.SECOND_CONFIRM_KINDS:  # the re-rendered card asks for both taps again
		data = {**data, "confirmed_twice": False}
	doc.status = "Failed"
	doc.error = message[:1000]
	doc.draft_json = dumps(data)
	doc.final_json = dumps({"draft": data, "done": done, "error": {"code": error.get("code"), "field": error.get("field"), "message": message}})
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	view = request_view(doc)
	view["error_code"] = error.get("code")
	view["error_field"] = error.get("field")
	return view


def confirm(user: str, request: str, draft: Any, registry: Any) -> dict[str, Any]:
	"""Post the (edited) draft through the existing endpoint(s) as ``user``; never twice."""
	doc = load_request(request, user, lock=True)
	lang = lines.use(loads(doc.get("view_json")).get("lang") or catalog.person_lang(user))
	if doc.get("status") == CONFIRMED:
		return request_view(doc)
	if doc.get("status") == "Discarded":
		raise StudioValidationError(T("e_discarded"))
	kind = doc.get("kind")
	if kind not in sc.ACTION_KINDS:
		raise StudioValidationError(T("e_nothing_to_confirm"))
	if not kinds_for(registry).get(kind):
		raise StudioNotPermittedError(T("e_not_allowed"))
	if doc.get("status") == "Posting" and _posting_is_live(doc):
		raise StudioValidationError(T("e_posting_now_wait"))
	data = _load_draft(draft)
	try:
		steps = drafts.plan(kind, data, lang, registry.allowed)
	except drafts.DraftInvalid as exc:
		if exc.permission:
			raise StudioNotPermittedError(str(exc)) from None
		raise StudioValidationError(str(exc), field=exc.field) from None
	earlier = loads(doc.get("final_json")).get("done")
	done: list[dict[str, Any]] = [d for d in earlier if isinstance(d, dict)] if isinstance(earlier, list) else []

	name = doc.get("name")
	seen: dict[str, int] = {}
	for st in steps:  # a step is known by what it posts, not by its place in the list
		key = dumps({"e": st["endpoint"], "k": st["kwargs"], "n": 0})
		seen[key] = seen.get(key, 0) + 1
		st["sig"] = hashlib.sha1(f"{key}#{seen[key]}".encode()).hexdigest()
	posted = {d["sig"]: d for d in done if d.get("sig")}
	lost = [d.get("label") or d.get("endpoint") for d in done if d.get("sig") not in {s_["sig"] for s_ in steps}]
	if lost:
		raise StudioValidationError(T("e_already_posted_steps", steps=", ".join(str(x) for x in lost)), field="draft")
	by_index: dict[int, dict[str, Any]] = {}

	# Mark Posting (committed) first: a failed endpoint rolls back whatever is uncommitted, and a second tap is refused.
	doc.status = "Posting"
	doc.error = None
	doc.draft_json = dumps(data)
	doc.final_json = dumps({"draft": data, "done": done})
	doc.save(ignore_permissions=True)
	frappe.db.commit()

	for i, st in enumerate(steps):
		hit = posted.get(st["sig"])
		if hit:
			by_index[i] = hit  # went through on an earlier attempt: never repeated, never forgotten
			continue
		kwargs = dict(st["kwargs"])
		for arg, index in st["bind"].items():
			kwargs[arg] = by_index[index]["id"]
		request_id = name if len(steps) == 1 else f"{name}.{st['sig'][:10]}"
		result, error = registry.call(st["endpoint"], request_id=request_id, **kwargs)
		if error:
			return _failed(doc, data, done, error)
		frappe.db.commit()  # the endpoint's writes are durable before its idempotency record can be replayed
		entry = {"endpoint": st["endpoint"], "id": drafts.result_id(result), "label": st["label"][:80], "sig": st["sig"]}
		done.append(entry)
		posted[st["sig"]] = entry
		by_index[i] = entry
		doc.final_json = dumps({"draft": data, "done": done})
		doc.save(ignore_permissions=True)
		frappe.db.commit()

	first = done[0].get("id") if done else None  # a comment's id is its version; a shoot's the shoot, not a shot
	doc.status = CONFIRMED
	doc.error = None
	doc.result_doctype = sc.RESULT_DOCTYPE.get(kind)
	doc.result_name = first
	doc.final_json = dumps({"draft": data, "done": done})
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	return request_view(doc)


def discard(user: str, request: str) -> dict[str, Any]:
	doc = load_request(request, user, lock=True)
	lines.use(loads(doc.get("view_json")).get("lang") or catalog.person_lang(user))
	if doc.get("status") == CONFIRMED:
		raise StudioValidationError(T("e_already_posted"))
	if doc.get("status") == "Posting" and _posting_is_live(doc):
		raise StudioValidationError(T("e_posting_now"))
	posted = [d for d in (loads(doc.get("final_json")).get("done") or []) if isinstance(d, dict)]
	if posted:
		raise StudioValidationError(T("e_discard_partial", steps=", ".join(str(d.get("label") or d.get("endpoint")) for d in posted)))
	doc.status = "Discarded"
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	return request_view(doc)


def run_briefing(user: str, registry: Any, day: str | None = None, lang: str | None = None, kind: str | None = None) -> dict[str, Any]:
	"""The briefing as sections plus the same answer/rows shape (no request row, no model). ``kind`` is ``day`` (the
	morning brief, the default) or ``week`` (the Sunday review); ``lang`` is the reply language when the person has none."""
	me = next((p for p in catalog.people() if p.get("user") == user), None)
	reply = lines.use(lines.resolve(None, lang, (me or {}).get("lang")))
	kind = str(kind or "day").strip().lower()
	if kind not in briefing_mod.KINDS:
		raise StudioValidationError(T("e_briefing_kind"), field="kind")
	today = day or catalog.today_str()
	try:
		date.fromisoformat(str(today)[:10])
	except ValueError:
		raise StudioValidationError(T("e_briefing_date"), field="date") from None
	today = str(today)[:10]
	brief = briefing_mod.build(registry, today, me["key"] if me else None, reply, kind)
	text, rows = briefing_mod.as_answer(brief)
	return {**brief, "kind": "briefing", "briefing_kind": kind, "answer": text, "rows": rows}
