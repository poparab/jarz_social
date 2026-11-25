"""Studio session endpoints: the Flutter app's first call (API_CONTRACT 3.1)."""

from __future__ import annotations

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import studio_endpoint
from jarz_social.services.studio import session as session_service


@studio_endpoint()  # any signed-in user: a login with no Studio role gets roles: [] and an empty nav
def me():
	return session_service.me()


@studio_endpoint(roles=roles.PEOPLE, write=True, shadow_ok=True)
def help_seen(key: str = ""):
	return session_service.help_seen(key)
