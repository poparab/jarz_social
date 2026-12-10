"""Studio asset endpoints (API_CONTRACT 3.9): raw material, customer-content consent, ratings and comments."""

from __future__ import annotations

from datetime import date, datetime

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import assets_api as service


@studio_endpoint(roles=roles.PEOPLE)
def get(asset_id: str | None = None):
	return service.get(asset_id)


@studio_endpoint(roles=roles.PEOPLE, write=True, idempotent=True)
def create(
	media_id: str | None = None,
	kind: str | None = None,
	title: str | None = None,
	flavour_id: str | None = None,
	category: str | None = None,
	tags: Json = None,
	theme: str | None = None,
	note: str | None = None,
	source_ref: str | None = None,
	request_id: str = "",
):
	return service.create(media_id, kind, title, flavour_id, category, tags, theme, note, source_ref)


@studio_endpoint(roles=roles.PEOPLE, write=True)
def update(asset_id: str | None = None, fields: Json = None, base_modified: datetime | None = None):
	return service.update(asset_id, fields, base_modified)


@studio_endpoint(roles=roles.PEOPLE, write=True, idempotent=True)
def set_consent(
	asset_id: str | None = None,
	status: str | None = None,
	who: str | None = None,
	date: date | None = None,
	scope: str | None = None,
	proof_media_id: str | None = None,
	request_id: str = "",
):
	return service.set_consent(asset_id, status, who, date, scope, proof_media_id)


@studio_endpoint(roles=roles.PEOPLE, write=True, idempotent=True)
def mark_used(asset_id: str | None = None, status: str | None = None, note: str | None = None, request_id: str = ""):
	return service.mark_used(asset_id, status, note)


@studio_endpoint(roles=roles.PEOPLE, write=True, idempotent=True)
def rate(asset_id: str | None = None, score: int | None = None, comment: str | None = None, request_id: str = ""):
	return service.rate(asset_id, score, comment)


@studio_endpoint(roles=roles.PEOPLE, write=True, idempotent=True)
def comment(asset_id: str | None = None, body: str | None = None, request_id: str = ""):
	return service.comment(asset_id, body)


# Defined last: the contract's function is called `list`, which hides the builtin in this module from here on.
@studio_endpoint(roles=roles.PEOPLE)
def list(
	kind: str | None = None,
	category: str | None = None,
	flavour_id: str | None = None,
	status: str | None = None,
	uploaded_by: str | None = None,
	consent: str | None = None,
	q: str | None = None,
	include_hidden: bool | None = None,
	limit: int | None = None,
	after: str | None = None,
	exclude_kind: str | None = None,
	exclude_status: str | None = None,
	exclude_format: str | None = None,
	used: bool | None = None,
	mode: str | None = None,
	not_in_piece: bool | None = None,
):
	return service.list_assets(
		kind, category, flavour_id, status, uploaded_by, consent, q, bool(include_hidden), limit, after,
		exclude_kind, exclude_status, exclude_format, used, mode, bool(not_in_piece),
	)  # fmt: skip
