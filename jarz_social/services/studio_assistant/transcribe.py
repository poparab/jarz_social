"""Voice notes to text for the Studio assistant (Gemini only).

A copy of the hedged race that the POS assistant uses (``jarz_pos`` is never imported: domain isolation). The key and the
model come from ``Jarz Chat Settings`` (read as data by ``core.read_settings``); this module is handed a plain dict.

Everything that needs frappe happens on the request thread in :func:`prepare_gemini`; :func:`run_gemini_chain` and
the race behind it touch no frappe state, so a plain thread may run them while the request loads the catalog.
Log lines for answers with no text are collected in ``problems`` and written by :func:`log_problems` on the request
thread. An API key is never logged: :func:`redact` cuts key shapes and the live keys.
"""

from __future__ import annotations

import base64
import queue
import re
import threading
import time
from collections.abc import Iterable
from typing import Any
from urllib.parse import quote

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_DEFAULT_MODEL = "gemini-4-hydrogen"
#: Tried in order after the configured model fails.
GEMINI_FALLBACK_MODELS = (
	"gemini-4-hydrogen",
	"gemini-3.8-flash",
	"gemini-3.5-transcribe",
	"gemini-3.5-flash-lite",
)
GEMINI_TIMEOUT_SECONDS = 15
#: When the model in front has not answered after this long, the next one starts in parallel.
GEMINI_HEDGE_SECONDS = 7.0
#: When a later model answers first, an earlier (preferred) one still running gets this long to answer too.
GEMINI_PREFER_GRACE_SECONDS = 2.0
GEMINI_BUDGET_SECONDS = 35.0
GEMINI_LAST_RESORT_RESERVE_SECONDS = 8.0
GEMINI_MIN_TEXT_CHARS = 2
#: Models that changed the meaning of amounts in 5 of 14 notes: only after the others failed.
GEMINI_LAST_RESORT_MODELS = ("gemini-3.5-transcribe", "gemini-3.5-flash-lite")
#: Inline audio rides in the JSON body, which Gemini caps at 20 MB; base64 adds a third.
GEMINI_MAX_AUDIO_BYTES = 14 * 1024 * 1024
#: Thinking counts against this; 1024 left the Gemini 4 models with empty text.
GEMINI_MAX_OUTPUT_TOKENS = 4096
MAX_TRANSCRIPT_CHARS = 4000

_GEMINI_MIME = {
	"audio/ogg": "audio/ogg",
	"audio/opus": "audio/ogg",
	"application/ogg": "audio/ogg",
	"audio/mpeg": "audio/mp3",
	"audio/mp3": "audio/mp3",
	"audio/mp4": "audio/mp4",
	"audio/x-m4a": "audio/mp4",
	"audio/m4a": "audio/mp4",
	"video/mp4": "audio/mp4",
	"audio/aac": "audio/aac",
	"audio/x-aac": "audio/aac",
	"audio/wav": "audio/wav",
	"audio/x-wav": "audio/wav",
	"audio/wave": "audio/wav",
	"audio/flac": "audio/flac",
	"audio/x-flac": "audio/flac",
	"audio/webm": "audio/webm",
}
_GEMINI_EXTENSION_MIME = {
	"ogg": "audio/ogg",
	"opus": "audio/ogg",
	"oga": "audio/ogg",
	"mp3": "audio/mp3",
	"mpeg": "audio/mp3",
	"mpga": "audio/mp3",
	"m4a": "audio/mp4",
	"mp4": "audio/mp4",
	"aac": "audio/aac",
	"wav": "audio/wav",
	"flac": "audio/flac",
	"webm": "audio/webm",
}
#: Worker threads must not touch frappe: ``_post_gemini`` puts what it would log here instead.
_THREAD = threading.local()

STUDIO_INSTRUCTION = (
	"This is a short voice note from a member of a small Egyptian dessert brand's social media team, in Egyptian Arabic "
	"or in English or a mix of the two, about content: reel and post ideas, tasks for the team, plans and posts on the "
	"calendar, photo or video shoots and their shot lists, comments on a cut, decisions, captions and scripts, reference "
	"links, and questions about what is due, what is posting, or how a post did. Write exactly what was said, verbatim, "
	"in the language it was said in and its own script: Arabic script for Arabic, Latin letters for English and for "
	"English words inside Arabic. Do not translate, summarise or add commentary. Write every number, date, time and "
	"quantity as Western digits (3, 10:30), never as words. Keep names of people, flavours and pieces as spoken. "
	"Output only the transcript. If there is no speech, output nothing."
)

_KEY_LIKE = re.compile(r"sk-[A-Za-z0-9_\-\*\.]+")
_GOOGLE_KEY_LIKE = re.compile(r"AIza[A-Za-z0-9_\-]{8,}")


# ---- pure ----------------------------------------------------------------------------------


def redact(text: Any, *secrets: Any) -> str:
	"""*text* with anything that looks like an API key removed."""
	out = str(text or "")
	for secret in secrets:
		value = str(secret or "").strip()
		if len(value) >= 8:
			out = out.replace(value, "[key]")
	out = _KEY_LIKE.sub("sk-...", out)
	return _GOOGLE_KEY_LIKE.sub("AIza...", out)


def gemini_model_chain(settings: dict[str, Any]) -> list[str]:
	"""Gemini models to try, in order: the configured one, then the fallbacks, no repeats."""
	chain: list[str] = []
	for name in (str(settings.get("transcription_model") or "").strip(), *GEMINI_FALLBACK_MODELS):
		name = name[len("models/") :] if name.startswith("models/") else name
		if name and name not in chain:
			chain.append(name)
	return chain


def gemini_mime(mime: Any, file_name: Any = None) -> str | None:
	"""The audio mime type to send Gemini, or ``None`` when it takes none like this."""
	clean = str(mime or "").split(";")[0].strip().lower()
	if clean in _GEMINI_MIME:
		return _GEMINI_MIME[clean]
	name = str(file_name or "")
	ext = name.rsplit(".", 1)[-1].strip().lower() if "." in name else ""
	return _GEMINI_EXTENSION_MIME.get(ext)


def build_gemini_request(model: str, mime: str, content: bytes, instruction: str) -> tuple[str, dict[str, Any]]:
	"""The URL and JSON body of the Gemini call. The key is in neither; it is a header."""
	name = str(model or "").strip()
	name = name[len("models/") :] if name.startswith("models/") else name
	url = GEMINI_URL.format(model=quote(name or GEMINI_DEFAULT_MODEL, safe=""))
	body = {
		"contents": [
			{
				"role": "user",
				"parts": [
					{"text": instruction},
					{"inline_data": {"mime_type": mime, "data": base64.b64encode(content).decode("ascii")}},
				],
			}
		],
		"generationConfig": {"temperature": 0, "maxOutputTokens": GEMINI_MAX_OUTPUT_TOKENS},
	}
	return url, body


def parse_gemini_response(data: Any) -> tuple[str, str | None]:
	"""``(text, problem)`` from a Gemini answer (thought parts left out)."""
	if not isinstance(data, dict):
		return "", "response is not a JSON object"
	candidates = data.get("candidates") or []
	candidate = candidates[0] if candidates and isinstance(candidates[0], dict) else None
	if candidate is None:
		feedback = data.get("promptFeedback")
		block = feedback.get("blockReason") if isinstance(feedback, dict) else None
		return "", f"blocked: {block}" if block else "no candidates"
	content = candidate.get("content") if isinstance(candidate.get("content"), dict) else {}
	parts = content.get("parts") or []
	text = "".join(
		str(part.get("text") or "") for part in parts if isinstance(part, dict) and not part.get("thought")
	)
	if text.strip():
		return text, None
	finish = str(candidate.get("finishReason") or "")
	if finish and finish not in ("STOP", "MAX_TOKENS"):
		return "", f"blocked: {finish}"
	return "", None


def clean_transcript(text: Any) -> str:
	"""One tidy block of text from the API's answer."""
	body = "\n".join(" ".join(line.split()) for line in str(text or "").strip().splitlines())
	return body.strip()[:MAX_TRANSCRIPT_CHARS]


# ---- network -------------------------------------------------------------------------------


def _post_gemini(api_key: str, model: str, mime: str, content: bytes, instruction: str) -> str:
	"""One Gemini ``generateContent`` call. Returns the transcript text; raises on any failure."""
	import requests

	url, body = build_gemini_request(model, mime, content, instruction)
	resp = requests.post(
		url,
		headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
		json=body,
		timeout=GEMINI_TIMEOUT_SECONDS,
	)
	if resp.status_code != 200:
		detail = ""
		try:
			err = (resp.json() or {}).get("error") or {}
			detail = f" {err.get('status') or ''} {str(err.get('message') or '')[:160]}"
		except Exception:
			pass
		raise RuntimeError(f"Gemini returned HTTP {resp.status_code}{redact(detail, api_key)}")
	text, problem = parse_gemini_response(resp.json())
	if problem:
		line = redact(f"Gemini {problem}", api_key)
		sink = getattr(_THREAD, "sink", None)
		if sink is not None:
			sink.append(line)
	return text


def _gemini_worker(out: queue.Queue, idx: int, model: str, api_key: str, *call: Any) -> None:
	"""Thread body of one race entry. Touches no frappe state; reports through *out*."""
	sink: list[str] = []
	_THREAD.sink = sink
	try:
		text = _post_gemini(api_key, model, *call)
		if len(str(text or "").strip()) < GEMINI_MIN_TEXT_CHARS:
			raise RuntimeError("empty answer")
		out.put((idx, str(text), None, sink))
	except Exception as exc:
		out.put((idx, "", f"{type(exc).__name__} {redact(str(exc), api_key)[:120]}", sink))


def gemini_race(
	api_key: str,
	models: Iterable[str],
	mime: str,
	content: bytes,
	instruction: str,
	problems: list[str],
) -> tuple[str, str]:
	"""Hedged race over the models. Returns ``(text, model)``; raises when every model fails.

	* The first model starts at once. When it fails (503, 429, 5xx, empty text) the next starts at once; when it is
	  merely slow, the next starts in parallel after :data:`GEMINI_HEDGE_SECONDS`.
	* The first good answer wins, except that an earlier (preferred) model still running gets
	  :data:`GEMINI_PREFER_GRACE_SECONDS` to answer too, and then wins.
	* :data:`GEMINI_LAST_RESORT_MODELS` are used only after every other model failed (or the budget is nearly spent);
	  the first of them also starts as a standby one hedge after the last preferred model started. Its answer is never
	  taken in place of a preferred answer. Everything stops at :data:`GEMINI_BUDGET_SECONDS`.
	* Each call is a daemon thread; the error text names every model tried, never the key.
	"""
	names = list(models)
	if not names:
		raise RuntimeError("no Gemini model to try")
	order = [m for m in names if m not in GEMINI_LAST_RESORT_MODELS] + [
		m for m in names if m in GEMINI_LAST_RESORT_MODELS
	]
	n_race = sum(1 for m in names if m not in GEMINI_LAST_RESORT_MODELS)
	t0 = time.monotonic()
	overall = t0 + GEMINI_BUDGET_SECONDS
	race_deadline = overall - GEMINI_LAST_RESORT_RESERVE_SECONDS
	results: queue.Queue = queue.Queue()
	started: set[int] = set()
	finished: set[int] = set()
	good: dict[int, str] = {}
	standby_good: dict[int, str] = {}
	errors: dict[int, str] = {}
	next_idx = 0
	last_start = t0
	grace_deadline = 0.0

	def running(i: int) -> bool:
		return i in started and i not in finished

	def start(i: int) -> None:
		started.add(i)
		threading.Thread(
			target=_gemini_worker,
			args=(results, i, order[i], api_key, mime, content, instruction),
			daemon=True,
		).start()

	while True:
		now = time.monotonic()
		if good:
			best = min(good)
			if now >= grace_deadline or not any(running(i) for i in range(best)):
				return good[best], order[best]
		elif standby_good and (
			now >= race_deadline
			or (not any(running(i) for i in range(min(next_idx, n_race))) and next_idx >= n_race)
		):
			best = min(standby_good)
			return standby_good[best], order[best]
		elif now >= overall:
			break
		if not good:
			race_busy = any(running(i) for i in range(min(next_idx, n_race)))
			if next_idx < n_race:
				if not race_busy or now - last_start >= GEMINI_HEDGE_SECONDS:
					start(next_idx)
					next_idx += 1
					last_start = now
			elif race_busy and next_idx == n_race < len(order) and now - last_start >= GEMINI_HEDGE_SECONDS:
				start(next_idx)  # the standby: the first last-resort model, in parallel with the preferred ones
				next_idx += 1
				last_start = now
			elif (not race_busy or now >= race_deadline) and next_idx < len(order):
				if not any(running(i) for i in range(n_race, len(order))):
					start(next_idx)
					next_idx += 1
					last_start = now
			if next_idx >= len(order) and not any(running(i) for i in started):
				break
		waits = [overall - now]
		if good:
			waits.append(grace_deadline - now)
		elif next_idx < n_race:
			waits.append(last_start + GEMINI_HEDGE_SECONDS - now)
		elif next_idx == n_race < len(order) and now - last_start < GEMINI_HEDGE_SECONDS:
			waits.append(last_start + GEMINI_HEDGE_SECONDS - now)
		elif next_idx < len(order) and now < race_deadline:
			waits.append(race_deadline - now)
		try:
			idx, text, error, sink = results.get(timeout=max(0.005, min(waits)))
		except queue.Empty:
			continue
		finished.add(idx)
		problems.extend(sink)
		if error is None and idx >= n_race:
			standby_good[idx] = text
		elif error is None:
			if not good:
				grace_deadline = min(time.monotonic() + GEMINI_PREFER_GRACE_SECONDS, overall)
			good[idx] = text
		else:
			errors[idx] = error
	for i in sorted(started - finished):
		errors[i] = "Timeout no answer within the budget"
	if not errors:
		raise RuntimeError("no Gemini model to try")
	raise RuntimeError(" | ".join(f"{order[i]}: {errors[i]}" for i in sorted(errors)))


def prepare_gemini(
	settings: dict[str, Any],
	content: bytes,
	mime: Any,
	file_name: Any = None,
	instruction: str | None = None,
) -> dict[str, Any]:
	"""Everything that needs the settings, resolved on the request thread. Raises when the note cannot be sent.

	The result is plain data for :func:`run_gemini_chain`, which can run in any thread.
	"""
	key = str(settings.get("gemini_api_key") or "").strip()
	if not key:
		raise RuntimeError("No Gemini API key in Jarz Chat Settings")
	if not content:
		raise RuntimeError("The recording is empty")
	if len(content) > GEMINI_MAX_AUDIO_BYTES:
		raise RuntimeError("The recording is longer than Gemini accepts (14 MB)")
	clean_mime = gemini_mime(mime, file_name)
	if not clean_mime:
		raise RuntimeError(f"Unsupported audio type {redact(mime)[:60]!r}")
	return {
		"key": key,
		"models": gemini_model_chain(settings),
		"mime": clean_mime,
		"content": bytes(content),
		"instruction": instruction or STUDIO_INSTRUCTION,
	}


def run_gemini_chain(prepared: dict[str, Any], problems: list[str] | None = None) -> tuple[str, str]:
	"""The network race only: touches no frappe state. Returns ``(transcript, model)``."""
	sink = problems if problems is not None else []
	raw, model = gemini_race(
		prepared["key"], prepared["models"], prepared["mime"], prepared["content"], prepared["instruction"], sink
	)
	return clean_transcript(raw), model


def log_problems(problems: Iterable[str]) -> None:
	"""Write the collected lines on the calling (request) thread. Never raises."""
	for line in problems:
		try:
			import frappe

			frappe.log_error(title="studio assistant: voice note transcription got no text", message=str(line)[:500])
		except Exception:
			pass


class Transcription:
	"""Voice-note transcription overlapped with loading the catalog.

	The settings, key, model chain and mime are resolved HERE on the request thread by :func:`prepare_gemini`; a plain
	thread then runs only the network race. ``result`` joins, writes the queued log lines on the request thread and raises
	what the race raised (a preparation error is raised there too, at the same point in ``interpret``).
	"""

	def __init__(self, settings: dict[str, Any], audio: bytes, mime: Any, file_name: str) -> None:
		self.value: tuple[str, str] | None = None
		self.error: BaseException | None = None
		self.problems: list[str] = []
		self.thread: threading.Thread | None = None
		try:
			self.prepared = prepare_gemini(settings, audio, mime, file_name)
		except Exception as exc:
			self.error = exc
			return
		self.thread = threading.Thread(target=self._run, name="studio-assistant-transcribe", daemon=True)
		self.thread.start()

	def _run(self) -> None:
		try:
			self.value = run_gemini_chain(self.prepared, self.problems)
		except BaseException as exc:
			self.error = exc

	def result(self) -> tuple[str, str]:
		if self.thread is not None:
			self.thread.join()
			log_problems(self.problems)
		if self.error is not None:
			raise self.error
		assert self.value is not None
		return self.value
