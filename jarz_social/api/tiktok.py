"""TikTok connect: the founder's three calls and the one browser callback.

Outside ``api/studio`` on purpose: these are not part of the frozen Studio contract. They reuse its decorator, so the
answer shapes, roles and errors are the same.

- ``connect_url`` (founder): the TikTok page to open. Holds a signed one-use ``state`` in the cache for 10 minutes.
- ``status`` (founder): connected or not, account name, expiry, scopes. No token, no secret.
- ``disconnect`` (founder): revokes and forgets the tokens. Runs while the Studio is dark (``shadow_ok``): it changes
  the connection, never a post.
- ``send_tiktok_now`` (founder, write, Live only): sends only the TikTok part of a post whose Instagram part is already
  out (``services/studio/tiktok_now.py``); answers the updated post. Never touches Instagram, Facebook or the first comment.
- ``callback`` (guest, GET): TikTok sends the browser here after the founder allows the app. Validates ``state``,
  trades ``auth_code`` for tokens, answers with a redirect to the Studio settings (``?tiktok=ok`` or ``?tiktok=<why>``).

Connecting is allowed while the Studio is dark; publishing is not (``services/tiktok.py``).

The registered redirect URL is ``https://erp.orderjarz.com/review/api/tiktok/callback``. The web server must route it
here (see ``services/studio/compat/README.md``)::

    location ~ ^/review/api/tiktok/callback/?$ {
        rewrite ^ /api/method/jarz_social.api.tiktok.callback break;
        proxy_pass http://<frappe-backend>;   # same Host header as the site; the query string is kept
    }

placed before the general ``location /review/api/`` block.
"""

from __future__ import annotations

import frappe
from frappe.utils import get_url

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import studio_endpoint
from jarz_social.services import tiktok
from jarz_social.services.studio import errors, tiktok_now

STUDIO_SETTINGS = "/studio/#/more/settings"


@studio_endpoint(roles=roles.FOUNDER_ONLY, personal=True)
def connect_url():
	try:
		url = tiktok.authorize_url(tiktok.make_state(frappe.session.user))
	except tiktok.TikTokError as exc:
		raise errors.StudioValidationError(str(exc)) from None
	return {"url": url}


@studio_endpoint(roles=roles.FOUNDER_ONLY, personal=True)
def status():
	return tiktok.status()


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, shadow_ok=True)
def disconnect():
	return tiktok.disconnect()


@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def send_tiktok_now(post_id: str | None = None, request_id: str = ""):
	return tiktok_now.send_tiktok_now(post_id)


def _back(result: str) -> None:
	response = frappe.local.response
	response["type"] = "redirect"
	response["location"] = get_url(f"{STUDIO_SETTINGS}?tiktok={result}")


def _record(reason, detail=None, response_keys=None) -> None:
	"""Remember why the connect failed (card + Publish Log) and commit. Never raises."""
	try:
		tiktok.record_connect_failure(reason, detail, response_keys)
		frappe.db.commit()
	except Exception:
		pass


@frappe.whitelist(allow_guest=True)
def callback(auth_code=None, code=None, state=None, error=None, **_):
	"""The browser comes back from TikTok. Never shows a token, never a detail: only ``ok`` or a short reason. Every
	outcome other than ``ok`` is written down (card + Publish Log) with fixed wording. Always ends in the redirect."""
	try:
		user = tiktok.consume_state(state)
		if not user:
			_record("bad_state")
			return _back("bad_state")
		if error:
			_record("denied", error)
			return _back("denied")
		grant = auth_code or code
		if not grant:
			_record("no_code")
			return _back("failed")
		try:
			tiktok.exchange_code(grant)
			frappe.db.commit()
		except tiktok.TikTokError as exc:
			frappe.db.commit()  # keeps the "last problem" the exchange wrote on the settings
			reason = exc.reason or ("not_configured" if "Enter the TikTok App" in str(exc) else None)
			if reason:
				_record(reason, response_keys=exc.response_keys)
			return _back("not_configured" if reason == "not_configured" else "failed")
		except Exception:
			frappe.log_error(title="jarz_social: TikTok callback failed")
			try:
				frappe.db.rollback()
			except Exception:
				pass
			_record("unexpected")
			return _back("failed")
		return _back("ok")
	except Exception:
		frappe.log_error(title="jarz_social: TikTok callback crashed")
		_record("unexpected")
		return _back("failed")
