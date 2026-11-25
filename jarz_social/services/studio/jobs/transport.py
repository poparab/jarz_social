"""The push seam. The real push transport (FCM and Web Push through the POS app's device registry, ``app = studio``)
is a separate package; this module is the one place it plugs in, so the jobs never import it.

Set the site config key ``studio_push_sender`` to a dotted path ``package.module.function``. The function gets
``(user, payload)`` (the payload is the FCM data message of API_CONTRACT 1.10, every value a string) and returns
True when it sent. With no sender configured, ``push`` returns False and the notification stays in-app only.
Nothing here opens a network connection by itself.
"""

from __future__ import annotations

from typing import Any, Mapping

import frappe

CONFIG_KEY = "studio_push_sender"


def payload(row: Mapping[str, Any]) -> dict:
	"""The push data message of a pending row (every value a string)."""
	return {
		"type": str(row.get("event") or ""),
		"route": str(row.get("route") or ""),
		"notification_id": str(row.get("name") or ""),
		"title": str(row.get("title") or ""),
		"body": str(row.get("body") or ""),
		"doctype": str(row.get("doctype") or ""),
		"docname": str(row.get("docname") or ""),
	}


def sender():
	path = None
	try:
		path = frappe.conf.get(CONFIG_KEY)
	except Exception:
		return None
	if not path:
		return None
	return frappe.get_attr(path)


def push(user: str, data: Mapping[str, Any]) -> bool:
	fn = sender()
	if fn is None:
		return False
	return bool(fn(user, dict(data)))
