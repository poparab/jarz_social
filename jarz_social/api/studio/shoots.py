"""Studio shoots endpoints (API_CONTRACT 3.8): plan, on-set sync, ticks, notes, prep, share and the public prep page.

The automatic restaging of pieces after a tick is the lifecycle package's job; ``shot_tick`` only calls its hook.
This module defines a function called ``list`` (the contract name), so it never uses the builtin.
"""

from __future__ import annotations

from datetime import date, datetime, time

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import UNSET, Json, provided, studio_endpoint
from jarz_social.services.studio import shoots_api as service

SET_ROLES = (roles.F, roles.L, roles.C)


# ``from`` is a Python keyword, so the wire names from/to arrive as from_date/to_date.
@studio_endpoint(roles=roles.PEOPLE, aliases={"from": "from_date", "to": "to_date"})
def list(
	status: str | None = None,
	from_date: date | None = None,
	to_date: date | None = None,
	include_done: bool = False,
	limit: int | None = None,
	after: str | None = None,
	modified_since: datetime | None = None,
):
	return service.list_shoots(status, from_date, to_date, include_done, limit, after, modified_since)


@studio_endpoint(roles=roles.PEOPLE)
def get(shoot_id: str | None = None):
	return service.get(shoot_id)


@studio_endpoint(roles=roles.PEOPLE, aliases={"from": "from_date"})
def sync(
	modified_since: datetime | None = None,
	from_date: date | None = None,
	limit: int | None = None,
	after: str | None = None,
):
	return service.sync(modified_since, from_date, limit, after)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def create(
	title: str | None = None,
	shoot_date: date | None = None,
	shoot_time: time | None = None,
	place: str | None = None,
	people: str | None = None,
	kit: str | None = None,
	notes: str | None = None,
	assignee: str | None = None,
	assignee_team: str | None = None,
	request_id: str = "",
):
	return service.create(title, shoot_date, shoot_time, place, people, kit, notes, assignee, assignee_team)


@studio_endpoint(roles=roles.LEAD_UP, write=True)
def update(shoot_id: str | None = None, fields: Json = None, base_modified: datetime | None = None):
	return service.update(shoot_id, fields, base_modified)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def shot_set(
	shoot_id: str | None = None,
	shot_id: str | None = None,
	what: str | None = UNSET,
	setup: str | None = UNSET,
	len_s: float | None = UNSET,
	ar: str | None = UNSET,
	en: str | None = UNSET,
	brief: Json = UNSET,
	piece_ids: Json = UNSET,
	sort_order: float | None = UNSET,
	archived: bool | None = UNSET,
	base_modified: datetime | None = None,
	request_id: str = "",
):
	sent = provided(
		what=what, setup=setup, len_s=len_s, ar=ar, en=en, brief=brief, piece_ids=piece_ids,
		sort_order=sort_order, archived=archived,
	)  # fmt: skip
	return service.shot_set(shoot_id, shot_id, sent, base_modified)


@studio_endpoint(roles=SET_ROLES, write=True)
def shot_tick(ticks: Json = None):
	return service.shot_tick(ticks)


@studio_endpoint(roles=SET_ROLES, write=True, idempotent=True)
def shot_note(
	shot_id: str | None = None,
	note: str | None = None,
	base_modified: datetime | None = None,
	request_id: str = "",
):
	return service.shot_note(shot_id, note, base_modified)


@studio_endpoint(roles=SET_ROLES, write=True, idempotent=True)
def prep_tick(task_id: str | None = None, done: bool | None = None, request_id: str = ""):
	return service.prep_tick(task_id, done)


@studio_endpoint(roles=roles.LEAD_UP, write=True)
def share_link(shoot_id: str | None = None, regenerate: bool | None = None):
	return service.share_link(shoot_id, bool(regenerate))


@studio_endpoint(allow_guest=True)
def public_prep(token: str | None = None):
	return service.public_prep(token)
