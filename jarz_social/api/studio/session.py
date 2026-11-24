"""Studio session endpoint: the Flutter app's first call."""

from __future__ import annotations

import frappe

from jarz_social.services.studio import session as session_service


@frappe.whitelist()
def me():
	return session_service.me()
