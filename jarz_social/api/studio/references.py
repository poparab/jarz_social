"""Studio references endpoints (API_CONTRACT 3.11): references, their notes and links, competitors."""

from __future__ import annotations

from datetime import datetime

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import UNSET, provided, studio_endpoint
from jarz_social.services.studio import origin
from jarz_social.services.studio import references_api as service
from jarz_social.services.studio import references_people as people

READERS = roles.PEOPLE_AND_BOT
MOVERS = (roles.F, roles.L, roles.C)  # may change a status and add a note


# The wire name is ``list``; the function shadows the builtin only inside this module.
@studio_endpoint(roles=READERS)
def list(
	status: str | None = None,
	competitor_key: str | None = None,
	src_type: str | None = None,
	media_type: str | None = None,
	remake: str | None = None,
	feasibility: str | None = None,
	q: str | None = None,
	sort: str | None = None,
	limit: int | None = None,
	after: str | None = None,
):
	return service.list_items(
		status, competitor_key, src_type, media_type, remake, feasibility, q, sort, limit, after
	)


@studio_endpoint(roles=READERS)
def get(reference_id: str | None = None):
	return service.get(reference_id)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def create(
	reference_id: str | None = None,
	title: str | None = None,
	brand: str | None = None,
	url: str | None = None,
	media_type: str | None = None,
	src_type: str | None = None,
	image_media_id: str | None = None,
	text: str | None = None,
	why: str | None = None,
	take: str | None = None,
	market: str | None = None,
	competitor_key: str | None = None,
	request_id: str = "",
):
	return service.create(
		reference_id, title, brand, url, media_type, src_type, image_media_id, text, why, take, market, competitor_key
	)


@studio_endpoint(roles=MOVERS, write=True, idempotent=True)
def update_status(
	reference_id: str | None = None,
	status: str | None = None,
	note: str | None = None,
	shot_id: str | None = None,
	base_modified: datetime | None = None,
	request_id: str = "",
):
	return service.update_status(reference_id, status, note, shot_id, base_modified)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def link(
	reference_id: str | None = None,
	shot_id: str | None = None,
	piece_id: str | None = None,
	unlink: bool = False,
	grade: str | None = None,
	request_id: str = "",
):
	return service.link(reference_id, shot_id, piece_id, bool(unlink), grade)


@studio_endpoint(roles=MOVERS, write=True, idempotent=True)
def note(reference_id: str | None = None, text: str | None = None, request_id: str = ""):
	return service.note(reference_id, text)


@studio_endpoint(roles=READERS)
def competitors(
	competitor_group: str | None = None,
	market: str | None = None,
	status: str | None = None,
	q: str | None = None,
	limit: int | None = None,
	after: str | None = None,
):
	return service.competitors(competitor_group, market, status, q, limit, after)


@studio_endpoint(roles=READERS)
def competitor_get(key: str | None = None):
	return service.competitor_get(key)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def competitor_add(
	name: str | None = None,
	ig_handle: str | None = None,
	adlib_url: str | None = None,
	market: str | None = None,
	note: str | None = None,
	request_id: str = "",
):
	return people.competitor_add(name, ig_handle, adlib_url, market, note)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def competitor_remove(key: str | None = None, reason: str | None = None, request_id: str = ""):
	return people.competitor_remove(key, reason)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def competitor_restore(key: str | None = None, request_id: str = ""):
	return people.competitor_restore(key)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def set_feasibility(
	reference_id: str | None = None,
	feasibility: str | None = None,
	make: str | None = UNSET,
	block: str | None = UNSET,
	base_modified: datetime | None = None,
	request_id: str = "",
):
	return people.set_feasibility(reference_id, feasibility, provided(make=make, block=block), base_modified)


@studio_endpoint(roles=(roles.F, roles.L, roles.V), write=True, idempotent=True)
def remake(
	reference_id: str | None = None,
	why_it_won: str | None = None,
	brief: str | None = None,
	use: str | None = None,
	request_id: str = "",
):
	"""A new Idea remade from a competitor reference (contract 1.15): ``why_it_won`` is required and stays on the piece. A reference
	that is itself one of our remakes is refused with REMAKE_FROM_ORIGINAL."""
	return origin.remake(reference_id, why_it_won, brief, use)
