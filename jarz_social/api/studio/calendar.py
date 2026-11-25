"""Studio ``calendar`` endpoints, read side (API_CONTRACT 3.7): range and post_get.

The writes, the hand-post flow, drift and checks belong to the posting package.
"""

from __future__ import annotations

from datetime import date, datetime

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import studio_endpoint
from jarz_social.services.studio import calendar_api as service


@studio_endpoint(roles=roles.PEOPLE, aliases={"from": "from_date", "to": "to_date"})
def range(
	from_date: date | None = None,
	to_date: date | None = None,
	channel: str | None = None,
	status: str | None = None,
	assignee: str | None = None,
	modified_since: datetime | None = None,
):
	return service.range_(from_date, to_date, channel, status, assignee, modified_since)


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def post_get(post_id: str | None = None):
	return service.post_get(post_id)
