"""Studio ``inbox`` endpoints, read side (API_CONTRACT 3.3): counts and to_rate. ``to_approve`` is the approval
package's."""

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
