"""Single place where jarz_social talks to the Meta Graph API.

Every other module calls ``graph_get`` / ``graph_post`` / ``graph_delete`` so tests mock one
spot. Rules kept here:

* the token travels in an ``Authorization`` header, never in the URL or the logged payload;
* every call writes a Publish Log row with secrets redacted;
* any failure raises :class:`MetaAPIError` carrying Meta's own code, subcode and fbtrace id;
* the usage headers Meta sends back are tracked in the cache; near the limit (or on a rate-limit
  error code) background read jobs are deferred via :func:`should_defer`. Publishing is never
  deferred: it has priority.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from typing import Any

import frappe
import requests
from frappe.utils import now_datetime

GRAPH_HOST = "https://graph.facebook.com"
DEFAULT_VERSION = "v23.0"
TIMEOUT = 60
MAX_LOG_CHARS = 20000

# Rate-limit awareness. Usage lives in the cache (no DB write per call).
USAGE_KEY = "jarz_social:meta_usage"
PAUSE_KEY = "jarz_social:meta_pause_until"
PAUSE_THRESHOLD_PCT = 85
MIN_PAUSE_MINUTES = 15
RATE_LIMIT_CODES = frozenset({4, 17, 32, 613, *range(80000, 80015)})
CACHE_TTL_S = 24 * 3600

_SECRET_KEY_RE = re.compile(r"(token|secret|password|authorization)", re.I)
_TOKEN_IN_TEXT_RE = re.compile(r"((?:access_)?token[\"']?\s*[=:]\s*[\"']?)[A-Za-z0-9_\-\.]{8,}", re.I)


class MetaAPIError(Exception):
	def __init__(self, message, code=None, subcode=None, fbtrace_id=None, http_status=None):
		super().__init__(message)
		self.message = str(message)
		self.code = code
		self.subcode = subcode
		self.fbtrace_id = fbtrace_id
		self.http_status = http_status

	def __str__(self):
		bits = []
		if self.code not in (None, ""):
			bits.append(f"code {self.code}")
		if self.subcode not in (None, ""):
			bits.append(f"subcode {self.subcode}")
		return f"{self.message} ({', '.join(bits)})" if bits else self.message


# --------------------------------------------------------------------------- pure helpers


def redact(value: Any) -> Any:
	"""Return a copy of ``value`` with every secret-looking key and inline token masked."""
	if isinstance(value, dict):
		return {
			k: ("***" if _SECRET_KEY_RE.search(str(k)) else redact(v)) for k, v in value.items()
		}
	if isinstance(value, list | tuple):
		return [redact(v) for v in value]
	if isinstance(value, str):
		return _TOKEN_IN_TEXT_RE.sub(r"\1***", value)
	return value


def encode_form(data: dict | None) -> dict:
	"""Graph form fields: nested dict/list values must be JSON strings, bools lowercase."""
	out = {}
	for key, val in (data or {}).items():
		if val is None:
			continue
		if isinstance(val, bool):
			out[key] = "true" if val else "false"
		elif isinstance(val, dict | list | tuple):
			out[key] = json.dumps(val, ensure_ascii=False)
		else:
			out[key] = val
	return out


def _graph_override() -> str | None:
	"""Site config ``studio_publish_graph_base``: staging points the publisher at a stub instead of Meta."""
	try:
		return (getattr(frappe, "conf", None) or {}).get("studio_publish_graph_base") or None
	except Exception:
		return None


def build_url(path: str, version: str | None = None, base: str | None = None) -> str:
	if path.startswith("http"):
		return path
	root = base or _graph_override() or f"{GRAPH_HOST}/{version or DEFAULT_VERSION}"
	return f"{root.rstrip('/')}/{path.lstrip('/')}"


def parse_error(resp_json: Any, http_status: int | None) -> MetaAPIError:
	err = (resp_json or {}).get("error") if isinstance(resp_json, dict) else None
	if not err:
		return MetaAPIError(f"Meta API HTTP {http_status}", http_status=http_status)
	message = err.get("error_user_msg") or err.get("message") or f"Meta API HTTP {http_status}"
	return MetaAPIError(
		str(message)[:500],
		code=err.get("code"),
		subcode=err.get("error_subcode"),
		fbtrace_id=err.get("fbtrace_id"),
		http_status=http_status,
	)


def _num(value) -> float:
	try:
		return float(value or 0)
	except (TypeError, ValueError):
		return 0.0


def _json_header(headers: Any, name: str) -> Any:
	"""Parsed JSON of one response header, or None (missing, not text, not JSON)."""
	try:
		raw = headers.get(name)
	except Exception:
		return None
	if isinstance(raw, bytes):
		raw = raw.decode("utf-8", "ignore")
	if not isinstance(raw, str) or not raw.strip():
		return None
	try:
		return json.loads(raw)
	except ValueError:
		return None


def parse_usage_headers(headers: Any) -> dict:
	"""Read X-App-Usage, X-Business-Use-Case-Usage and X-Ad-Account-Usage.

	Returns ``{"pct": float, "regain_minutes": float, "sources": {name: pct}}``: the highest usage
	percent over every figure Meta sent, and the longest ``estimated_time_to_regain_access``
	(minutes) it asked us to wait. Missing or malformed headers give zeros.
	"""
	sources: dict[str, float] = {}
	regain = 0.0

	app = _json_header(headers, "X-App-Usage")
	if isinstance(app, dict):
		sources["app"] = max(_num(app.get(k)) for k in ("call_count", "total_cputime", "total_time"))

	buc = _json_header(headers, "X-Business-Use-Case-Usage")
	if isinstance(buc, dict):
		best = 0.0
		for rows in buc.values():
			for row in rows if isinstance(rows, list) else []:
				if not isinstance(row, dict):
					continue
				best = max(best, *(_num(row.get(k)) for k in ("call_count", "total_cputime", "total_time")))
				regain = max(regain, _num(row.get("estimated_time_to_regain_access")))
		sources["business"] = best

	acct = _json_header(headers, "X-Ad-Account-Usage")
	if isinstance(acct, dict):
		util = _num(acct.get("acc_id_util_pct"))
		sources["ad_account"] = util
		if util >= PAUSE_THRESHOLD_PCT:
			regain = max(regain, _num(acct.get("reset_time_duration")) / 60.0)  # seconds -> minutes

	return {"pct": max(sources.values(), default=0.0), "regain_minutes": regain, "sources": sources}


def is_rate_limit_code(code: Any) -> bool:
	try:
		return int(str(code).split("/")[0]) in RATE_LIMIT_CODES
	except (TypeError, ValueError):
		return False


def pause_minutes(regain_minutes: float | None) -> float:
	"""How long to pause: what Meta asked for, but never less than the 15 minute floor."""
	return max(_num(regain_minutes), MIN_PAUSE_MINUTES)


def should_pause(pct: float, error_code: Any = None) -> bool:
	return _num(pct) >= PAUSE_THRESHOLD_PCT or is_rate_limit_code(error_code)


def _cache_get(key):
	try:
		return frappe.cache().get_value(key)
	except Exception:
		return None


def _cache_set(key, value):
	try:
		frappe.cache().set_value(key, value, expires_in_sec=CACHE_TTL_S)
	except Exception:
		pass


def _as_datetime(value):
	if isinstance(value, datetime):
		return value
	if isinstance(value, str):
		try:
			return datetime.fromisoformat(value)
		except ValueError:
			return None
	return None


def _track_usage(resp: Any, error: MetaAPIError | None) -> None:
	"""Remember the latest usage and start a pause when Meta says we are close to the limit."""
	try:
		if resp is not None:
			info = parse_usage_headers(getattr(resp, "headers", None))
		else:
			info = {"pct": 0.0, "regain_minutes": 0.0, "sources": {}}
		code = error.code if error else None
		pct = info["pct"]
		if is_rate_limit_code(code):
			pct = max(pct, 100.0)  # the error itself says the limit is hit
		if resp is None and not pct:
			return  # network failure: nothing learned
		if pct or _cache_get(USAGE_KEY) is None:
			_cache_set(USAGE_KEY, {"pct": pct, "at": now_datetime().isoformat(), "sources": info["sources"]})
		if should_pause(pct, code):
			until = now_datetime() + timedelta(minutes=pause_minutes(info["regain_minutes"]))
			current = _as_datetime(_cache_get(PAUSE_KEY))
			if current is None or until > current:
				_cache_set(PAUSE_KEY, until.isoformat())
	except Exception:
		pass  # tracking must never break a Graph call


def paused_until() -> datetime | None:
	until = _as_datetime(_cache_get(PAUSE_KEY))
	return until if until and until > now_datetime() else None


def should_defer(job: str) -> bool:
	"""True when a background READ job should skip this run because Meta limits are near.

	Publishing has priority: ``should_defer("publish")`` is always False.
	"""
	if (job or "").strip().lower() == "publish":
		return False
	return paused_until() is not None


def usage_snapshot() -> dict:
	"""Latest usage percent, the pause deadline and whether we are paused now."""
	usage = _cache_get(USAGE_KEY)
	usage = usage if isinstance(usage, dict) else {}
	until = paused_until()
	return {
		"usage_pct": int(round(_num(usage.get("pct")))),
		"sources": usage.get("sources") or {},
		"updated_at": usage.get("at"),
		"pause_until": until,
		"paused": until is not None,
	}


# --------------------------------------------------------------------------- settings


def _settings():
	return frappe.get_single("Social Account Settings")


def _default_token(settings) -> str:
	return settings.get_password("access_token", raise_exception=False) or ""


# --------------------------------------------------------------------------- logging


def log_call(
	*,
	social_post=None,
	channel="Instagram",
	step=None,
	request_path=None,
	payload=None,
	http_status=None,
	response=None,
	ok=True,
	error_code=None,
	fbtrace_id=None,
	duration_ms=None,
	attempt=None,
):
	"""Write one Publish Log row. Never raises, never stores a token."""
	try:
		resp_text = response if isinstance(response, str) else json.dumps(redact(response), ensure_ascii=False)
		frappe.get_doc(
			{
				"doctype": "Publish Log",
				"social_post": social_post,
				"channel": channel,
				"step": step,
				"request_path": request_path,
				"request_payload": json.dumps(redact(payload), ensure_ascii=False, default=str)[:MAX_LOG_CHARS],
				"http_status": http_status,
				"response": redact(resp_text or "")[:MAX_LOG_CHARS],
				"ok": 1 if ok else 0,
				"error_code": str(error_code) if error_code not in (None, "") else None,
				"fbtrace_id": fbtrace_id,
				"duration_ms": duration_ms,
				"attempt": attempt,
			}
		).insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		try:
			frappe.logger("jarz_social").warning("Publish Log write failed")
		except Exception:
			pass


# --------------------------------------------------------------------------- transport


def _request(
	method,
	path,
	*,
	params=None,
	data=None,
	token=None,
	base=None,
	headers=None,
	as_json=False,
	social_post=None,
	channel="Instagram",
	step=None,
	attempt=None,
	log=True,
):
	settings = _settings()
	token = token or _default_token(settings)
	if not token:
		raise MetaAPIError("Meta access token is not configured in Social Account Settings", code="config")
	url = build_url(path, settings.get("api_version") or DEFAULT_VERSION, base)
	send_headers = {"Authorization": f"Bearer {token}"}
	send_headers.update(headers or {})
	kwargs: dict[str, Any] = {"headers": send_headers, "timeout": TIMEOUT}
	if params:
		kwargs["params"] = encode_form(params)
	if data is not None:
		if as_json:
			kwargs["json"] = data
		else:
			kwargs["data"] = encode_form(data)

	started = time.monotonic()
	resp = None
	error = None
	body: Any = None
	try:
		resp = requests.request(method, url, **kwargs)
	except requests.Timeout:
		error = MetaAPIError("Meta API timed out", code="timeout")
	except requests.RequestException as exc:
		error = MetaAPIError(f"Meta API unreachable: {type(exc).__name__}", code="network")

	if resp is not None:
		try:
			body = resp.json()
		except Exception:
			body = {"raw": (getattr(resp, "text", "") or "")[:500]}
		if resp.status_code >= 400:
			error = parse_error(body, resp.status_code)

	_track_usage(resp, error)
	trace_id = error.fbtrace_id if error else (body.get("fbtrace_id") if isinstance(body, dict) else None)
	if log:
		log_call(
			social_post=social_post,
			channel=channel,
			step=step,
			request_path=f"{method} /{path.lstrip('/')}" if not path.startswith("http") else f"{method} {path}",
			payload=params if method == "GET" else data,
			http_status=getattr(resp, "status_code", None),
			response=body if body is not None else (str(error) if error else ""),
			ok=error is None,
			error_code=(error.code if error else None),
			fbtrace_id=trace_id,
			duration_ms=int((time.monotonic() - started) * 1000),
			attempt=attempt,
		)
	if error:
		raise error
	return body if isinstance(body, dict) else {}


def graph_get(path, params=None, token=None, **kw):
	return _request("GET", path, params=params, token=token, **kw)


def graph_post(path, data=None, token=None, **kw):
	return _request("POST", path, data=data or {}, token=token, **kw)


def graph_delete(path, params=None, token=None, **kw):
	return _request("DELETE", path, params=params, token=token, **kw)
