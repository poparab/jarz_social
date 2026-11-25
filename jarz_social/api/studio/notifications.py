"""Studio notification endpoints (API_CONTRACT 3.17)."""

from __future__ import annotations

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import notifications as service


# The wire name is ``list``; the function shadows the builtin only inside this module.
@studio_endpoint(roles=roles.PEOPLE, personal=True)
def list(unread_only: bool = False, limit: int | None = None, after: str | None = None):
	return service.list_items(bool(unread_only), limit, after)


@studio_endpoint(roles=roles.PEOPLE, write=True, shadow_ok=True)
def mark_read(ids: Json = None, all: bool = False):
	return service.mark_read(ids, bool(all))


@studio_endpoint(roles=roles.PEOPLE, personal=True)
def unread_count():
	return service.unread_count()
