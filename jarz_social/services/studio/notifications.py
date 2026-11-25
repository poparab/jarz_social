"""Logic behind the ``notifications`` endpoint group (API_CONTRACT 3.17): the caller's in-app list, over core
Notification Log rows that carry ``studio_event``."""

from __future__ import annotations

import frappe

from jarz_social.services.studio import paging
from jarz_social.services.studio.errors import StudioNotFoundError, StudioValidationError
from jarz_social.services.studio.wire import notifications as wire

LOG = "Notification Log"


def _mine(extra=None) -> list:
	filters = [["for_user", "=", frappe.session.user], ["studio_event", "is", "set"]]
	return filters + list(extra or [])


def unread_count() -> dict:
	return {"unread": int(frappe.db.count(LOG, filters=_mine([["read", "=", 0]])))}


def list_items(unread_only=False, limit=None, after=None) -> dict:
	extra = [["read", "=", 0]] if unread_only else []
	result = paging.page(LOG, _mine(extra), wire.FIELDS, limit, after, order=("creation", "desc"))
	return {"items": [wire.notification_item(r) for r in result["items"]], "next": result["next"]}


def mark_read(ids=None, all_=False) -> dict:
	if not all_ and not ids:
		raise StudioValidationError("Send the ids to mark read, or all: true.", field="ids")
	if all_:
		names = [r["name"] for r in frappe.get_all(LOG, filters=_mine([["read", "=", 0]]), fields=["name"], limit_page_length=0)]
	else:
		if not isinstance(ids, list) or any(not isinstance(i, str) for i in ids):
			raise StudioValidationError("ids must be a list of notification ids.", field="ids")
		names = list(dict.fromkeys(ids))
		found = {r["name"] for r in frappe.get_all(LOG, filters=_mine([["name", "in", names]]), fields=["name"], limit_page_length=0)}
		if found != set(names):
			raise StudioNotFoundError()
	for name in names:
		frappe.db.set_value(LOG, name, "read", 1, update_modified=False)
	return unread_count()
