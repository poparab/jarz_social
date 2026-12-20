"""Studio ideas endpoints (API_CONTRACT 3.4): list, get, propose, update, keep, drop."""

from __future__ import annotations

from datetime import datetime

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import ideas as service


# The wire name is ``list``; the function shadows the builtin only inside this module.
@studio_endpoint(roles=roles.PEOPLE)
def list(
	status: str | None = None,
	source: str | None = None,
	mine: bool = False,
	limit: int | None = None,
	after: str | None = None,
):
	return service.list_items(status, source, bool(mine), limit, after)


@studio_endpoint(roles=roles.PEOPLE)
def get(idea_id: str | None = None):
	return service.get(idea_id)


@studio_endpoint(roles=roles.PEOPLE, write=True, idempotent=True)
def propose(
	title: str | None = None,
	title_ar: str | None = None,
	hook: str | None = None,
	format: str | None = None,
	angle: str | None = None,
	source_reference_id: str | None = None,
	flavour_ids: Json = None,
	request_id: str = "",
):
	return service.propose(title, title_ar, hook, format, angle, source_reference_id, flavour_ids)


@studio_endpoint(roles=roles.PEOPLE, write=True)
def update(idea_id: str | None = None, fields: Json = None, base_modified: datetime | None = None):
	return service.update(idea_id, fields, base_modified)


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def keep(idea_id: str | None = None, assignee: str | None = None, use: str | None = None, campaign: str | None = None, request_id: str = ""):
	return service.keep(idea_id, assignee, use, campaign)


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def drop(idea_id: str | None = None, reason: str | None = None, request_id: str = ""):
	return service.drop(idea_id, reason)
