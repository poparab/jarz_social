"""One fix line of a verdict, as the app shows it (API_CONTRACT 2.3: ``Verdict.fixes`` is ``[str]``).

Old data stored a fix as a dict ({'at': '0.3-5.6 s', 'problem': ...}) and the importer wrote Python's repr of it, so a
row can hold ``"{'at': '0.3-5.6 s', 'problem': '...'}"``. ``fix_line`` turns a string, such a repr string or a dict
into one plain sentence. Pure: no site, no frappe.
"""

from __future__ import annotations

import ast
from typing import Any


def _from_dict(d: dict) -> str:
	at = str(d.get("at") or "").strip()
	parts = [
		str(v).strip()
		for k, v in d.items()
		if k != "at" and v is not None and not isinstance(v, (dict, list, tuple)) and str(v).strip()
	]
	body = ". ".join([p.rstrip(".") for p in parts[:-1]] + parts[-1:])
	return f"{at}: {body}" if at and body else (body or at)


def fix_line(value: Any) -> str:
	"""A plain text line for one fix; '' when there is nothing to show. Never evaluates code."""
	if isinstance(value, dict):
		return _from_dict(value)
	text = "" if value is None else str(value).strip()
	if text.startswith("{") and text.endswith("}"):
		try:
			parsed = ast.literal_eval(text)  # a Python repr of a dict; literals only, never eval
		except (ValueError, SyntaxError, MemoryError, RecursionError):
			return text
		if isinstance(parsed, dict):
			return _from_dict(parsed)
	return text
