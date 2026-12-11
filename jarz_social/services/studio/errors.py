"""The Studio error family (API_CONTRACT 1.6).

Each class carries the contract's ``code`` and HTTP ``status``. Where the contract names a Frappe base
(ValidationError, PermissionError, DoesNotExistError, TimestampMismatchError) the class subclasses it, so
code that catches the Frappe type still works. ``@studio_endpoint`` turns any of them into the error envelope.
"""

from __future__ import annotations

import html
import re

import frappe


class StudioError:
	"""Mixin: code, HTTP status and the envelope extras. Not an exception by itself."""

	code = "SERVER_ERROR"
	status = 500
	default_message = "Something went wrong."

	def _init_studio(self, message=None, field=None, problems=None, current=None):
		self.message = str(message or self.default_message)
		self.field = field
		self.problems = problems
		self.current = current

	def envelope(self) -> dict:
		return {
			"error": {
				"code": self.code,
				"message": self.message,
				"field": self.field,
				"problems": self.problems,
				"current": self.current,
			}
		}


class StudioValidationError(StudioError, frappe.ValidationError):
	code, status = "VALIDATION", 422
	default_message = "Check the value and try again."

	def __init__(self, message=None, field=None):
		self._init_studio(message, field=field)
		frappe.ValidationError.__init__(self, self.message)


class StudioGateError(StudioError, frappe.ValidationError):
	code, status = "GATE_FAILED", 422
	default_message = "This cannot be done yet."

	def __init__(self, problems, message=None):
		"""``problems``: list of ``{code, message}`` dicts."""
		self._init_studio(message, problems=list(problems or ()))
		frappe.ValidationError.__init__(self, self.message)


class StudioStaleError(StudioError, frappe.TimestampMismatchError):
	code, status = "STALE", 409
	default_message = "This was changed by someone else. The latest version is shown."

	def __init__(self, fresh=None, message=None):
		self._init_studio(message, current=fresh)
		frappe.TimestampMismatchError.__init__(self, self.message)


class StudioAlreadyDoneError(StudioError, frappe.ValidationError):
	code, status = "ALREADY_DONE", 409
	default_message = "This was already done."

	def __init__(self, current=None, message=None):
		self._init_studio(message, current=current)
		frappe.ValidationError.__init__(self, self.message)


class StudioShadowModeError(StudioError, frappe.ValidationError):
	code, status = "SHADOW_MODE", 423
	default_message = "Jarz Studio is in Shadow mode: you can look, but nothing can be changed yet."

	def __init__(self, message=None):
		self._init_studio(message)
		frappe.ValidationError.__init__(self, self.message)


class StudioNotPermittedError(StudioError, frappe.PermissionError):
	code, status = "NOT_PERMITTED", 403
	default_message = "You are not allowed to do this."

	def __init__(self, message=None):
		self._init_studio(message)
		frappe.PermissionError.__init__(self, self.message)


class StudioNotFoundError(StudioError, frappe.DoesNotExistError):
	code, status = "NOT_FOUND", 404
	default_message = "This is no longer there."

	def __init__(self, message=None):
		self._init_studio(message)
		frappe.DoesNotExistError.__init__(self, self.message)


class StudioNotForAdsError(StudioError, frappe.ValidationError):
	"""Contract 1.15: a call on the paid cycle names a piece that is not in For ads (approved, use includes paid, not Rejected)."""

	code, status = "NOT_FOR_ADS", 422
	default_message = "This piece is not ready for ads."

	def __init__(self, message=None, field="piece_id"):
		self._init_studio(message, field=field)
		frappe.ValidationError.__init__(self, self.message)


class StudioReasonRequiredError(StudioError, frappe.ValidationError):
	"""Contract 1.15: a refusal or an edit request without its reason (at least 5 characters)."""

	code, status = "REASON_REQUIRED", 422
	default_message = "Say why."

	def __init__(self, message=None, field="reason"):
		self._init_studio(message, field=field)
		frappe.ValidationError.__init__(self, self.message)


class StudioRemakeFromOriginalError(StudioError, frappe.ValidationError):
	"""Contract 1.15: a remake starts from the competitor original, never from one of our own remakes."""

	code, status = "REMAKE_FROM_ORIGINAL", 422
	default_message = "A remake starts from the competitor original, not from our own remake."

	def __init__(self, message=None, field="reference_id"):
		self._init_studio(message, field=field)
		frappe.ValidationError.__init__(self, self.message)


# ---- any exception -> the error envelope (used by the endpoint decorator and by bulk services) ----------------------

SERVER_MESSAGE = "Something went wrong on our side. Try again in a moment."


def _plain(message) -> str:
	text = re.sub(r"<br\s*/?>", " ", str(message or ""), flags=re.I)
	return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def error_for(exc: BaseException) -> tuple[int, dict, bool]:
	"""``(http_status, envelope, unexpected)`` for any exception."""
	if isinstance(exc, StudioError):
		return exc.status, exc.envelope(), False

	def env(code, message, status, unexpected=False):
		body = {"code": code, "message": message, "field": None, "problems": None, "current": None}
		return status, {"error": body}, unexpected

	msg = _plain(exc)
	if isinstance(exc, frappe.AuthenticationError):
		return env("UNAUTHENTICATED", msg or "Sign in to continue.", 401)
	if isinstance(exc, frappe.PermissionError):
		return env("NOT_PERMITTED", msg or StudioNotPermittedError.default_message, 403)
	# order matters: these are all ValidationError subclasses in Frappe
	if isinstance(exc, frappe.DoesNotExistError):
		return env("NOT_FOUND", "This is no longer there.", 404)
	if isinstance(exc, frappe.TimestampMismatchError):
		return env("STALE", "This was changed by someone else. Reload and try again.", 409)
	if isinstance(exc, frappe.RateLimitExceededError):
		return env("RATE_LIMITED", "Too many requests. Wait a moment and try again.", 429)
	if isinstance(exc, frappe.ValidationError):
		return env("VALIDATION", msg or "Check the value and try again.", 422)
	return env("SERVER_ERROR", SERVER_MESSAGE, 500, unexpected=True)
