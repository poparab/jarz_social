"""Notification helpers (DATA_MODEL 9.4). Only the dedupe key and the event codes for now;
the send service that writes Notification Logs is a later package."""

from __future__ import annotations

from datetime import date, datetime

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


def dedupe_key(for_user, doctype, docname, event, on_date) -> str:
	"""One notification per (user, document, event, day). Same five values, same key."""
	if event not in EVENTS:
		raise ValueError(f"Unknown notification event: {event}")
	if isinstance(on_date, datetime):
		day = on_date.date().isoformat()
	elif isinstance(on_date, date):
		day = on_date.isoformat()
	else:
		day = str(on_date or "")[:10]
	return "|".join((str(for_user), str(doctype), str(docname), event, day))
