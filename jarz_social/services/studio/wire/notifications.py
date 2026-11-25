"""NotificationItem (API_CONTRACT 2.11). DB: core Notification Log rows that carry ``studio_event``."""

from __future__ import annotations

from jarz_social.services.studio.wire._fmt import iso_dt, text_or_none

DEFAULT_ROUTE = "/today"

# Notification Log columns the list endpoint reads.
FIELDS = [
	"name",
	"studio_event",
	"subject",
	"email_content",
	"link",
	"document_type",
	"document_name",
	"read",
	"creation",
]


def notification_item(row) -> dict:
	return {
		"id": row.get("name"),
		"event": row.get("studio_event"),
		"title": row.get("subject") or "",
		"body": text_or_none(row.get("email_content")),
		"route": row.get("link") or DEFAULT_ROUTE,
		"doctype": text_or_none(row.get("document_type")),
		"docname": text_or_none(row.get("document_name")),
		"read": bool(row.get("read")),
		"created": iso_dt(row.get("creation")),
	}
