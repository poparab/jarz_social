"""Share and save, as an extension group (not in contract 1.13; it awaits the next contract bump, like ``assistant``).

``share.file`` answers with the file's bytes, not the JSON envelope: the web app needs a Blob for the device share
sheet (``navigator.share({files})``) and for a real file download, and CloudFront and S3 send no CORS header, so the
browser cannot read the object itself. Same roles as ``media.download_link``; a read, so it works in Shadow mode.
"""

from __future__ import annotations

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import studio_endpoint
from jarz_social.services.studio import media_api as service


@studio_endpoint(roles=roles.PEOPLE_AND_BOT)
def file(media_id: str | None = None, purpose: str | None = None):
	return service.serve_file(media_id, purpose)
