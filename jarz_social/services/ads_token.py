"""One home for the Meta Ads read token.

Social Account Settings' own ``ads_access_token`` wins. When it is empty, the same ad account's
read token may live in Meta CAPI Settings (app jarz_pos); it is read through frappe only and
used only for the identical ad account. The token is never logged or returned in a message.
"""

from __future__ import annotations

import frappe

CAPI_DOCTYPE = "Meta CAPI Settings"


def _bare(account) -> str:
	account = (account or "").strip()
	if account.startswith("act_"):
		account = account[4:]
	return account.strip()


def ads_read_token(settings) -> tuple[str, str]:
	"""Return (token, source); source is "social", "meta_capi" or "" (no token)."""
	own = settings.get_password("ads_access_token", raise_exception=False) or ""
	if own:
		return own, "social"
	account = _bare(settings.get("ad_account_id"))
	if not account:
		return "", ""
	try:
		if not frappe.db.exists("DocType", CAPI_DOCTYPE):
			return "", ""
		capi = frappe.get_single(CAPI_DOCTYPE)
		if _bare(capi.get("ads_account_id")) != account:
			return "", ""
		token = capi.get_password("ads_access_token", raise_exception=False) or ""
	except Exception:
		return "", ""
	return (token, "meta_capi") if token else ("", "")
