"""Notification helpers (DATA_MODEL 9.4, API_CONTRACT 1.10): event codes, the dedupe key and ``notify``,
which writes the in-app Notification Log rows. Pushes and quiet hours are a later package."""

from __future__ import annotations

from datetime import date, datetime

import frappe

from jarz_social.services.studio import words

APPROVE_WAITING = "approve_waiting"
DECISION_WAITING = "decision_waiting"
PIECE_SENT_BACK = "piece_sent_back"
PIECE_RATED = "piece_rated"
PIECE_COMMENTED = "piece_commented"
ASSIGNED = "assigned"
SHOOT_TOMORROW = "shoot_tomorrow"
READY_TO_POST = "ready_to_post"
POST_FAILED = "post_failed"
POST_MISSED = "post_missed"
POST_BLOCKED = "post_blocked"
JOB_FAILED = "job_failed"
PAID_DUE = "paid_due"
WAITED_TOO_LONG = "waited_too_long"

EVENTS = (
	APPROVE_WAITING,
	DECISION_WAITING,
	PIECE_SENT_BACK,
	PIECE_RATED,
	PIECE_COMMENTED,
	ASSIGNED,
	SHOOT_TOMORROW,
	READY_TO_POST,
	POST_FAILED,
	POST_MISSED,
	POST_BLOCKED,
	JOB_FAILED,
	PAID_DUE,
	WAITED_TOO_LONG,
)


# The wire event codes of API_CONTRACT 1.10 (the app sees them as ``studio_<code>``): code -> (label, audience), both
# ``words.Line``: English as text, worded for the reader where they are shown.
CONTRACT_EVENTS = {
	"version_waiting": (words.line("event.version_waiting"), words.line("audience.version_waiting")),
	"decision_waiting": (words.line("event.decision_waiting"), words.line("audience.decision_waiting")),
	"sent_back": (words.line("event.sent_back"), words.line("audience.sent_back")),
	"rated": (words.line("event.rated"), words.line("audience.rated")),
	"commented": (words.line("event.commented"), words.line("audience.commented")),
	"assigned": (words.line("event.assigned"), words.line("audience.assigned")),
	"shoot_tomorrow": (words.line("event.shoot_tomorrow"), words.line("audience.shoot_tomorrow")),
	"ready_to_post": (words.line("event.ready_to_post"), words.line("audience.ready_to_post")),
	"post_published": (words.line("event.post_published"), words.line("audience.post_published")),
	"post_failed": (words.line("event.post_failed"), words.line("audience.post_failed")),
	"post_blocked": (words.line("event.post_blocked"), words.line("audience.post_blocked")),
	"job_failed": (words.line("event.job_failed"), words.line("audience.job_failed")),
	"paid_due": (words.line("event.paid_due"), words.line("audience.paid_due")),
	"read_due": (words.line("event.read_due"), words.line("audience.read_due")),
	"waited_too_long": (words.line("event.waited_too_long"), words.line("audience.waited_too_long")),
	"scorecard_ready": (words.line("event.scorecard_ready"), words.line("audience.scorecard_ready")),
	"digest": (words.line("event.digest"), words.line("audience.digest")),
}
# The older DATA_MODEL names, mapped to the wire codes.
LEGACY_TO_CONTRACT = {
	APPROVE_WAITING: "version_waiting",
	PIECE_SENT_BACK: "sent_back",
	PIECE_RATED: "rated",
	PIECE_COMMENTED: "commented",
	POST_MISSED: "post_failed",
}
WIRE_PREFIX = "studio_"


def wire_event(event: str) -> str:
	"""``studio_<code>`` for any accepted event name (bare wire code, legacy name or already prefixed)."""
	code = str(event or "")
	if code.startswith(WIRE_PREFIX):
		code = code[len(WIRE_PREFIX) :]
	code = LEGACY_TO_CONTRACT.get(code, code)
	if code not in CONTRACT_EVENTS:
		raise ValueError(f"Unknown notification event: {event}")
	return WIRE_PREFIX + code


def dedupe_key(for_user, doctype, docname, event, on_date) -> str:
	"""One notification per (user, document, event, day). Same five values, same key."""
	if event not in EVENTS and event not in CONTRACT_EVENTS:
		raise ValueError(f"Unknown notification event: {event}")
	if isinstance(on_date, datetime):
		day = on_date.date().isoformat()
	elif isinstance(on_date, date):
		day = on_date.isoformat()
	else:
		day = str(on_date or "")[:10]
	return "|".join((str(for_user), str(doctype), str(docname), event, day))


def notify(event, users, title, body="", doc=None, route=None) -> list[str]:
	"""Write one in-app Notification Log row per user (``studio_event`` = ``studio_<event>``, ``link`` = ``route``).

	``title`` and ``body`` are plain text or ``words.Line``; a Line is worded in each RECIPIENT's language (never the
	actor's) when the row is written, and the row keeps that wording. ``doc`` is ``(doctype, name)`` or a document.
	A row for the same (user, document, event, day) is not repeated
	(``dedupe_key``). Never raises into the caller: a failure is logged and the rest are still tried.
	Returns the names of the rows written.
	"""
	written: list[str] = []
	try:
		coded = wire_event(event)
		doctype, docname = _doc_ref(doc)
		today = frappe.utils.getdate(frappe.utils.nowdate())
		recipients = [u for u in dict.fromkeys(_as_list(users)) if u]
	except Exception:
		_log("Studio notify: bad call", event)
		return written
	for user in recipients:
		try:
			key = dedupe_key(user, doctype or "", docname or "", coded[len(WIRE_PREFIX) :], today)
			filters = {"for_user": user, "studio_event": coded, "creation": [">=", today.isoformat()]}
			filters["document_type"] = doctype if doctype else ["is", "not set"]
			filters["document_name"] = docname if docname else ["is", "not set"]
			if frappe.db.exists("Notification Log", filters):
				continue
			lang = words.lang_of_user(user)
			row = frappe.get_doc(
				{
					"doctype": "Notification Log",
					"subject": str(words.render(title, lang) or ""),
					"email_content": str(words.render(body, lang) or ""),
					"for_user": user,
					"type": "Alert",
					"document_type": doctype or None,
					"document_name": docname or None,
					"link": route or None,
					"studio_event": coded,
				}
			)
			row.flags.studio_dedupe_key = key
			row.insert(ignore_permissions=True)
			written.append(row.name)
		except Exception:
			_log("Studio notify: write failed", f"{event} for {user}")
	return written


def _as_list(users) -> list:
	if users is None:
		return []
	if isinstance(users, str):
		return [users]
	return list(users)


def _doc_ref(doc):
	if doc is None:
		return None, None
	if isinstance(doc, (tuple, list)):
		return doc[0], doc[1]
	return getattr(doc, "doctype", None), getattr(doc, "name", None)


def _log(title: str, detail) -> None:
	try:
		frappe.log_error(title=title, message=f"{detail}\n{frappe.get_traceback()}")
	except Exception:
		pass
