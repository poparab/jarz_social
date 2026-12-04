"""The one decorator every Studio endpoint wears (API_CONTRACT 1.1, 1.4, 1.6).

    @studio_endpoint(roles=(actor.FOUNDER,), write=True, idempotent=True)
    def rule_set(rule_key: str, value: float, valid_from: date, note: str = "", request_id: str = ""):
        ...

It wraps ``frappe.whitelist`` and, in this order: refuses a guest (UNAUTHENTICATED) and a caller without one of
``roles`` (NOT_PERMITTED; System Manager always passes); for ``write=True`` refuses while Studio is in Shadow
mode (SHADOW_MODE); renames ``aliases``, parses JSON-string arguments and coerces ints, floats, bools, dates
and times from the function's type hints; for ``idempotent=True`` replays the first result of the same
(user, function, ``request_id``) for 24 hours. Every failure becomes the contract's error envelope with its
HTTP status; the function then returns ``None``, so the body holds ``error`` and no ``message``.
"""

from __future__ import annotations

import functools
import hashlib
import html
import inspect
import json
import re
import types
import typing
from datetime import date, datetime, time

import frappe

from jarz_social.services.studio import actor, settings, text, words
from jarz_social.services.studio.errors import (  # noqa: F401  error_for / SERVER_MESSAGE are re-exported for the API
	SERVER_MESSAGE,
	StudioError,
	StudioNotPermittedError,
	StudioValidationError,
	error_for,
)
from jarz_social.services.studio.timefmt import cairo_naive

IDEMPOTENCY_SECONDS = 24 * 60 * 60
MAX_REQUEST_ID = 64


class _Unset:
	"""Default for an optional write parameter where "not sent" differs from "sent as null" (null clears)."""

	def __repr__(self):
		return "UNSET"

	def __bool__(self):
		return False


UNSET = _Unset()


def provided(**values) -> dict:
	"""The entries of ``values`` that the client actually sent (not ``UNSET``)."""
	return {k: v for k, v in values.items() if v is not UNSET}


class Json:
	"""Type hint for a contract ``json`` parameter: a JSON string, or an already-decoded list or object."""


# ---- errors -> envelope ----------------------------------------------------------------------


def _fail(exc: BaseException, fn_name: str):
	status, envelope, unexpected = error_for(exc)
	try:
		frappe.db.rollback()  # the request would otherwise commit what the failed call already wrote
	except Exception:
		pass
	if unexpected:
		try:
			frappe.log_error(title=f"Studio API {fn_name}", message=frappe.get_traceback())
		except Exception:
			pass
	response = frappe.local.response
	response["http_status_code"] = status
	response["error"] = envelope["error"]
	return None


# ---- argument coercion -----------------------------------------------------------------------


def _strip_optional(hint):
	origin = typing.get_origin(hint)
	if origin is typing.Union or origin is types.UnionType:
		rest = [a for a in typing.get_args(hint) if a is not type(None)]
		if len(rest) == 1:
			return _strip_optional(rest[0])
	return hint


def _blank(value) -> bool:
	return value is None or (isinstance(value, str) and not value.strip())


def coerce(name: str, value, hint):
	"""One argument, by its type hint. Raises ``StudioValidationError(field=name)`` when it cannot be read."""
	hint = _strip_optional(hint)

	def bad(what):
		return StudioValidationError(f"{name} must be {what}.", field=name)

	if hint is Json or hint in (list, dict) or typing.get_origin(hint) in (list, dict):
		if isinstance(value, str):
			if _blank(value):
				return None
			try:
				value = json.loads(value)
			except ValueError:
				raise bad("valid JSON") from None
		want = typing.get_origin(hint) or hint
		if want in (list, dict) and value is not None and not isinstance(value, want):
			raise bad("a list" if want is list else "an object")
		return value
	if hint in (int, float, bool, date, datetime, time) and _blank(value):
		return None
	if hint is bool:
		if isinstance(value, bool):
			return value
		s = str(value).strip().lower()
		if s in ("true", "1"):
			return True
		if s in ("false", "0"):
			return False
		raise bad("true or false")
	if hint is int:
		if isinstance(value, bool):
			raise bad("a whole number")
		try:
			f = float(value)
		except (TypeError, ValueError):
			raise bad("a whole number") from None
		if f != int(f):
			raise bad("a whole number")
		return int(f)
	if hint is float:
		if isinstance(value, bool):
			raise bad("a number")
		try:
			return float(value)
		except (TypeError, ValueError):
			raise bad("a number") from None
	if hint is datetime:
		if isinstance(value, datetime):
			return cairo_naive(value)
		try:
			return cairo_naive(datetime.fromisoformat(str(value).strip().replace("Z", "+00:00")))
		except ValueError:
			raise bad("a date and time like 2026-11-25T14:05:00+02:00") from None
	if hint is date:
		if isinstance(value, datetime):
			return value.date()
		if isinstance(value, date):
			return value
		try:
			return date.fromisoformat(str(value).strip()[:10])
		except ValueError:
			raise bad("a date like 2026-11-25") from None
	if hint is time:
		if isinstance(value, time):
			return value
		try:
			return time.fromisoformat(str(value).strip())
		except ValueError:
			raise bad("a time like 09:00") from None
	return value


# ---- idempotency -----------------------------------------------------------------------------


def _params_hash(arguments: dict) -> str:
	rest = {k: v for k, v in arguments.items() if k != "request_id"}
	return hashlib.sha256(json.dumps(rest, sort_keys=True, default=str).encode()).hexdigest()


def _idem_key(fn, request_id: str) -> str:
	module = fn.__module__.rsplit(".", 1)[-1]
	return "|".join(("studio_idem", str(frappe.session.user), f"{module}.{fn.__name__}", request_id))


def _has_var_kw(sig: inspect.Signature) -> bool:
	return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


# ---- the decorator ---------------------------------------------------------------------------


def studio_endpoint(
	roles=(), write=False, idempotent=False, allow_guest=False, aliases=None, personal=False, shadow_ok=False,
	methods=None
):
	"""See the module docstring. ``aliases`` maps a wire name that is not a Python name (``from``) to a parameter.

	``personal=True`` marks a call that answers "mine" (my Today, my Inbox, my notifications, my settings, my help
	flags). Contract v1.1: the script user (role V) may call every READ endpoint except the personal ones, so a read
	that is not ``write`` and not ``personal`` gets V added to its roles here. A write never gets V this way.

	``shadow_ok=True`` (with ``write=True``) lets a write that only changes the caller's own preferences or read marks
	run while the Studio is in Shadow mode; it is still role-checked. Never for a write that changes Studio content."""
	roles = tuple(roles or ())
	if roles and not write and not personal and actor.SERVICE not in roles:
		roles += (actor.SERVICE,)
	aliases = dict(aliases or {})

	def decorate(fn):
		sig = inspect.signature(fn)
		if idempotent and "request_id" not in sig.parameters:
			raise TypeError(f"{fn.__name__}: an idempotent endpoint must declare a request_id parameter")
		try:
			hints = typing.get_type_hints(fn)
		except Exception:
			hints = {}

		@functools.wraps(fn)
		def wrapper(*args, **kwargs):
			try:
				if frappe.session.user == "Guest" and not allow_guest:
					raise frappe.AuthenticationError("Sign in to continue.")
				if roles:
					have = set(actor.user_roles())
					if actor.SYSTEM_MANAGER not in have and not have.intersection(roles):
						raise StudioNotPermittedError()
				if write and not shadow_ok:
					settings.assert_live()
				lang = words.caller_lang()  # the language the lines of this answer come out in
				for wire, target in aliases.items():
					if wire in kwargs and target not in kwargs:
						kwargs[target] = kwargs.pop(wire)
				if not _has_var_kw(sig):
					kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
				bound = sig.bind_partial(*args, **kwargs)
				for name in list(bound.arguments):
					kind = sig.parameters[name].kind
					if name in hints and kind not in (
						inspect.Parameter.VAR_KEYWORD,
						inspect.Parameter.VAR_POSITIONAL,
					):
						bound.arguments[name] = coerce(name, bound.arguments[name], hints[name])
				if write:  # one rule at the entry point: typed "<Two words>" is stored whole (services/studio/text.py)
					for name, value in list(bound.arguments.items()):
						bound.arguments[name] = text.plain_deep(value)
				key = digest = None
				if idempotent:
					request_id = str(bound.arguments.get("request_id") or "").strip()
					if not request_id or len(request_id) > MAX_REQUEST_ID:
						raise StudioValidationError(
							"A request_id of 1 to 64 characters is needed so a retry cannot repeat this.",
							field="request_id",
						)
					bound.arguments["request_id"] = request_id
					key, digest = _idem_key(fn, request_id), _params_hash(bound.arguments)
					stored = frappe.cache().get_value(key)
					if stored is not None:
						if stored.get("hash") != digest:
							raise StudioValidationError(
								"This request_id was already used with different values.", field="request_id"
							)
						return words.localize(stored.get("result"), lang)
				result = fn(*bound.args, **bound.kwargs)
				if idempotent:
					frappe.cache().set_value(
						key, {"hash": digest, "result": result}, expires_in_sec=IDEMPOTENCY_SECONDS
					)
				# the lines the server worded (``words.Line``) come out in the caller's language; text a person wrote is
				# returned as written (services/studio/words/)
				return words.localize(result, lang)
			except Exception as exc:
				return _fail(exc, fn.__name__)

		if aliases and not _has_var_kw(sig):
			# Frappe passes only the arguments the signature names; the aliased wire names must get through.
			params = [*sig.parameters.values(), inspect.Parameter("kwargs", inspect.Parameter.VAR_KEYWORD)]
			wrapper.__signature__ = sig.replace(parameters=params)
		wrapper.studio_roles = roles
		wrapper.studio_write = write
		wrapper.studio_personal = personal
		wrapper.studio_shadow_ok = shadow_ok
		wrapper.studio_methods = list(methods) if methods else None
		if methods:
			return frappe.whitelist(allow_guest=allow_guest, methods=list(methods))(wrapper)
		return frappe.whitelist(allow_guest=allow_guest)(wrapper)

	return decorate
