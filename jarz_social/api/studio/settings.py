"""Studio settings endpoints (API_CONTRACT 3.16): options, rules, flavours, claims, moments, people, my notifications."""

from __future__ import annotations

from datetime import date, datetime, time

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import UNSET, Json, provided, studio_endpoint
from jarz_social.services.studio import settings_api as service


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def options():
	return service.options()


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def rules(q: str | None = None):
	return service.rules(q)


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def rule_set(
	rule_key: str | None = None,
	value: float | None = None,
	valid_from: date | None = None,
	note: str = "",
	request_id: str = "",
):
	return service.rule_set(rule_key, value, valid_from, note)


@studio_endpoint(roles=roles.LEAD_UP)
def requirements():
	return service.requirements()


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def requirement_set(
	requirement_id: str | None = None,
	from_stage: str | None = None,
	format: str | None = None,
	use: str | None = None,
	field: str | None = None,
	mode: str | None = None,
	valid_from: date | None = None,
	note: str | None = None,
	archived: bool | None = None,
	scope: str | None = None,
	request_id: str = "",
):
	return service.requirement_set(requirement_id, from_stage, format, use, field, mode, valid_from, note, archived, scope)


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def flavours():
	return service.flavours()


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def flavour_set(
	flavour_id: str | None = None,
	status: str | None = UNSET,
	available_from: date | None = UNSET,
	available_to: date | None = UNSET,
	item_code: str | None = UNSET,
	note: str | None = UNSET,
	keywords: Json = UNSET,
	base_modified: datetime | None = None,
	request_id: str = "",
):
	sent = provided(
		status=status,
		available_from=available_from,
		available_to=available_to,
		item_code=item_code,
		note=note,
		keywords=keywords,
	)
	return service.flavour_set(flavour_id, sent, base_modified)


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def claims(limit: int | None = None, after: str | None = None, status: str | None = None):
	return service.claims(limit, after, status)


# ``from`` is a Python keyword, so the wire names from/to arrive as from_date/to_date.
@studio_endpoint(roles=roles.PEOPLE_AND_BOT, aliases={"from": "from_date", "to": "to_date"})
def moments(from_date: date | None = None, to_date: date | None = None, kind: str | None = None):
	return service.moments(from_date, to_date, kind)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def moment_set(
	moment_id: str | None = None,
	kind: str | None = UNSET,
	title: str | None = UNSET,
	date: date | None = UNSET,
	end_date: date | None = UNSET,
	parent_moment_id: str | None = UNSET,
	offset_days: int | None = UNSET,
	flavour_id: str | None = UNSET,
	assignee: str | None = UNSET,
	note: str | None = UNSET,
	reveal_time: time | None = UNSET,
	launch_stage: str | None = UNSET,
	label: str | None = UNSET,
	name_rule: bool | None = UNSET,
	approved_lines: Json = UNSET,
	base_modified: datetime | None = None,
	request_id: str = "",
):
	sent = provided(
		kind=kind,
		title=title,
		date=date,
		end_date=end_date,
		parent_moment_id=parent_moment_id,
		offset_days=offset_days,
		flavour_id=flavour_id,
		assignee=assignee,
		note=note,
		reveal_time=reveal_time,
		launch_stage=launch_stage,
		label=label,
		name_rule=name_rule,
		approved_lines=approved_lines,
	)
	return service.moment_set(moment_id or None, sent, base_modified)


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def people():
	return service.people()


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def person_set(person_key: str | None = None, fields: Json = None, request_id: str = ""):
	return service.person_set(person_key, fields)


@studio_endpoint(roles=roles.PEOPLE, personal=True)
def my_notifications():
	return service.my_notifications()


@studio_endpoint(roles=roles.PEOPLE, write=True, shadow_ok=True)
def set_my_notifications(
	quiet_from: time | None = UNSET,
	quiet_to: time | None = UNSET,
	digest_enabled: bool | None = UNSET,
	digest_time: time | None = UNSET,
	lang: str | None = UNSET,
):
	return service.set_my_notifications(
		provided(
			quiet_from=quiet_from,
			quiet_to=quiet_to,
			digest_enabled=digest_enabled,
			digest_time=digest_time,
			lang=lang,
		)
	)
