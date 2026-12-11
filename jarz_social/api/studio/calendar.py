"""Studio ``calendar`` endpoints (API_CONTRACT 3.7): the reads (range, post_get, ready_to_post, drift, checks) and
the writes (post_set, post_move, post_wont_post, post_mark_posted, post_retry, frame_set, actual_match,
actual_ignore). Thin: the role, the parse, one service call; the rules are in ``services/studio/calendar_*``.
"""

from __future__ import annotations

from datetime import date, datetime

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import UNSET, provided, studio_endpoint
from jarz_social.services.studio import calendar_api as service
from jarz_social.services.studio import calendar_changes as changes_service
from jarz_social.services.studio import calendar_drift as drift_service
from jarz_social.services.studio import calendar_posting as posting
from jarz_social.services.studio import calendar_report as report
from jarz_social.services.studio import post_approval


@studio_endpoint(roles=roles.PEOPLE, aliases={"from": "from_date", "to": "to_date"})
def range(
	from_date: date | None = None,
	to_date: date | None = None,
	channel: str | None = None,
	status: str | None = None,
	assignee: str | None = None,
	modified_since: datetime | None = None,
	exclude_format: str | None = None,
):
	return service.range_(from_date, to_date, channel, status, assignee, modified_since, exclude_format)


@studio_endpoint(roles=roles.PEOPLE)
def changes(days: int | None = None):
	return changes_service.changes(days)


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def post_get(post_id: str | None = None):
	return service.post_get(post_id)


@studio_endpoint(roles=(roles.F, roles.L, roles.S), write=True, idempotent=True)
def post_set(
	post_id: str | None = None,
	piece_id: str | None = None,
	version_id: str | None = None,
	channel: str | None = None,
	slot_time: datetime | None = None,
	caption: str | None = UNSET,
	lang: str | None = UNSET,
	caption_ar: str | None = UNSET,
	caption_en: str | None = UNSET,
	posting_mode: str | None = None,
	post_how: str | None = UNSET,
	moment_id: str | None = UNSET,
	moment_offset_days: int | None = UNSET,
	assignee: str | None = UNSET,
	assignee_team: str | None = UNSET,
	note: str | None = UNSET,
	base_modified: datetime | None = None,
	request_id: str = "",
):
	sent = {"piece_id": piece_id, "version_id": version_id, "channel": channel, "slot_time": slot_time, "posting_mode": posting_mode}
	given = {k: v for k, v in sent.items() if v is not None}
	given.update(  # "not sent" leaves a field alone, "sent as null" clears it
		provided(
			caption=caption, lang=lang, caption_ar=caption_ar, caption_en=caption_en, post_how=post_how, moment_id=moment_id, moment_offset_days=moment_offset_days,
			assignee=assignee, assignee_team=assignee_team, note=note,
		)
	)  # fmt: skip
	return posting.post_set(post_id, given, base_modified)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def post_move(post_id: str | None = None, slot_time: datetime | None = None, base_modified: datetime | None = None, request_id: str = ""):
	return posting.post_move(post_id, slot_time, base_modified)


@studio_endpoint(roles=(roles.F, roles.L, roles.S), write=True, idempotent=True)
def post_wont_post(post_id: str | None = None, reason: str | None = None, request_id: str = ""):
	return posting.post_wont_post(post_id, reason)


@studio_endpoint(roles=(roles.F, roles.L, roles.S), write=True, idempotent=True)
def post_mark_posted(post_id: str | None = None, link: str | None = None, request_id: str = ""):
	return posting.post_mark_posted(post_id, link)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def post_retry(post_id: str | None = None, request_id: str = ""):
	return posting.post_retry(post_id)


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def post_approve_all(post_id: str | None = None, base_modified: datetime | None = None, request_id: str = ""):
	return post_approval.post_approve_all(post_id, base_modified)


@studio_endpoint(roles=(roles.F, roles.L, roles.S), write=True, idempotent=True)
def frame_set(post_id: str | None = None, position: int | None = None, status: str | None = None, reason: str | None = None, request_id: str = ""):
	return posting.frame_set(post_id, position, status, reason)


@studio_endpoint(roles=(roles.F, roles.L, roles.S), personal=True)
def ready_to_post(assignee: str | None = None, limit: int | None = None, after: str | None = None):
	return drift_service.ready_to_post(assignee, limit, after)


@studio_endpoint(roles=roles.PEOPLE)
def drift(days: int | None = None):
	return drift_service.drift(days)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def actual_match(actual_id: str | None = None, post_id: str | None = None, request_id: str = ""):
	return drift_service.actual_match(actual_id, post_id)


@studio_endpoint(roles=roles.LEAD_UP, write=True, idempotent=True)
def actual_ignore(actual_id: str | None = None, request_id: str = ""):
	return drift_service.actual_ignore(actual_id)


@studio_endpoint(roles=roles.LEAD_UP)
def checks(days: int | None = None):
	return report.checks(days)
