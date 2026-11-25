"""A server-worded line that is STORED (a signal's text, a note line) keeps what it was made from.

The English rendering goes into the existing text field exactly as before (so the compat route, the importer and old
rows see the same bytes); beside it go the words key and the parameters. At read time ``unpack`` words the line again
in the reader's language (the wire returns it as a ``words.Line``; the endpoint's ``localize`` does the rest). A row
with no key, an unknown key or parameters that do not fit comes back as the stored text, unchanged.

Pure: no ``frappe`` import. ``services`` never imports from ``api``.
"""

from __future__ import annotations

import json
import re
from typing import Any

from jarz_social.services.studio import words
from jarz_social.services.studio.words.core import Line

LINE_TAG = "$line"


def plain_text(value) -> str:
	"""The English text of a line as it was stored before: no direction isolates."""
	text = str(value if value is not None else "")
	return text.replace(words.FSI, "").replace(words.PDI, "")


def _encode(value: Any):
	if isinstance(value, Line):
		out = {LINE_TAG: value.key, "params": {k: _encode(v) for k, v in value.params.items()}}
		if value.trim:
			out["trim"] = True
		return out
	if isinstance(value, (list, tuple)):
		return [_encode(v) for v in value]
	if value is None or isinstance(value, (str, int, float, bool)):
		return value
	raise TypeError(f"{type(value).__name__} is not a stored line parameter")


def _decode(value: Any):
	if isinstance(value, dict) and LINE_TAG in value:
		return Line(value[LINE_TAG], {k: _decode(v) for k, v in (value.get("params") or {}).items()}, bool(value.get("trim")))
	if isinstance(value, list):
		return [_decode(v) for v in value]
	return value


def pack(value) -> tuple[str, str | None, str | None]:
	"""``(text, key, params_json)`` of a line. A plain string (or a line that cannot be kept) is ``(text, None, None)``."""
	text = plain_text(value)
	if not isinstance(value, Line) or value.key.startswith("#"):
		return text, None, None
	try:
		params = json.dumps({k: _encode(v) for k, v in value.params.items()}, ensure_ascii=False, sort_keys=True)
	except TypeError:
		return text, None, None
	return text, value.key, params


def unpack(key, params_json, text=None):
	"""The line to give the reader: a ``Line`` when the row has a known key whose parameters fit, else ``text`` as stored."""
	key = str(key or "").strip()
	if not key or key.startswith("#"):
		return text
	try:
		raw = json.loads(params_json) if params_json else {}
		if not isinstance(raw, dict):
			return text
		made = Line(key, {k: _decode(v) for k, v in raw.items()})
	except (ValueError, KeyError, IndexError, TypeError, AttributeError):
		return text
	return made


# ---- a stored English line that carries no key (recognised by its shape) ------------------------------


# ``(pattern, key)``: the key's parameters are the pattern's named groups. A line is added here only when it is stored as
# plain English by a writer that cannot keep a key (a single text field, rows already written).
KNOWN = (
	(re.compile(r"^Missed: the slot was more than (?P<h>[\d.]+) h ago, so it was not posted\. Move its slot to send it\.$"), "post.missed_error"),
)


def recognise(text):
	"""The line to give the reader for a stored English text: a ``Line`` when it is one of the ``KNOWN`` shapes (its parameters
	read back from the text), else the text as it is. The stored text never changes."""
	if not text:
		return text
	raw = plain_text(text).strip()
	for pattern, key in KNOWN:
		m = pattern.match(raw)
		if m:
			return Line(key, m.groupdict())
	return text


# ---- lines inside a longer text (the piece note) ----------------------------------------------------


def lines_map(raw) -> dict:
	"""``{stored line text: {"key", "params"}}`` from the JSON kept beside a multi-line text."""
	try:
		data = json.loads(raw) if raw else {}
	except ValueError:
		return {}
	return data if isinstance(data, dict) else {}


def add_to_map(raw, value, current_text: str) -> str | None:
	"""The map with this line added, and every entry whose line is no longer in ``current_text`` dropped."""
	text, key, params_json = pack(value)
	data = lines_map(raw)
	if key:
		data[text] = {"key": key, "params": json.loads(params_json or "{}")}
	have = set(str(current_text or "").splitlines()) | {text}
	data = {k: v for k, v in data.items() if k in have}
	return json.dumps(data, ensure_ascii=False, sort_keys=True) if data else None


def render_text(text, raw):
	"""A multi-line text whose server-made lines are worded for the reader. Without a known stored line it is returned
	as it is; with one it is a ``Line`` (the lines a person wrote stay as written, isolated like any parameter)."""
	if not text:
		return text
	data = lines_map(raw)
	if not data:
		return text
	parts: list = []
	run: list[str] = []
	hit = False
	for line in str(text).split("\n"):
		entry = data.get(line)
		made = unpack(entry.get("key"), json.dumps(entry.get("params") or {}), None) if isinstance(entry, dict) else None
		if made is None:
			run.append(line)
			continue
		hit = True
		if run:
			parts.append("\n".join(run))
			run = []
		parts.append(made)
	if not hit:
		return text
	if run:
		parts.append("\n".join(run))
	return words.joined(parts, sep="\n")
