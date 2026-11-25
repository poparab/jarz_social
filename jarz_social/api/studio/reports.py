"""Studio reports endpoints (API_CONTRACT 3.14): the index of pages Claude produced."""

from __future__ import annotations

from datetime import date

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import studio_endpoint
from jarz_social.services.studio import reports_api as service


# The wire name is ``list``; ``from`` is a Python keyword, so the wire names from/to arrive as from_date/to_date.
@studio_endpoint(roles=roles.LEAD_UP, aliases={"from": "from_date", "to": "to_date"})
def list(
	kind: str | None = None,
	from_date: date | None = None,
	to_date: date | None = None,
	limit: int | None = None,
	after: str | None = None,
):
	return service.list_items(kind, from_date, to_date, limit, after)


@studio_endpoint(roles=roles.LEAD_UP)
def get(report_id: str | None = None):
	return service.get(report_id)
