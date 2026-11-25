"""Helpers the ``service`` endpoint group shares (API_CONTRACT 3.18): the write door of ``studio-bot`` and the
Colab uploader.

* ``rows`` reads a list parameter and holds it to the batch cap.
* ``run_rows`` runs one function per row of a bulk upsert inside a savepoint, so one bad row is reported in
  ``skipped`` (``{index, reason}``, the reason starting with the error code) and never costs the other rows.
* ``bot_only`` refuses the uploader what only the bot may add; ``savepoint`` undoes one row's writes.

No rule about pieces, versions, posts or decisions lives here: the group calls the existing services.
"""

from __future__ import annotations

import json
from contextlib import contextmanager

import frappe

from jarz_social.services.studio import actor
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import StudioNotPermittedError, StudioValidationError

# One call carries at most this many rows (the old ``refapi.upsert`` chunked at 150; 200 is the API page cap).
MAX_BATCH = 200
MAX_IDEAS = 50
MAX_LINES = 200


def need(value, field):
	"""A required text or value; blank is a VALIDATION on ``field``."""
	if blank(value):
		raise StudioValidationError(f"{field} is needed.", field=field)
	return value.strip() if isinstance(value, str) else value


def text(value):
	"""Free text as stored: stripped, blank is null."""
	out = None if value is None else str(value).strip()
	return out or None


def choice(value, allowed, field):
	value = text(value)
	if value is not None and value not in allowed:
		raise StudioValidationError(f"{field} must be one of: " + ", ".join(allowed) + ".", field=field)
	return value


def as_object(value, field) -> dict:
	if not isinstance(value, dict):
		raise StudioValidationError(f"{field} must be an object.", field=field)
	return value


def as_list(value, field, empty_ok=True) -> list:
	if value is None:
		value = []
	if not isinstance(value, list):
		raise StudioValidationError(f"{field} must be a list.", field=field)
	if not empty_ok and not value:
		raise StudioValidationError(f"{field} must have at least one entry.", field=field)
	return value


def rows(value, field, cap=MAX_BATCH) -> list:
	"""A non-empty list of objects, at most ``cap`` long."""
	items = as_list(value, field, empty_ok=False)
	if len(items) > cap:
		raise StudioValidationError(f"Send at most {cap} {field} in one call; split the rest into another call.", field=field)
	return items


def json_text(value) -> str | None:
	"""A JSON column value: lists and objects are dumped, blank is null."""
	if value is None or value == "" or value == []:
		return None
	return json.dumps(value, ensure_ascii=False)


def bot_only(extra_what: str = "this") -> None:
	"""The Uploader may add files; anything else of ``version_add`` is the bot's."""
	if not actor.is_service(actor.user_roles()):
		raise StudioNotPermittedError(f"The uploader can only add files, not {extra_what}.")


def reason_of(exc: BaseException) -> str:
	"""``CODE: plain message`` for a row that was refused; an unexpected error never leaks its text."""
	from jarz_social.services.studio.errors import error_for

	_status, envelope, unexpected = error_for(exc)
	body = envelope["error"]
	if unexpected:
		try:
			frappe.log_error(title="Studio service row failed", message=frappe.get_traceback())
		except Exception:
			pass
	return f"{body['code']}: {body['message']}"


@contextmanager
def savepoint(name: str):
	"""Undo the writes of one row when it fails (a no-op where the database has no savepoints, as in the stubs)."""
	db = frappe.db
	make = getattr(db, "savepoint", None)
	if make is not None:
		make(name)
	try:
		yield
	except BaseException:
		back = getattr(db, "rollback", None)
		if make is not None and back is not None:
			try:
				back(save_point=name)
			except Exception:
				pass
		raise
	else:
		release = getattr(db, "release_savepoint", None)
		if make is not None and release is not None:
			try:
				release(name)
			except Exception:
				pass


def run_rows(items, handler) -> dict:
	"""Run ``handler(index, item) -> (id, created)`` for every row; return the contract's ``UpsertSummary``.

	A row that raises is listed in ``skipped`` with ``CODE: message`` and its writes are undone; the others stay."""
	created = updated = 0
	skipped: list[dict] = []
	ids: list[str] = []
	for i, item in enumerate(items):
		try:
			with savepoint(f"svc_row_{i}"):
				name, was_created = handler(i, item)
		except Exception as exc:  # noqa: BLE001 - every refusal becomes a line of the summary
			skipped.append({"index": i, "reason": reason_of(exc)})
			continue
		ids.append(name)
		if was_created:
			created += 1
		else:
			updated += 1
	return {"created": created, "updated": updated, "skipped": skipped, "ids": ids}
