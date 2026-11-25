"""Notification helpers (DATA_MODEL 9.4, API_CONTRACT 1.10): event codes, the dedupe key and ``notify``,
which writes the in-app Notification Log rows. Pushes and quiet hours are a later package."""

from __future__ import annotations

from datetime import date, datetime

import frappe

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
	JOB_FAILED,
	PAID_DUE,
	WAITED_TOO_LONG,
)


# The wire event codes of API_CONTRACT 1.10 (the app sees them as ``studio_<code>``): code -> (label, audience).
CONTRACT_EVENTS = {
	"version_waiting": ("A version is ready for your approval", "Founder"),
	"decision_waiting": ("A decision is waiting for you", "Founder"),
	"sent_back": ("A version of your piece was sent back", "Piece owner"),
	"rated": ("A version of your piece was rated", "Piece owner"),
	"commented": ("A version of your piece was commented on", "Piece owner"),
	"assigned": ("Something was assigned to you", "Assignee"),
	"shoot_tomorrow": ("A shoot is tomorrow (18:00)", "Crew"),
	"ready_to_post": ("A post is due to go out by hand", "Poster"),
	"post_published": ("A post went out", "Founder, Lead"),
	"post_failed": ("A post did not go out", "Founder, Lead"),
	"job_failed": ("A scheduled job failed", "Founder, Lead"),
	"paid_due": ("A paid step is due", "Founder"),
	"read_due": ("A 72-hour read is due", "Founder"),
	"waited_too_long": ("Something has waited too long", "Whoever holds it"),
	"scorecard_ready": ("The weekly scorecard is ready to review", "Founder, Lead"),  # additive to contract v1.0
	"digest": ("Your daily digest", "Anyone with the digest on"),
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

	``doc`` is ``(doctype, name)`` or a document. A row for the same (user, document, event, day) is not repeated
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
			row = frappe.get_doc(
				{
					"doctype": "Notification Log",
					"subject": str(title or ""),
					"email_content": str(body or ""),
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
