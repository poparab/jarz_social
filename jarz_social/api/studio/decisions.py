"""Studio decisions endpoints (API_CONTRACT 3.15): list, get, answer."""

from __future__ import annotations

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import studio_endpoint
from jarz_social.services.studio import decisions_api as service


# The wire name is ``list``; the function shadows the builtin only inside this module.
@studio_endpoint(roles=roles.LEAD_UP)
def list(
	status: str | None = None, report_id: str | None = None, limit: int | None = None, after: str | None = None
):
	return service.list_items(status, report_id, limit, after)


@studio_endpoint(roles=(*roles.LEAD_UP, roles.V))
def get(decision_id: str | None = None):
	return service.get(decision_id)


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def answer(
	decision_id: str | None = None,
	option_index: int | None = None,
	note: str | None = None,
	text: str | None = None,
	request_id: str = "",
):
	return service.answer(decision_id, option_index, note, text)
