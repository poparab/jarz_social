"""Studio ``review`` endpoints (API_CONTRACT 1.14, restructure C): the one workspace for what waits on a person.

``queue`` lists one of the four queues (approve, decisions, ideas, rate) with the counts of all four; ``item`` is the
one read for the middle and right columns of a version. Both are reads: Approve, Send back and Clear stay
``versions.approve``, ``versions.fix`` and ``versions.clear_review``.
"""

from __future__ import annotations

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import studio_endpoint
from jarz_social.services.studio import review_api as service


@studio_endpoint(roles=roles.PEOPLE, personal=True)
def queue(
	queue: str | None = None,
	after: str | None = None,
	limit: int | None = None,
	sort: str | None = None,
	batch: str | None = None,
	format: str | None = None,
	flavour_id: str | None = None,
	exclude_format: str | None = None,
	rated_by_me: bool | None = None,
	parked: bool | None = None,
	campaign: str | None = None,
):
	return service.queue(queue, after, limit, sort, batch, format, flavour_id, exclude_format, bool(rated_by_me), bool(parked), campaign)


@studio_endpoint(roles=roles.PEOPLE, personal=True)
def item(
	version_id: str | None = None,
	queue: str | None = None,
	sort: str | None = None,
	batch: str | None = None,
	format: str | None = None,
	flavour_id: str | None = None,
	exclude_format: str | None = None,
	rated_by_me: bool | None = None,
	parked: bool | None = None,
	campaign: str | None = None,
):
	return service.item(version_id, queue, sort, batch, format, flavour_id, exclude_format, bool(rated_by_me), bool(parked), campaign)
