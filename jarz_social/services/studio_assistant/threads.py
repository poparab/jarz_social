"""Conversations over ``Studio Assistant Request`` rows (the same model as the POS assistant's).

A conversation is the set of requests of ONE user sharing ``thread`` (the name of the first request of it). Everything
here is own-only (``user = caller``); nobody reads another person's requests, a System Manager included (through the API).
Plain ``frappe.get_all`` only, so the logic runs on the siteless test stub as on the site.
"""

from __future__ import annotations

import json
from typing import Any

import frappe

from jarz_social.services.studio.errors import StudioNotFoundError

REQUEST = "Studio Assistant Request"
CONTEXT_REQUESTS = 6
CONTEXT_MAX_CHARS = 2500
INPUT_CHARS = 240
OUTCOME_CHARS = 300
TURNS_MAX = 40
THREADS_MAX = 50
SCAN_MAX = 500  # rows of one person scanned to build the list of conversations
SEARCH_MAX = 60
TITLE_CHARS = 80
_DRAFT_KEYS = ("title", "text", "what", "note", "body", "task_text", "piece_title")


def _one_line(value: Any, limit: int) -> str:
	return " ".join(str(value or "").split())[:limit]


def _first_line(value: Any, limit: int) -> str:
	for raw in str(value or "").splitlines():
		raw = raw.strip()
		if raw:
			return raw[:limit]
	return ""


def clean_thread(thread: Any) -> str:
	return str(thread or "").strip()[:140]


def stamp(value: Any) -> str | None:
	if not value:
		return None
	if hasattr(value, "strftime"):
		return value.strftime("%Y-%m-%d %H:%M:%S")
	return str(value)[:19]


def _tid(row: dict[str, Any]) -> str:
	return str(row.get("thread") or row.get("name") or "")


def conversation_root(user: str, thread: str) -> str | None:
	"""The conversation id ``thread`` belongs to when it is one of ``user``'s (own-only), else None.

	Any own row's name resolves to its conversation's root; a row with no ``thread`` is its own root.
	"""
	thread = clean_thread(thread)
	if not thread or not user:
		return None
	rows = frappe.get_all(
		REQUEST,
		filters={"user": user},
		or_filters=[["name", "=", thread], ["thread", "=", thread]],
		fields=["name", "thread"],
		order_by="creation asc",
		limit_page_length=50,
	)
	if not rows:
		return None
	own = next((r for r in rows if r.get("name") == thread), None)
	return _tid(own or rows[0])


def require_conversation(user: str, thread: Any) -> str:
	"""The ROOT id of one of the caller's own conversations, else a generic refusal (no leak of other people's ids)."""
	root = conversation_root(user, clean_thread(thread))
	if not root:
		raise StudioNotFoundError("Conversation not found.")
	return root


# ---- context for the model -------------------------------------------------------------------


def _draft_summary(raw: Any) -> str:
	try:
		data = json.loads(raw) if isinstance(raw, str) else raw
	except (TypeError, ValueError):
		return ""
	if not isinstance(data, dict):
		return ""
	head: dict[str, Any] = {}
	for key, value in data.items():
		if value in (None, "", [], {}):
			continue
		if isinstance(value, (str, int, float, bool)):
			head[key] = value
		elif isinstance(value, list) and key in ("tasks", "shots") and value:
			bits = []
			for entry in value[:4]:
				if isinstance(entry, dict):
					bits.append(" ".join(str(entry[k]) for k in _DRAFT_KEYS if entry.get(k) not in (None, "")))
			head[key] = [b for b in bits if b]
	return json.dumps(head, ensure_ascii=False, default=str) if head else ""


def _outcome(row: dict[str, Any]) -> str:
	if row.get("answer"):
		return _one_line(row["answer"], OUTCOME_CHARS)
	if row.get("result_name"):
		return _one_line(f"{row.get('result_doctype') or ''} {row['result_name']}", OUTCOME_CHARS)
	summary = _draft_summary(row.get("draft_json"))
	return _one_line(summary, OUTCOME_CHARS) if summary else str(row.get("status") or "")


def context_lines(rows: list[dict[str, Any]]) -> str:
	"""``rows`` oldest first -> the conversation block (<= 2500 chars; the oldest lines go first)."""
	lines = []
	for row in rows:
		said = _one_line(row.get("input_text") or row.get("transcript"), INPUT_CHARS)
		lines.append(f"- {row.get('kind')} ({row.get('status')}): user said: {said} -> {_outcome(row)}")
	while len(lines) > 1 and len("\n".join(lines)) > CONTEXT_MAX_CHARS:
		lines.pop(0)
	return "\n".join(lines)[:CONTEXT_MAX_CHARS]


def conversation_block(user: str, thread: str | None, exclude: str | None = None) -> str:
	"""The last 6 OTHER requests of the conversation, oldest first, one line each ("" when there are none).

	Never raises: the context is a help, a failure to read it must not fail the request.
	"""
	thread = clean_thread(thread)
	if not thread:
		return ""
	try:
		found = frappe.get_all(
			REQUEST,
			filters={"user": user, "name": ["!=", exclude or ""]},
			or_filters=[["name", "=", thread], ["thread", "=", thread]],
			fields=["name", "kind", "status", "input_text", "transcript", "answer", "draft_json", "result_doctype", "result_name"],
			order_by="creation desc",
			limit_page_length=CONTEXT_REQUESTS * 3,
		)
	except Exception:
		return ""
	rows = [
		r
		for r in (found or [])
		if not (r.get("status") == "Discarded" and not (r.get("input_text") or r.get("transcript")))
	][:CONTEXT_REQUESTS]
	rows.reverse()
	return context_lines(rows) if rows else ""


def history_for_model(block: str) -> str:
	"""The text that goes into the per-call user content (never into the cached system blocks)."""
	return (
		"Earlier in this conversation (context only: act ONLY on the new message below; use it to resolve "
		'"it", "the same", "and tomorrow?", names and pieces mentioned before):\n'
		f"<earlier_conversation>\n{block}\n</earlier_conversation>"
	)


# ---- the endpoints' logic ------------------------------------------------------------------


def list_threads(user: str, limit: Any = 30, start: Any = 0, search: Any = "") -> dict[str, Any]:
	"""The caller's conversations, last activity first, with a title and a preview."""
	try:
		limit = max(1, min(int(limit), THREADS_MAX))
	except (TypeError, ValueError):
		limit = 30
	try:
		start = max(0, int(start))
	except (TypeError, ValueError):
		start = 0
	needle = str(search or "").strip()[:SEARCH_MAX].lower()
	rows = frappe.get_all(
		REQUEST,
		filters={"user": user},
		fields=["name", "thread", "kind", "status", "input_text", "transcript", "answer", "creation"],
		order_by="creation desc",  # the newest SCAN_MAX rows, then oldest first inside each conversation
		limit_page_length=SCAN_MAX,
	)
	rows.reverse()
	grouped: dict[str, list[dict[str, Any]]] = {}
	for row in rows:
		grouped.setdefault(_tid(row), []).append(row)
	heads = []
	for tid, turns in grouped.items():
		if needle and not any(
			needle in str(t.get(k) or "").lower() for t in turns for k in ("input_text", "transcript", "answer")
		):
			continue
		heads.append((str(turns[-1].get("creation") or ""), tid, turns))
	heads.sort(key=lambda h: (h[0], h[1]), reverse=True)
	page = heads[start : start + limit + 1]
	has_more = len(page) > limit
	out = []
	for _last, tid, turns in page[:limit]:
		first, last = turns[0], turns[-1]
		out.append(
			{
				"thread": tid,
				"title": _first_line(first.get("input_text") or first.get("transcript"), TITLE_CHARS),
				"last_at": stamp(last.get("creation")),
				"count": len(turns),
				"last_kind": last.get("kind"),
				"last_status": last.get("status"),
				"preview": _one_line(last.get("answer") or last.get("input_text") or last.get("transcript"), TITLE_CHARS),
			}
		)
	return {"threads": out, "has_more": has_more}


def thread_names(user: str, thread: str) -> list[str]:
	"""Names of the last 40 requests of one of the caller's conversations, oldest first (raises when it is not theirs)."""
	root = require_conversation(user, thread)
	rows = frappe.get_all(
		REQUEST,
		filters={"user": user},
		or_filters=[["name", "=", root], ["thread", "=", root]],
		fields=["name"],
		order_by="creation desc",
		limit_page_length=TURNS_MAX,
	)
	return [r["name"] for r in reversed(rows)]
