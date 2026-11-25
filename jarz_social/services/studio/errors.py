"""The Studio error family (API_CONTRACT 1.6).

Each class carries the contract's ``code`` and HTTP ``status``. Where the contract names a Frappe base
(ValidationError, PermissionError, DoesNotExistError, TimestampMismatchError) the class subclasses it, so
code that catches the Frappe type still works. ``@studio_endpoint`` turns any of them into the error envelope.
"""

from __future__ import annotations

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

