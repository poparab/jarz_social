"""The temporary door for the OLD Studio API: ``/review/api/<path>`` is rewritten to this function.

Web server (nginx), once, on switch day::

    location /review/api/ {
        rewrite ^/review/api/(.*)$ /api/method/jarz_social.api.compat.dispatch?path=$1&$args break;
        proxy_pass http://<frappe-backend>;       # same Host header as the site; method, body and headers untouched
    }

The old token goes in ``X-Review-Token`` exactly as ``st_api.py`` sends it. Site config key
``studio_compat_token_sha256`` holds ``sha256(token)`` in hex (never the token); unset means the route refuses
everything. The Studio Settings field ``service_user`` names the user every call runs as.

The body is the old JSON body of a POST (a dict, or a list for ``admin/items``) and is read here from the raw
request. The answer is the old JSON (no ``message`` wrapper) with the old status code; an error is
``{"error": "<sentence>"}``. All logic is in ``jarz_social.services.studio.compat``.
"""

from __future__ import annotations

import json

import frappe

from jarz_social.services.studio.compat import auth, run


def _request():
	return getattr(frappe.local, "request", None)


def _body(request):
	if request is None or request.method not in ("POST", "PUT"):
		return None
	raw = request.get_data(as_text=True) or ""
	if not raw.strip():
		return {}
	try:
		return json.loads(raw)
	except ValueError:
		return "not json"


def _ip(request) -> str:
	return (
		getattr(frappe.local, "request_ip", None)
		or (request.remote_addr if request is not None else "")
		or ""
	)


@frappe.whitelist(allow_guest=True)
def dispatch(path=None, **params):
	request = _request()
	if path is None and request is not None:
		path = request.args.get("path")  # a POST does not hand the query's path over as an argument
	source = request.args.items() if request is not None else params.items()
	query = {k: v for k, v in source if k not in ("path", "cmd")}
	method = request.method if request is not None else "GET"
	status, payload = run.handle(
		method, path, query, _body(request), frappe.get_request_header(auth.TOKEN_HEADER), _ip(request)
	)
	response = frappe.local.response
	response["http_status_code"] = status
	if isinstance(payload, dict):
		response.update(payload)
	else:
		response["message"] = payload
	return None
