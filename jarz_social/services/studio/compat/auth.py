"""Token check, rate limit and the acting user of the compatibility route.

The old scripts send the shared admin token in the ``X-Review-Token`` header (``st_api.py``, ``refapi.py``). Here it
is compared in constant time with the SHA-256 kept in site config ``studio_compat_token_sha256``; the token itself
is never stored. No other identity is taken from the request: the call runs as the user chosen in Studio Settings
(``service_user``), so every role rule and the Shadow refusal of the new system still apply.
"""

from __future__ import annotations

import hashlib
import hmac
from contextlib import contextmanager

import frappe

from jarz_social.services.studio import actor, settings
from jarz_social.services.studio.compat.errors import CompatError

CONFIG_KEY = "studio_compat_token_sha256"
TOKEN_HEADER = "X-Review-Token"
MAX_FAILURES = 10  # failed tries per address ...
WINDOW_SECONDS = 600  # ... in this many seconds


def _fail_key(ip: str) -> str:
	return f"studio_compat_fail|{ip or 'unknown'}"


def _expected() -> str:
	return str(frappe.conf.get(CONFIG_KEY) or "").strip().lower()


def check_token(token: str | None, ip: str = "") -> None:
	"""Raise ``CompatError`` unless ``token`` is the configured one. Counts failures per address."""
	expected = _expected()
	if not expected:
		raise CompatError(503, "The old API is not switched on here.")
	cache = frappe.cache()
	fails = int(cache.get_value(_fail_key(ip)) or 0)
	if fails >= MAX_FAILURES:
		raise CompatError(429, "Too many wrong tokens. Wait ten minutes.")
	supplied = hashlib.sha256((token or "").strip().encode("utf-8")).hexdigest()
	if not (token or "").strip() or not hmac.compare_digest(supplied, expected):
		cache.set_value(_fail_key(ip), fails + 1, expires_in_sec=WINDOW_SECONDS)
		raise CompatError(401, "Wrong token.")


def service_user() -> str:
	user = (settings.get_settings().get("service_user") or "").strip()
	if not user:
		raise CompatError(503, "Studio Settings has no Studio Service user for the old API.")
	return user


@contextmanager
def acting_as_service():
	"""Run the body as the Studio Service user and put the previous user back afterwards."""
	user = service_user()
	previous = frappe.session.user
	frappe.set_user(user)
	try:
		if not actor.is_service(actor.user_roles()):
			raise CompatError(503, "The configured user does not have the Studio Service role.")
		yield user
	finally:
		frappe.set_user(previous)
