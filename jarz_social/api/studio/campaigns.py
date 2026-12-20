"""Studio ``campaigns`` endpoints (contract 1.22, CAMPAIGNS_SPEC section 3): one home per shoot topic.

``list``, ``get`` and ``topics`` are reads (the script user may call them); ``create`` and ``update`` are the founder's,
the lead's and the script user's; ``close`` is the founder's and the lead's; ``reopen`` is the founder's. This module
defines a function called ``list`` (the contract name), so it never uses the builtin.
"""

from __future__ import annotations

from datetime import date, datetime

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import campaigns_api as service

WRITE_ROLES = (roles.F, roles.L, roles.V)


@studio_endpoint(roles=roles.PEOPLE)
def list(state: str | None = None, kind: str | None = None, q: str | None = None, cursor: str | None = None, limit: int | None = None):
	return service.list_(state, kind, q, cursor, limit)


@studio_endpoint(roles=roles.PEOPLE)
def get(campaign_id: str | None = None):
	return service.get(campaign_id)


@studio_endpoint(roles=roles.PEOPLE)
def topics():
	return service.topics()


@studio_endpoint(roles=WRITE_ROLES, write=True, idempotent=True)
def create(
	topic: str | None = None,
	kind: str | None = None,
	flavour: str | None = None,
	launch: str | None = None,
	owner: str | None = None,
	drive_folder: str | None = None,
	note: str | None = None,
	month: date | None = None,
	confirm_new: bool | None = None,
	request_id: str = "",
):
	return service.create(topic, kind, flavour, launch, owner, drive_folder, note, month, bool(confirm_new))


@studio_endpoint(roles=WRITE_ROLES, write=True)
def update(campaign_id: str | None = None, fields: Json = None, base_modified: datetime | None = None):
	"""``fields``: any of flavour, launch, owner, drive_folder, note, shoots (a list of shoot ids)."""
	return service.update(campaign_id, fields, base_modified)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def close(campaign_id: str | None = None, mark_rest_not_used: bool | None = None, request_id: str = ""):
	return service.close(campaign_id, bool(mark_rest_not_used))


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def reopen(campaign_id: str | None = None, request_id: str = ""):
	return service.reopen(campaign_id)
