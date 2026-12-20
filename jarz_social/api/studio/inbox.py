"""Studio ``inbox`` endpoints (API_CONTRACT 3.3): counts, to_approve and to_rate."""

from __future__ import annotations

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import studio_endpoint
from jarz_social.services.studio import inbox_api as service


@studio_endpoint(roles=roles.PEOPLE, personal=True)
def counts(exclude_format: str | None = None):
	return service.counts(exclude_format)


@studio_endpoint(roles=roles.PEOPLE, personal=True)
def to_rate(
	limit: int | None = None,
	after: str | None = None,
	kind: str | None = None,
	exclude_format: str | None = None,
	batch: str | None = None,
	format: str | None = None,
	sort: str | None = None,
	rated_by_me: bool | None = None,
	parked: bool | None = None,
	deferred: bool | None = None,
):
	return service.to_rate(limit, after, kind, exclude_format, batch, format, sort, bool(rated_by_me), bool(parked), bool(deferred))


@studio_endpoint(roles=roles.FOUNDER_ONLY, personal=True)
def to_approve(limit: int | None = None, after: str | None = None, scope: str | None = None, exclude_format: str | None = None, campaign: str | None = None):
	return service.to_approve(limit, after, scope, exclude_format, campaign)
