"""One call of the compatibility route: check the token, act as the Studio Service user, run the handler.

``handle`` returns ``(http_status, body)`` and never raises. The Frappe-facing wrapper is ``jarz_social.api.compat``.
"""

from __future__ import annotations

from typing import Any, NamedTuple

import frappe

from jarz_social.services.studio import settings
from jarz_social.services.studio.compat import auth, table
from jarz_social.services.studio.compat.errors import CompatError, from_exception


class Request(NamedTuple):
	method: str
	path: str
	query: dict
	body: Any


def normalise(path) -> str:
	"""``/api/st/today``, ``api/st/today`` and ``st/today`` are the same old path."""
	p = str(path or "").split("?", 1)[0].strip().strip("/")
	if p.startswith("api/"):
		p = p[4:]
	return p


def handle(
	method: str, path, query: dict | None, body: Any, token: str | None, ip: str = ""
) -> tuple[int, Any]:
	method = (method or "GET").upper()
	req = Request(method, normalise(path), dict(query or {}), body)
	try:
		auth.check_token(token, ip)
		route = table.lookup(method, req.path)
		if route is None:
			raise CompatError(404, "not found")
		with auth.acting_as_service():
			if route.write and route.fn not in table.REFUSALS:
				settings.assert_live()  # the new system's Shadow refusal; reads keep working
			out = route.fn(req)
		return 200, out
	except Exception as exc:
		status, payload, unexpected = from_exception(exc)
		if method != "GET":
			try:
				frappe.db.rollback()
			except Exception:
				pass
		if unexpected:
			try:
				frappe.log_error(title=f"Studio compat {method} {req.path}", message=frappe.get_traceback())
			except Exception:
				pass
		return status, payload
