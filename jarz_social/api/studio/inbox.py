"""Studio ``inbox`` endpoints (API_CONTRACT 3.3): counts, to_approve and to_rate."""

from __future__ import annotations

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import studio_endpoint
from jarz_social.services.studio import inbox_api as service


@studio_endpoint(roles=roles.PEOPLE)
def counts():
	return service.counts()


@studio_endpoint(roles=roles.PEOPLE)
def to_rate(limit: int | None = None, after: str | None = None, kind: str | None = None):
	return service.to_rate(limit, after, kind)


@studio_endpoint(roles=roles.FOUNDER_ONLY)
def to_approve(limit: int | None = None, after: str | None = None):
	return service.to_approve(limit, after)
