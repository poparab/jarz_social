"""Plain text that survives Frappe's save without losing words (no frappe import; pure).

Frappe's ``Document._sanitize_content`` runs ``sanitize_html`` on every string field whose value contains ``<`` or ``>``
and is not JSON; when an HTML parser finds a tag in it, the unknown tag is DROPPED and the leftover ``<``, ``>`` and ``&``
become entities. So a title like ``Fix <Two words> now`` is stored as ``Fix  now``: the words inside the brackets are
lost. ``plain`` writes such a fragment with the single guillemets ``‹`` ``›`` (U+2039, U+203A), which are not markup, so
the stored text equals the text that was given.

Frappe leaves a field alone when: it is ``Code``, ``Attach``, ``Attach Image`` or ``Barcode``; it has
``ignore_xss_filter``; it is Data / Small Text / Text with options ``Email``; or the value is valid JSON. ``exempt``
and ``plain`` mirror exactly that. A value with no tag-looking fragment (``<3 jars``, ``a > b``) is never touched.
"""

from __future__ import annotations

import json
import re
from typing import Any

OPEN, CLOSE = "‹", "›"  # single guillemets

# What an HTML parser takes for a tag: ``<`` + a letter (or ``</`` + a letter), anything but another bracket, ``>``.
# A value is altered only when it holds an OPENING tag (a lone ``</b>`` is no element); then every tag goes.
_OPEN_TAG = re.compile(r"<[A-Za-z][^<>]*>")
_TAG_LIKE = re.compile(r"<(/?[A-Za-z][^<>]*)>")
NO_FILTER_TYPES = ("Code", "Attach", "Attach Image", "Barcode")


def _is_json(value: str) -> bool:
	try:
		json.loads(value)
	except ValueError:
		return False
	return True


def has_tag(value: Any) -> bool:
	"""True when Frappe would sanitise (and so alter) this value."""
	return isinstance(value, str) and "<" in value and ">" in value and bool(_OPEN_TAG.search(value)) and not _is_json(value)


def plain(value: Any) -> Any:
	"""``value`` with every tag-looking fragment written as ``‹...›``; anything else comes back unchanged."""
	if not has_tag(value):
		return value
	return _TAG_LIKE.sub(lambda m: f"{OPEN}{m.group(1)}{CLOSE}", value)


def _get(df: Any, key: str) -> Any:
	return df.get(key) if hasattr(df, "get") else getattr(df, key, None)


def exempt(df: Any) -> bool:
	"""True when Frappe does not sanitise this DocField (so the text is stored as it is)."""
	if _get(df, "ignore_xss_filter") or _get(df, "fieldtype") in NO_FILTER_TYPES:
		return True
	return _get(df, "fieldtype") in ("Data", "Small Text", "Text") and _get(df, "options") == "Email"


def plain_deep(value: Any) -> Any:
	"""``plain`` on every string inside a list or dict (dict keys stay)."""
	if isinstance(value, str):
		return plain(value)
	if isinstance(value, list):
		return [plain_deep(v) for v in value]
	if isinstance(value, dict):
		return {k: plain_deep(v) for k, v in value.items()}
	return value
