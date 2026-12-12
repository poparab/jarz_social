"""Studio media endpoints (API_CONTRACT 3.10): direct-to-S3 uploads and download links."""

from __future__ import annotations

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import media_api as service
from jarz_social.services.studio import media_thumbs

UPLOADERS = (*roles.PEOPLE, roles.V, roles.U)  # contract v1.1: the bot uploads with its own key


@studio_endpoint(roles=UPLOADERS, write=True, idempotent=True)
def begin_upload(
	filename: str | None = None,
	content_type: str | None = None,
	bytes: int | None = None,
	purpose: str | None = None,
	sha256: str | None = None,
	request_id: str = "",
):
	return service.begin_upload(filename, content_type, bytes, purpose, sha256)


@studio_endpoint(roles=UPLOADERS, write=True, idempotent=True)
def complete_upload(
	upload_id: str | None = None,
	parts: Json = None,
	sha256: str | None = None,
	request_id: str = "",
):
	return service.complete_upload(upload_id, parts, sha256)


@studio_endpoint(roles=UPLOADERS, write=True)
def abort_upload(upload_id: str | None = None):
	return service.abort_upload(upload_id)


@studio_endpoint(roles=(roles.V,))
def missing_thumbs(after: str | None = None, limit: int | None = None, kind: str | None = None):
	return media_thumbs.missing_thumbs(after, limit, kind)


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def download_link(media_id: str | None = None, purpose: str | None = None):
	return service.download_link(media_id, purpose)
