"""Studio ``today`` endpoints (API_CONTRACT 3.2): ``get`` (what waits on me) and the one-off Task endpoints."""

from __future__ import annotations

from datetime import date, datetime, time

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import tasks_api as service
from jarz_social.services.studio import today_api


@studio_endpoint(roles=roles.PEOPLE, personal=True, aliases={"as": "as_"})
def get(date: date | None = None, as_: str | None = None, exclude_format: str | None = None):
	return today_api.get(date, as_, exclude_format)


@studio_endpoint(roles=roles.PEOPLE, personal=True)
def tasks(
	assignee: str | None = None,
	status: str | None = None,
	due_before: date | None = None,
	limit: int | None = None,
	after: str | None = None,
):
	return service.tasks(assignee, status, due_before, limit, after)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def task_create(
	text: str | None = None,
	kind: str | None = None,
	assignee: str | None = None,
	assignee_team: str | None = None,
	due: date | None = None,
	due_time: time | None = None,
	piece_id: str | None = None,
	shoot_id: str | None = None,
	post_id: str | None = None,
	note: str | None = None,
	request_id: str = "",
):
	sent = {
		"text": text, "kind": kind, "assignee": assignee, "assignee_team": assignee_team, "due": due,
		"due_time": due_time, "piece_id": piece_id, "shoot_id": shoot_id, "post_id": post_id, "note": note,
	}  # fmt: skip
	return service.task_create(sent)


@studio_endpoint(roles=roles.LEAD_UP, write=True)
def task_update(task_id: str | None = None, fields: Json = None, base_modified: datetime | None = None):
	return service.task_update(task_id, fields, base_modified)


@studio_endpoint(roles=roles.PEOPLE, write=True, idempotent=True)
def task_tick(
	task_id: str | None = None, done: bool | None = None, skipped: bool | None = None, request_id: str = ""
):
	return service.task_tick(task_id, done, skipped)
