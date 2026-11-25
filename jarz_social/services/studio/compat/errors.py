"""The old API's error shape: an HTTP status and ``{"error": "<plain sentence>"}`` (``st_api.py`` returned the text)."""

from __future__ import annotations

from jarz_social.services.studio.errors import StudioError, error_for


class CompatError(Exception):
	"""Raised by a handler to answer with an old-style error."""

	def __init__(self, status: int, message: str):
		super().__init__(message)
		self.status = status
		self.message = message

	def body(self) -> dict:
		return {"error": self.message}


def bad(message: str) -> CompatError:
	return CompatError(400, message)


def not_found(message: str = "not found") -> CompatError:
	return CompatError(404, message)


def refused(what: str, new_way: str) -> CompatError:
	"""A thing the new Studio forbids to a script (approve, veto, stage by hand, rating as a person, deleting...)."""
	return CompatError(403, f"{what} is not done through the old API any more. {new_way}")


def not_carried(path: str) -> CompatError:
	return CompatError(404, "not found")


_STATUS = {"VALIDATION": 400, "GATE_FAILED": 400, "NOT_FOUND": 404, "NOT_PERMITTED": 403, "STALE": 409,
           "ALREADY_DONE": 409, "SHADOW_MODE": 423, "RATE_LIMITED": 429, "UNAUTHENTICATED": 401}  # fmt: skip


def from_exception(exc: BaseException) -> tuple[int, dict, bool]:
	"""``(status, {"error": text}, unexpected)`` for any exception a service raised."""
	if isinstance(exc, CompatError):
		return exc.status, exc.body(), False
	status, envelope, unexpected = error_for(exc)
	err = envelope["error"]
	message = err["message"]
	if isinstance(exc, StudioError) and err.get("problems"):
		message = (message + " " + " ".join(p.get("message", "") for p in err["problems"])).strip()
	return _STATUS.get(err["code"], status), {"error": message}, unexpected
