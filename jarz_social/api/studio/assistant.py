"""Studio assistant endpoints (an extension of API_CONTRACT: ``assistant.*``; the Studio voice assistant, phases 1 to 5).

``bootstrap``, ``interpret``, ``get_request``, ``threads``, ``get_thread``, ``briefing`` and ``discard`` touch only the
caller's own assistant requests and read the Studio, so they are personal reads (they work in Shadow mode, the script
user may not call them). ``confirm`` is the one write: it posts a draft by calling the existing Studio endpoint as the
caller (``_Endpoints.call``), so that endpoint's role gate, Shadow refusal, idempotency and validation apply unchanged.

This module is the only place that calls other endpoint functions (services never do: api/studio/README.md). It builds the
registry the services use to ask "may this person call that endpoint?" and to call it.
"""

from __future__ import annotations

import frappe

from jarz_social.api.studio import (
	calendar,
	decisions,
	ideas,
	inbox,
	paid,
	pieces,
	references,
	results,
	roles,
	shoots,
	today,
	versions,
)
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import actor
from jarz_social.services.studio_assistant import core
from jarz_social.services.studio_assistant import threads as threads_service

_GROUPS = {
	"calendar": calendar,
	"decisions": decisions,
	"ideas": ideas,
	"inbox": inbox,
	"paid": paid,
	"pieces": pieces,
	"references": references,
	"results": results,
	"shoots": shoots,
	"today": today,
	"versions": versions,
}


class _Endpoints:
	"""The Studio endpoints, by ``group.function`` name, called in-process as the session user."""

	@staticmethod
	def function(name: str):
		group, _dot, fn = name.partition(".")
		return getattr(_GROUPS[group], fn)

	def allowed(self, name: str) -> bool:
		"""The endpoint's own role gate (System Manager always passes), read from what its decorator recorded."""
		wanted = getattr(self.function(name), "studio_roles", ())
		if not wanted:
			return True
		have = set(actor.user_roles())
		return actor.SYSTEM_MANAGER in have or bool(have.intersection(wanted))

	def call(self, name: str, **kwargs):
		"""``(result, None)`` or ``(None, error envelope body)``. The wrapper reports a refusal through the response, not an
		exception; it is read and cleared here so it does not become this request's own answer."""
		# Commit first: a refused endpoint rolls the whole transaction back (``_endpoint._fail``), which must never
		# take the caller's own request row (or its attached files) with it.
		frappe.db.commit()
		response = frappe.local.response
		for key in ("error", "http_status_code"):
			response.pop(key, None)
		result = self.function(name)(**kwargs)
		error = response.pop("error", None)
		if error:
			response.pop("http_status_code", None)
			return None, error
		return result, None


REGISTRY = _Endpoints()
PEOPLE = roles.PEOPLE


@studio_endpoint(roles=PEOPLE, personal=True)
def bootstrap(lang: str | None = None):
	return core.bootstrap(frappe.session.user, REGISTRY, lang)


@studio_endpoint(roles=PEOPLE, personal=True)
def interpret(
	text: str | None = None,
	audio_data: str | None = None,
	audio_mime: str | None = None,
	images: Json = None,
	kind: str | None = None,
	thread: str | None = None,
	follow_up_of: str | None = None,
	lang: str | None = None,
):
	return core.interpret(frappe.session.user, REGISTRY, text, audio_data, audio_mime, images, kind, thread, follow_up_of, lang)


@studio_endpoint(roles=PEOPLE, write=True, methods=["POST"])
def confirm(request: str | None = None, draft: Json = None):
	return core.confirm(frappe.session.user, request, draft, REGISTRY)


@studio_endpoint(roles=PEOPLE, personal=True, methods=["POST"])
def discard(request: str | None = None):
	return core.discard(frappe.session.user, request)


@studio_endpoint(roles=PEOPLE, personal=True)
def get_request(request: str | None = None):
	return core.get_request(frappe.session.user, request)


@studio_endpoint(roles=PEOPLE, personal=True)
def threads(limit: int | None = None, start: int | None = None, search: str | None = None):
	return threads_service.list_threads(frappe.session.user, limit or 30, start or 0, search or "")


@studio_endpoint(roles=PEOPLE, personal=True)
def get_thread(thread: str | None = None):
	return core.get_thread(frappe.session.user, thread)


@studio_endpoint(roles=PEOPLE, personal=True)
def briefing(date: str | None = None, lang: str | None = None, kind: str | None = None):
	return core.run_briefing(frappe.session.user, REGISTRY, date, lang, kind)
