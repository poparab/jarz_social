"""Studio ``paid`` endpoints (API_CONTRACT 3.12): overview, round_get, round_set, ad_set_state, queue_add,
queue_remove, queue_reorder, results (contract 1.9). The Marketing Lead runs paid (contract 1.8; the Founder may still write but reads results in the app)."""

from __future__ import annotations

from datetime import date, datetime

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import UNSET, Json, provided, studio_endpoint
from jarz_social.services.studio import paid_api as service
from jarz_social.services.studio import paid_cycle
from jarz_social.services.studio import paid_results


@studio_endpoint(roles=roles.LEAD_UP)
def overview():
	return service.overview()


@studio_endpoint(roles=roles.LEAD_UP)
def round_get(round_code: str | None = None):
	return service.round_get(round_code)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def round_set(
	round_code: str | None = None,
	launch_date: date | None = None,
	title: str | None = UNSET,
	note: str | None = UNSET,
	request_id: str = "",
):
	return service.round_set(round_code, launch_date, provided(title=title, note=note))


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def ad_set_state(
	ad_id: str | None = None,
	round_code: str | None = UNSET,
	state: str | None = UNSET,
	note: str | None = UNSET,
	base_modified: datetime | None = None,
	request_id: str = "",
):
	return service.ad_set_state(ad_id, provided(round_code=round_code, state=state, note=note), base_modified)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def queue_add(version_id: str | None = None, note: str | None = None, request_id: str = ""):
	return service.queue_add(version_id, note)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def queue_remove(ad_id: str | None = None, request_id: str = ""):
	return service.queue_remove(ad_id)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def queue_reorder(ad_ids: Json = None, request_id: str = ""):
	return service.queue_reorder(ad_ids)


@studio_endpoint(roles=roles.LEAD_UP)
def results(since: date | None = None, campaign: str | None = None):
	"""What ran in paid and what it did (read-only): the Meta ads, per campaign, from the daily rows."""
	return paid_results.results(since, campaign)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def creative_decide(
	piece_id: str | None = None, decision: str | None = None, reason: str | None = None, request_id: str = ""
):
	"""Ali's call on a creative in For ads (contract 1.15): ``take`` (joins the queue, every format), ``refuse`` (leaves For ads,
	the founder gets a Decisions line) or ``ask_edit`` (back to To edit until a new version is approved). F and L, never V or C."""
	return paid_cycle.decide(piece_id, decision, reason)
