"""Studio ``versions`` endpoints (API_CONTRACT 3.6): get, add, rate, comment, comments.

approve, fix, clear_review, ratings and set_meta belong to the approval package.
"""

from __future__ import annotations

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import versions_api as service

WRITERS = (roles.F, roles.L, roles.C, roles.S)


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def get(version_id: str | None = None):
	return service.get(version_id)


@studio_endpoint(roles=WRITERS, write=True, idempotent=True)
def add(
	piece_id: str | None = None,
	kind: str | None = None,
	media_ids: Json = None,
	langs: Json = None,
	frames: Json = None,
	title: str | None = None,
	rate_prompt: str | None = None,
	tags: Json = None,
	request_id: str = "",
):
	return service.add(piece_id, kind, media_ids, langs, frames, title, rate_prompt, tags)


@studio_endpoint(roles=WRITERS, write=True, idempotent=True)
def rate(
	version_id: str | None = None, score: int | None = None, comment: str | None = None, request_id: str = ""
):
	return service.rate(version_id, score, comment)


@studio_endpoint(roles=WRITERS, write=True, idempotent=True)
def comment(
	version_id: str | None = None, body: str | None = None, frame: int | None = None, request_id: str = ""
):
	return service.comment(version_id, body, frame)


@studio_endpoint(roles=WRITERS)
def comments(
	version_id: str | None = None,
	frame: int | None = None,
	limit: int | None = None,
	after: str | None = None,
):
	return service.comments(version_id, frame, limit, after)
