"""Studio ``pieces`` endpoints (API_CONTRACT 3.5), the read side and the plain writes.

``pieces.move`` calls the lifecycle; ``pieces.history`` pages the piece's change log.
"""

from __future__ import annotations

from datetime import date, datetime

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import UNSET, Json, provided, studio_endpoint
from jarz_social.services.studio import origin
from jarz_social.services.studio import pieces_api as service


@studio_endpoint(roles=roles.PEOPLE)
def board(
	assignee: str | None = None,
	format: str | None = None,
	persona: str | None = None,
	situation: str | None = None,
	layer: str | None = None,
	flavour_id: str | None = None,
	q: str | None = None,
	include_parked: bool | None = None,
	limit_per_stage: int | None = None,
	batch: str | None = None,
	week: date | None = None,
	verdict: str | None = None,
	route: str | None = None,
	ready_for_ads: bool | None = None,
	needs_verdict: bool | None = None,
	sort: str | None = None,
	exclude_format: str | None = None,
	mode: str | None = None,
	use: str | None = None,
):
	return service.board(
		assignee, format, persona, situation, layer, flavour_id, q, include_parked, limit_per_stage,
		batch, week, verdict, route, ready_for_ads, needs_verdict, sort, exclude_format, mode, use,
	)  # fmt: skip


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def list(
	stage: str | None = None,
	assignee: str | None = None,
	format: str | None = None,
	q: str | None = None,
	parked: bool | None = None,
	due_before: date | None = None,
	limit: int | None = None,
	after: str | None = None,
	batch: str | None = None,
	situation: str | None = None,
	week: date | None = None,
	verdict: str | None = None,
	route: str | None = None,
	ready_for_ads: bool | None = None,
	needs_verdict: bool | None = None,
	sort: str | None = None,
	exclude_format: str | None = None,
	mode: str | None = None,
	use: str | None = None,
	campaign: str | None = None,
):
	return service.list_(
		stage, assignee, format, q, parked, due_before, limit, after,
		batch, situation, week, verdict, route, ready_for_ads, needs_verdict, sort, exclude_format, mode, use, campaign,
	)  # fmt: skip


@studio_endpoint(roles=roles.PEOPLE)
def this_week(week_start: date | None = None, exclude_format: str | None = None, mode: str | None = None):
	return service.this_week(week_start, exclude_format, mode)


@studio_endpoint(roles=roles.PEOPLE)
def ready(exclude_format: str | None = None, counts_only: bool | None = None, mode: str | None = None):
	"""Deprecated since 1.14 (use ``pieces.library``); kept until 2.0."""
	return service.ready(exclude_format, bool(counts_only), mode)


@studio_endpoint(roles=roles.PEOPLE)
def library(
	flag: str | None = None,
	use: str | None = None,
	format: str | None = None,
	flavour_id: str | None = None,
	q: str | None = None,
	after: str | None = None,
	limit: int | None = None,
	include_rejected: bool | None = None,
	exclude_format: str | None = None,
	lang: str | None = None,
	campaign: str | None = None,
):
	"""The Library (API_CONTRACT 1.14): every finished piece with its usage flags; replaces ``ready`` and ``paid_view``.
	``campaign`` (1.22) keeps the pieces of one campaign."""
	from jarz_social.services.studio import library_api

	return library_api.library(flag, use, format, flavour_id, q, after, limit, bool(include_rejected), exclude_format, lang, campaign)


@studio_endpoint(roles=(roles.F, roles.L))
def paid_view(exclude_format: str | None = None):
	"""Paid mode (API_CONTRACT 1.13, F and L, read only): the creatives for ads in four groups. Deprecated since 1.14 (use
	``pieces.library`` with the flags ``in_ads``, ``ran_before`` and ``ready``); kept until 2.0."""
	from jarz_social.services.studio import paid_view as paid_view_service

	return paid_view_service.paid_view(exclude_format)


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def get(piece_id: str | None = None):
	return service.get(piece_id)


@studio_endpoint(roles=(roles.F, roles.L, roles.C), write=True, idempotent=True)
def create(
	title: str | None = None,
	format: str | None = None,
	title_ar: str | None = None,
	use: str | None = None,
	persona: str | None = None,
	situation: str | None = None,
	layer: str | None = None,
	level: int | None = None,
	series: str | None = None,
	flavour_ids: Json = None,
	no_flavour: bool | None = None,
	assignee: str | None = None,
	assignee_team: str | None = None,
	due_date: date | None = None,
	route: str | None = None,
	lane: str | None = None,
	note: str | None = None,
	campaign: str | None = None,
	idea_group: str | None = None,
	hook_no: str | None = None,
	request_id: str = "",
):
	return service.create(
		{
			"title": title,
			"format": format,
			"title_ar": title_ar,
			"use": use,
			"persona": persona,
			"situation": situation,
			"layer": layer,
			"level": level,
			"series": series,
			"flavour_ids": flavour_ids,
			"no_flavour": no_flavour,
			"assignee": assignee,
			"assignee_team": assignee_team,
			"due_date": due_date,
			"route": route,
			"lane": lane,
			"note": note,
			"campaign": campaign,
			"idea_group": idea_group,
			"hook_no": hook_no,
		}  # fmt: skip
	)


@studio_endpoint(roles=(roles.F, roles.L, roles.C), write=True)
def update(piece_id: str | None = None, fields: Json = None, base_modified: datetime | None = None):
	"""``fields``: any of title, title_ar, use, series, persona, situation, layer, level, flavour_ids, no_flavour, launch_id, route,
	lane, batch, due_date, own_text, ad_copy, note, why, angle, hook, script (object: length, opening, screen_ar, screen_en, block,
	holds, notes, lines), campaign, idea_group, hook_no. ``angle`` and ``hook`` (1.15, listed here from 1.16) are blank or one of
	the fixed lists (``paid_cycle.ANGLES``, ``HOOK_TYPES``); anything else is VALIDATION on ``fields``. ``campaign`` (1.22) moves
	the piece to another open campaign (founder, lead; never blank); ``idea_group`` is the idea a hook belongs to and
	``hook_no`` is ``h1``, ``h2``, ``h3``."""
	return service.update(piece_id, fields, base_modified)


@studio_endpoint(roles=roles.LEAD_UP, write=True)
def assign(
	piece_id: str | None = None,
	assignee: str | None = UNSET,
	assignee_team: str | None = UNSET,
	due_date: date | None = UNSET,
	base_modified: datetime | None = None,
):
	return service.assign(
		piece_id, provided(assignee=assignee, assignee_team=assignee_team, due_date=due_date), base_modified
	)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def reject(piece_id: str | None = None, reason: str | None = None, request_id: str = ""):
	return service.reject(piece_id, reason)


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def unreject(piece_id: str | None = None, reason: str | None = None, request_id: str = ""):
	return service.unreject(piece_id, reason)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def park(piece_id: str | None = None, reason: str | None = None, request_id: str = ""):
	return service.park(piece_id, reason)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def unpark(piece_id: str | None = None, request_id: str = ""):
	return service.unpark(piece_id)


@studio_endpoint(roles=(roles.F, roles.L, roles.C), write=True, idempotent=True)
def move(
	piece_id: str | None = None,
	to: str | None = None,
	reason: str | None = None,
	skip_shoot_reason: str | None = None,
	base_modified: datetime | None = None,
	request_id: str = "",
):
	return service.move(piece_id, to, reason, skip_shoot_reason, base_modified)


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def history(piece_id: str | None = None, limit: int | None = None, after: str | None = None):
	return service.history(piece_id, limit, after)


@studio_endpoint(roles=(roles.F, roles.L, roles.V), write=True, idempotent=True)
def variation_from(
	piece_id: str | None = None, brief: str | None = None, use: str | None = None, request_id: str = ""
):
	"""A new Idea made from a piece, usually a winner (contract 1.15): it records its parent and copies the format, flavour,
	angle and persona. ``brief`` says what changes."""
	return origin.variation_from(piece_id, brief, use)
