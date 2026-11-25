"""One call of the compatibility route: check the token, act as the Studio Service user, run the handler.

``handle`` returns ``(http_status, body)`` and never raises. The Frappe-facing wrapper is ``jarz_social.api.compat``.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, NamedTuple

import frappe

from jarz_social.services.studio import settings, text
from jarz_social.services.studio.compat import auth, table
from jarz_social.services.studio.compat.errors import CompatError, from_exception


REPLAY_SECONDS = 10 * 60  # the same body to the same path inside this window answers the first answer


def replay_key(token: str | None, path: str, body: Any) -> str:
	"""(who, path, what) of a write: a hash of the token (never the token), the path and the body as sorted JSON."""
	who = hashlib.sha256((token or "").strip().encode("utf-8")).hexdigest()[:16]
	what = hashlib.sha256(json.dumps(body, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")).hexdigest()
	return f"studio_compat_replay|{who}|{path}|{what}"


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
		if route.write:  # the same rule as the new endpoints: typed "<Two words>" is stored whole
			req = req._replace(body=text.plain_deep(req.body))
		key = replay_key(token, req.path, req.body) if route.replay else None
		if key:
			stored = frappe.cache().get_value(key)
			if stored is not None:
				return 200, stored  # a retry after a timeout: the first answer, nothing runs again
		with auth.acting_as_service():
			if route.write and route.fn not in table.REFUSALS:
				settings.assert_live()  # the new system's Shadow refusal; reads keep working
			out = route.fn(req)
		if key:
			frappe.cache().set_value(key, out, expires_in_sec=REPLAY_SECONDS)  # only a success is kept: a failure may be retried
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
