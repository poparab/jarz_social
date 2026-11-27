"""TikTok through the TikTok API for Business, Accounts API ("TikTok Accounts" scope).

This is the only TikTok module. The developers.tiktok.com Content Posting API is a dead end for Jarz (unaudited
posts are SELF_ONLY and a utility tool for our own account is not an accepted use), so it is gone.

Facts, read on the official pages on 2026-11-26 (page text opened in a browser; every URL below is the page):

- Authorization: the developer app has a "TikTok account holder authorization URL" (My Apps > App Detail > Basic
  Information) of the form https://www.tiktok.com/v2/auth/authorize?{parameters}; a ``state`` parameter comes back
  unchanged; ``&disable_auto_auth=1`` forces the approval page; the redirect carries an ``auth_code`` valid 10 minutes,
  one use. Registered redirect URLs must be https, static and, by the current rules, end with ``/``.
  https://business-api.tiktok.com/portal/docs/accounts-api-authorization/v1.3
  NOT verified: the exact query parameter names of the authorize URL when we build it ourselves (client_key, scope,
  response_type=code, redirect_uri, state is what the Login Kit form uses). The founder pastes the URL from the portal
  into ``tiktok_authorize_url``; that is the supported route and the builder below is only the fallback.
- Token: POST https://business-api.tiktok.com/open_api/v1.3/tt_user/oauth2/token/ JSON {client_id, client_secret,
  grant_type="authorization_code", auth_code, redirect_uri} -> {code, message, request_id, data{access_token, expires_in
  (86400), refresh_token, refresh_token_expires_in (31536000), open_id, scope (comma list), token_type}}.
  Renew: POST .../tt_user/oauth2/refresh_token/ {client_id, client_secret, grant_type="refresh_token", refresh_token}, same
  response (the refresh token is returned again: always store what comes back). Revoke: POST .../tt_user/oauth2/revoke/
  {client_id, client_secret, access_token}. Access token lives 1 day, refresh token 1 year; after that the founder
  authorizes again. ``code`` 0 is success (HTTP 200 even for errors: read ``code``).
  https://business-api.tiktok.com/portal/docs/accounts-api-authentication/v1.3
- Publish a video by URL: POST .../business/video/publish/ header ``Access-Token``; body {business_id (= open_id),
  video_url, post_info{caption (2200 UTF-16, max 30 mentions), is_brand_organic*, is_branded_content*, is_ai_generated,
  disable_comment, disable_duet, disable_stitch, thumbnail_offset, upload_to_draft}} (* required booleans) ->
  data.share_id. Video: mp4/mov/webm, 1 GB, 3 to 600 s, 360 px minimum side, 23 to 60 fps. The video URL's domain must be
  a verified URL property (https://business-api.tiktok.com/portal/docs?id=1769324038780930); limit 6 posts a minute, 15 a
  day per account.
  https://business-api.tiktok.com/portal/docs/publish-a-public-video-post-to-an-owned-account/v1.3
- Status: GET .../business/publish/status/?business_id=&publish_id=<share_id> -> data.status in PROCESSING_DOWNLOAD,
  PUBLISH_COMPLETE (data.post_ids, up to 3 minutes late), FAILED (data.reason), SEND_TO_USER_INBOX (drafts).
  https://business-api.tiktok.com/portal/docs/get-the-publishing-status-of-a-tiktok-post/v1.3
- Posts and stats: GET .../business/video/list/?business_id=&fields=["item_id","create_time","caption","share_url",
  "thumbnail_url","video_views","likes",...]&max_count<=20&cursor -> data.videos[], data.cursor, data.has_more; the
  stat fields need scopes video.list / video.insights (check with /tt_user/token_info/get/).
  https://business-api.tiktok.com/portal/docs/get-post-data-of-a-tiktok-account/v1.3
- NOT verified (read from search summaries only, the page was not opened): GET .../business/get/ with
  fields ["username","display_name"] for the account name. A failure there never blocks connecting.

TikTok is not a Graph API, so this module has its own ``_request``; tests patch it. Nothing here ever writes a token to a
log, a Publish Log row or an error message.

Safety (same layers as Instagram): publishing passes the kill switch (``publishing_enabled``), the host guard
(``studio_publish_host``) and Shadow mode through ``checks.guard_publish_action`` BEFORE any call, and ``_post_publish``
(the only function that sends the publish request) checks the same layers again, so no caller can skip them. Dedupe:
a post that already has ``tiktok_publish_id`` is never sent twice. Connecting and renewing tokens is allowed while the
Studio is dark, but a renewal runs only on the posting host (a staging copy renewing would rotate the token away from
production).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import frappe
import requests
from frappe.utils import add_days, add_to_date, cint, cstr, get_datetime, now_datetime

BASE = "https://business-api.tiktok.com/open_api/v1.3"
DEFAULT_AUTHORIZE = "https://www.tiktok.com/v2/auth/authorize"
DEFAULT_REDIRECT = "https://erp.orderjarz.com/review/api/tiktok/callback"
DEFAULT_SCOPES = "user.info.basic,video.list,video.insights,video.publish,video.upload,user.info.profile,user.info.stats"
CAPTION_MAX = 2200
MIN_SECONDS, MAX_SECONDS = 3, 600
TIMEOUT = 30
STATE_SECONDS = 600
STATE_PREFIX = "jarz_social_tiktok_state:"
FINAL_STATES = ("PUBLISH_COMPLETE", "FAILED", "SEND_TO_USER_INBOX")
REFRESH_MARGIN_MIN = 60  # the job runs every 5 minutes; an access token (24 h) is renewed in its last hour

FRIENDLY_ERRORS = {
	40001: "TikTok refused the request (parameters).",
	40002: "TikTok refused the request (parameters).",
	40100: "TikTok is rate limiting the app. Try again in a few minutes.",
	40104: "The TikTok access token is not valid. Connect TikTok again.",
	40105: "The TikTok access token expired. Connect TikTok again.",
	40131: "The TikTok authorization code expired. Press Connect TikTok again.",
}


class TikTokError(Exception):
	def __init__(self, message, code=None, http_status=None, request_id=None, reason=None, response_keys=None):
		super().__init__(message)
		self.reason = reason  # a CONNECT_REASONS slug when the callback still has to record it
		self.response_keys = response_keys
		self.code = code
		self.http_status = http_status
		self.request_id = request_id


def _settings():
	return frappe.get_single("Social Account Settings")


def _secret(settings, field):
	return settings.get_password(field, raise_exception=False)


def posting_host_ok() -> bool:
	"""True when this site is the one named in ``studio_publish_host`` (the only site that may renew tokens)."""
	from jarz_social.services.studio.publish import checks, config

	return not checks.environment_problems(True, config.conf_value(config.HOST_KEY), config.site_name())


# --------------------------------------------------------------------------- http


def _request(method: str, path: str, *, token: str | None = None, body: dict | None = None, params: dict | None = None) -> dict:
	"""Call the Accounts API. Returns the parsed envelope; raises TikTokError on an HTTP or ``code`` error."""
	headers = {"Content-Type": "application/json"}
	if token:
		headers["Access-Token"] = token
	kwargs = {"headers": headers, "timeout": TIMEOUT}
	if params is not None:
		kwargs["params"] = params
	if body is not None:
		kwargs["data"] = json.dumps(body)
	resp = requests.request(method, BASE + path, **kwargs)
	try:
		data = resp.json()
	except Exception:
		raise TikTokError(f"TikTok returned non-JSON (HTTP {resp.status_code})", http_status=resp.status_code) from None
	code = data.get("code")
	if code not in (0, "0", None):
		msg = FRIENDLY_ERRORS.get(cint(code)) or cstr(data.get("message") or code)
		raise TikTokError(msg, code=code, http_status=resp.status_code, request_id=data.get("request_id"))
	if resp.status_code >= 400:
		raise TikTokError(f"TikTok HTTP {resp.status_code}", http_status=resp.status_code)
	return data


def _log(social_post, step, path, payload, response, ok, error_code="", duration_ms=0):
	"""Write a Publish Log row (channel TikTok). Never raises, never stores a token."""
	try:
		frappe.get_doc(
			{
				"doctype": "Publish Log",
				"social_post": social_post,
				"channel": "TikTok",
				"step": step,
				"request_path": path,
				"request_payload": json.dumps(_scrub(payload or {}), default=str)[:60000],
				"response": json.dumps(_scrub(response or {}), default=str)[:60000],
				"ok": 1 if ok else 0,
				"error_code": cstr(error_code),
				"duration_ms": cint(duration_ms),
			}
		).insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="jarz_social: TikTok publish log failed")


_SECRET_KEYS = ("token", "secret", "auth_code", "code_verifier")


def _scrub(obj):
	"""A copy of ``obj`` with every secret-looking value replaced (belt and braces: callers pass none)."""
	if isinstance(obj, dict):
		return {k: ("***" if any(s in str(k).lower() for s in _SECRET_KEYS) else _scrub(v)) for k, v in obj.items()}
	if isinstance(obj, list):
		return [_scrub(v) for v in obj]
	return obj


# --------------------------------------------------------------------------- connect: state, URL, code exchange


def redirect_uri(settings=None) -> str:
	s = settings or _settings()
	return cstr(s.get("tiktok_redirect_uri") or DEFAULT_REDIRECT).strip()


def _this_host() -> str:
	"""The host this site answers on (the request's host inside the callback), else the site name."""
	from jarz_social.services.studio.publish import config

	try:
		from frappe.utils import get_url

		host = config.normalize_host(get_url())
	except Exception:
		host = ""
	return host or config.normalize_host(config.site_name())


def connect_host_ok(settings=None) -> bool:
	"""True only on the site the TikTok callback address points to (production). Staging is a copy of production and
	holds the same settings, so it must never trade a code for tokens. Unlike ``posting_host_ok`` this does not need
	``studio_publish_host``: connecting is allowed while the Studio is dark."""
	from jarz_social.services.studio.publish import config

	want = config.normalize_host(redirect_uri(settings))
	return bool(want) and _this_host() == want


def _state_key() -> bytes:
	"""A server-side key for the state signature (the site's own encryption key; empty is fine: the cache entry is the
	real proof, the signature only rejects a forged value before the cache is asked)."""
	try:
		return cstr(frappe.local.conf.get("encryption_key") or frappe.local.site).encode()
	except Exception:
		return b"jarz-social"


def _sign(nonce: str) -> str:
	return hmac.new(_state_key(), nonce.encode(), hashlib.sha256).hexdigest()[:16]


def make_state(user: str) -> str:
	"""``<nonce>.<signature>``; the nonce is kept in the cache for 10 minutes with the user who asked, single use."""
	nonce = secrets.token_urlsafe(24)
	frappe.cache().set_value(STATE_PREFIX + nonce, {"user": user, "at": time.time()}, expires_in_sec=STATE_SECONDS)
	return f"{nonce}.{_sign(nonce)}"


def consume_state(state) -> str | None:
	"""The user the state was made for, or None (forged, expired, already used). One use only."""
	text = cstr(state)
	nonce, _, sig = text.partition(".")
	if not nonce or not sig or not hmac.compare_digest(sig, _sign(nonce)):
		return None
	key = STATE_PREFIX + nonce
	entry = frappe.cache().get_value(key)
	if not entry:
		return None
	frappe.cache().delete_value(key)
	if time.time() - float(entry.get("at") or 0) > STATE_SECONDS:
		return None
	return entry.get("user") or None


def authorize_url(state: str, settings=None) -> str:
	"""The TikTok page the founder opens. The pasted portal URL is used when set (its own parameters stay; ``state``
	is set and ``disable_auto_auth=1`` added); else it is built from the App ID and the redirect URL."""
	s = settings or _settings()
	pasted = cstr(s.get("tiktok_authorize_url")).strip()
	if pasted:
		parts = urlparse(pasted)
		query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ("state", "disable_auto_auth")]
	else:
		app_id = cstr(s.get("tiktok_client_key")).strip()
		if not app_id:
			raise TikTokError("Enter the TikTok App ID in Social Account Settings first.")
		parts = urlparse(DEFAULT_AUTHORIZE)
		query = [
			("client_key", app_id),
			("response_type", "code"),
			("scope", DEFAULT_SCOPES),
			("redirect_uri", redirect_uri(s)),
		]
	query += [("state", state), ("disable_auto_auth", "1")]
	return urlunparse(parts._replace(query=urlencode(query)))


def _store_token_response(s, data: dict, keep_refresh: str | None = None) -> None:
	"""Save the fields of a token response on the settings (secrets into Password fields)."""
	s.tiktok_access_token = data.get("access_token")
	s.tiktok_refresh_token = data.get("refresh_token") or keep_refresh  # it comes back every time: always keep the newest
	now = now_datetime()
	s.tiktok_token_expires_at = add_to_date(now, seconds=cint(data.get("expires_in") or 86400))
	if data.get("refresh_token_expires_in"):
		s.tiktok_refresh_expires_at = add_to_date(now, seconds=cint(data.get("refresh_token_expires_in")))
	if data.get("open_id"):
		s.tiktok_business_id = data.get("open_id")
	if data.get("scope") is not None:
		s.tiktok_scopes = cstr(data.get("scope"))
	s.tiktok_last_error = ""


def exchange_code(auth_code: str) -> dict:
	"""Trade the one-use ``auth_code`` for tokens and keep them. Returns ``{account_name}``. Allowed while dark."""
	s = _settings()
	if not connect_host_ok(s):
		raise TikTokError("TikTok can only be connected on the site its callback address points to.", reason="host_not_allowed")
	secret = _secret(s, "tiktok_client_secret")
	if not cstr(s.get("tiktok_client_key")).strip() or not secret:
		raise TikTokError("Enter the TikTok App ID and secret in Social Account Settings first.", reason="not_configured")
	body = {
		"client_id": s.get("tiktok_client_key"),
		"client_secret": secret,
		"grant_type": "authorization_code",
		"auth_code": auth_code,
		"redirect_uri": redirect_uri(s),
	}
	started = time.time()
	try:
		data = (_request("POST", "/tt_user/oauth2/token/", body=body).get("data")) or {}
	except TikTokError as exc:
		_log(None, "connect", "/tt_user/oauth2/token/", {"grant_type": "authorization_code"}, {"error": str(exc)}, 0, exc.code or "")
		_remember_error(s, str(exc))
		raise
	if not data.get("access_token") or not data.get("open_id"):
		raise TikTokError("TikTok did not return an access token for this account.", reason="no_token", response_keys=sorted(str(k) for k in data))
	_store_token_response(s, data)
	s.tiktok_account_name = _account_name(data["access_token"], data["open_id"]) or ""
	s.save(ignore_permissions=True)
	_log(None, "connect", "/tt_user/oauth2/token/", {"grant_type": "authorization_code"},
		{"expires_in": data.get("expires_in"), "scope": data.get("scope")}, 1, duration_ms=int((time.time() - started) * 1000))
	return {"account_name": s.tiktok_account_name}


def _account_name(token: str, business_id: str) -> str:
	"""The account's @name for the status card. Best effort: a failure here never blocks connecting."""
	try:
		data = _request("GET", "/business/get/", token=token, params={"business_id": business_id, "fields": json.dumps(["username", "display_name"])})
		info = data.get("data") or {}
		return cstr(info.get("username") or info.get("display_name"))
	except Exception:
		return ""


def _remember_error(s, text: str) -> None:
	try:
		s.tiktok_last_error = cstr(text)[:500]
		s.save(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="jarz_social: TikTok last error not saved")


CONNECT_REASONS = {
	"bad_state": "the link had expired or was already used. Tap Connect again and finish within 10 minutes.",
	"denied": "TikTok reported that access was not allowed{detail}. Tap Connect again and allow access.",
	"no_code": "TikTok did not send back an authorisation code. Tap Connect again.",
	"host_not_allowed": "this site is not the one the TikTok callback address points to. Connect from the main Studio site.",
	"not_configured": "the TikTok App ID and secret are not entered in Social Account Settings.",
	"no_token": "TikTok accepted the code but returned no access token. Tap Connect again.",
	"unexpected": "something unexpected went wrong on our side. Tap Connect again; if it repeats, tell the developer.",
}
_REASON_DETAIL = re.compile(r"^[a-z_]{1,40}$")


def _cairo_now() -> str:
	try:
		from zoneinfo import ZoneInfo

		now = datetime.now(ZoneInfo("Africa/Cairo"))
	except Exception:
		now = datetime.now(timezone(timedelta(hours=2)))
	return now.strftime("%d %b %H:%M")


def connect_failure_text(reason: str, detail=None) -> str:
	"""The fixed card wording for one reason, prefixed with the Cairo time. ``detail`` (TikTok's ``error`` value) is
	used only when it is a short lowercase word."""
	extra = f" ({detail})" if detail and _REASON_DETAIL.match(cstr(detail)) else ""
	body = CONNECT_REASONS.get(reason, CONNECT_REASONS["unexpected"]).format(detail=extra)
	return f"{_cairo_now()} — Connect failed: {body}"


def record_connect_failure(reason: str, detail=None, response_keys=None) -> None:
	"""Write down why a connect failed: one Publish Log row, and the card's last error (``status()['error']``). Never
	raises. Never stores request text, a code or a token. A bad_state on a working connection only adds the log row, so
	a stray request to the public callback cannot put a message on a healthy card."""
	slug = reason if reason in CONNECT_REASONS else "unexpected"
	safe = cstr(detail) if detail and _REASON_DETAIL.match(cstr(detail)) else None
	payload = {"reason": slug}
	if safe:
		payload["tiktok_error"] = safe
	response = {"response_keys": list(response_keys)} if response_keys is not None else {}
	_log(None, "connect", "/review/api/tiktok/callback", payload, response, 0, slug)
	try:
		s = _settings()
		if slug == "bad_state" and is_connected(s):
			return
		_remember_error(s, connect_failure_text(slug, safe))
	except Exception:
		frappe.log_error(title="jarz_social: TikTok connect reason not saved")


def is_connected(s=None) -> bool:
	s = s or _settings()
	return bool(_secret(s, "tiktok_refresh_token") or _secret(s, "tiktok_access_token")) and bool(s.get("tiktok_business_id"))


def status() -> dict:
	"""What the Studio card shows. No token, no secret."""
	s = _settings()
	return {
		"configured": bool(cstr(s.get("tiktok_client_key")).strip() and _secret(s, "tiktok_client_secret")),
		"connected": is_connected(s),
		"account_name": cstr(s.get("tiktok_account_name")) or None,
		"expires_at": _iso(s.get("tiktok_token_expires_at")),
		"refresh_expires_at": _iso(s.get("tiktok_refresh_expires_at")),
		"scopes": [x for x in cstr(s.get("tiktok_scopes")).split(",") if x],
		"error": cstr(s.get("tiktok_last_error")) or None,
	}


def _iso(value):
	return get_datetime(value).isoformat() if value else None


def disconnect() -> dict:
	"""Forget the account. The token is revoked at TikTok first when it can be (a failure does not stop forgetting)."""
	s = _settings()
	access = _secret(s, "tiktok_access_token")
	secret = _secret(s, "tiktok_client_secret")
	if access and secret and s.get("tiktok_client_key") and posting_host_ok():
		try:
			_request("POST", "/tt_user/oauth2/revoke/", body={"client_id": s.get("tiktok_client_key"), "client_secret": secret, "access_token": access})
		except Exception:
			frappe.log_error(title="jarz_social: TikTok revoke failed (token forgotten anyway)")
	for field in ("tiktok_access_token", "tiktok_refresh_token"):
		s.set(field, "")
	for field in ("tiktok_token_expires_at", "tiktok_refresh_expires_at"):
		s.set(field, None)
	for field in ("tiktok_business_id", "tiktok_account_name", "tiktok_scopes", "tiktok_last_error"):
		s.set(field, "")
	s.save(ignore_permissions=True)
	_log(None, "disconnect", "/tt_user/oauth2/revoke/", {}, {"ok": 1}, 1)
	return status()


# --------------------------------------------------------------------------- token renewal


def refresh_token_if_needed(force: bool = False) -> str:
	"""A valid access token, renewed when it expires within the margin. Renewal runs only on the posting host."""
	s = _settings()
	access = _secret(s, "tiktok_access_token")
	expires = get_datetime(s.get("tiktok_token_expires_at")) if s.get("tiktok_token_expires_at") else None
	soon = add_to_date(now_datetime(), minutes=REFRESH_MARGIN_MIN)
	if access and expires and expires > soon and not force:
		return access
	refresh = _secret(s, "tiktok_refresh_token")
	if not refresh:
		raise TikTokError("TikTok is not connected: no refresh token in settings.")
	if not posting_host_ok():
		if access and expires and expires > now_datetime():
			return access  # not the posting host: use the token as it is, never renew (that would rotate it)
		raise TikTokError("This site is not the posting site, so it does not renew the TikTok token.")
	body = {
		"client_id": s.get("tiktok_client_key"),
		"client_secret": _secret(s, "tiktok_client_secret"),
		"grant_type": "refresh_token",
		"refresh_token": refresh,
	}
	started = time.time()
	try:
		data = (_request("POST", "/tt_user/oauth2/refresh_token/", body=body).get("data")) or {}
	except TikTokError as exc:
		_log(None, "refresh_token", "/tt_user/oauth2/refresh_token/", {"grant_type": "refresh_token"}, {"error": str(exc)}, 0, exc.code or "")
		_remember_error(s, str(exc))
		raise
	if not data.get("access_token"):
		raise TikTokError("TikTok token renewal returned no access_token.")
	_store_token_response(s, data, keep_refresh=refresh)
	s.save(ignore_permissions=True)
	_log(None, "refresh_token", "/tt_user/oauth2/refresh_token/", {"grant_type": "refresh_token"},
		{"expires_in": data.get("expires_in")}, 1, duration_ms=int((time.time() - started) * 1000))
	return data["access_token"]


def refresh_job() -> dict:
	"""Cron every 5 minutes: renew the access token in its last hour. Does nothing when TikTok is not connected or this
	site is not the posting host. A failure is recorded on the settings (shown on the Studio card) and logged."""
	s = _settings()
	if not is_connected(s) or not _secret(s, "tiktok_refresh_token"):
		return {"skipped": "not connected"}
	if not posting_host_ok():
		return {"skipped": "not the posting host"}
	expires = get_datetime(s.get("tiktok_token_expires_at")) if s.get("tiktok_token_expires_at") else None
	if expires and expires > add_to_date(now_datetime(), minutes=REFRESH_MARGIN_MIN):
		return {"skipped": "fresh"}
	try:
		refresh_token_if_needed(force=True)
	except Exception:
		frappe.log_error(title="jarz_social: TikTok token renewal failed")
		return {"error": "refresh"}
	return {"refreshed": 1}


# --------------------------------------------------------------------------- publish


def _video_asset(doc):
	for row in doc.get("assets") or []:
		if row.get("media_type") == "VIDEO" and row.get("url"):
			return row
	return None


def _post_publish(token: str, body: dict) -> dict:
	"""THE one place that sends the publish request. It re-checks the kill switch, host guard and Shadow mode itself,
	so nothing that reaches here (a test, a console call, a future caller) can post from a site that may not."""
	from jarz_social.services.studio.publish import checks

	problems = checks.check_publish_action()
	if problems:
		raise TikTokError("Publishing to TikTok is refused here: " + checks.summary(problems), code="refused")
	return _request("POST", "/business/video/publish/", token=token, body=body)


def publish(doc) -> str:
	"""Send a reel to TikTok. Returns the share_id (stored on the post as ``tiktok_publish_id``)."""
	from jarz_social.services.studio.publish import checks

	checks.guard_publish_action("tiktok_publish", social_post=doc.name)  # kill switch, host guard, Shadow mode: before anything
	s = _settings()
	if not cint(s.get("tiktok_enabled")):
		raise TikTokError("TikTok is switched off in settings.")
	if doc.get("tiktok_publish_id"):
		return doc.tiktok_publish_id  # dedupe: never post twice
	asset = _video_asset(doc)
	if not asset:
		raise TikTokError("TikTok needs a video; this post has none.")
	seconds = float(asset.get("duration_s") or 0)
	if seconds and not (MIN_SECONDS <= seconds <= MAX_SECONDS):
		raise TikTokError(f"Video is {seconds:.0f}s; TikTok takes {MIN_SECONDS} to {MAX_SECONDS}s.")
	business_id = cstr(s.get("tiktok_business_id"))
	if not business_id:
		raise TikTokError("TikTok is not connected.")
	token = refresh_token_if_needed()
	body = {
		"business_id": business_id,
		"video_url": asset.url,
		"post_info": {
			"caption": cstr(doc.get("caption"))[:CAPTION_MAX],
			"is_brand_organic": False,
			"is_branded_content": False,
			"is_ai_generated": bool(cint(doc.get("ai_label"))),
		},
	}
	path = "/business/video/publish/"
	started = time.time()
	try:
		data = _post_publish(token, body)
	except TikTokError as exc:
		_log(doc.name, "init", path, body, {"error": str(exc), "code": exc.code}, 0, exc.code or "", int((time.time() - started) * 1000))
		raise
	share_id = ((data.get("data") or {}).get("share_id")) or ""
	if not share_id:
		raise TikTokError("TikTok did not return a share_id.")
	doc.db_set("tiktok_publish_id", share_id)
	_log(doc.name, "init", path, body, data, 1, duration_ms=int((time.time() - started) * 1000))
	return share_id


# --------------------------------------------------------------------------- photo drafts

PHOTO_PATH = "/business/photo/publish/"
PENDING_STEP, CLEARED_STEP = "photo_pending", "photo_pending_cleared"
TITLE_MAX = 90


def _utf16_len(text: str) -> int:
	return len((text or "").encode("utf-16-le")) // 2


def photo_title(caption: str) -> str:
	"""The first caption line, cut to TikTok's 90 UTF-16 units."""
	first = (cstr(caption).strip().splitlines() or [""])[0]
	out = ""
	for ch in first:
		if _utf16_len(out + ch) > TITLE_MAX:
			break
		out += ch
	return out


def _post_photo_publish(token: str, body: dict) -> dict:
	"""THE one place that sends a photo publish request; re-checks the kill switch, host guard and Shadow mode itself."""
	from jarz_social.services.studio.publish import checks

	problems = checks.check_publish_action()
	if problems:
		raise TikTokError("Publishing to TikTok is refused here: " + checks.summary(problems), code="refused")
	return _request("POST", PHOTO_PATH, token=token, body=body)


def pending_photo_sends(post_name: str) -> int:
	"""Sends that were started (pending mark written) and never settled: pending rows minus cleared rows."""
	f = {"social_post": post_name, "channel": "TikTok"}
	return frappe.db.count("Publish Log", {**f, "step": PENDING_STEP}) - frappe.db.count("Publish Log", {**f, "step": CLEARED_STEP})


def photo_attempts(post_name: str) -> int:
	return frappe.db.count("Publish Log", {"social_post": post_name, "channel": "TikTok", "step": ["in", ["photo_draft", "photo_prepare"]], "ok": 0})


def publish_photo_draft(doc, photo_urls: list[str]) -> str:
	"""Send a photo post to the founder's TikTok drafts inbox (is_draft true: he adds a sound and posts). Returns the
	share_id (kept as ``tiktok_publish_id``). A pending mark is written and committed BEFORE the request, so a crash or
	a timeout can never lead to a second send; it is cleared only when TikTok answered (a refusal means nothing was made)."""
	from jarz_social.services.studio.publish import checks, resume

	checks.guard_publish_action("tiktok_photo_draft", social_post=doc.name)
	s = _settings()
	if not cint(s.get("tiktok_enabled")):
		raise TikTokError("TikTok is switched off in settings.")
	if doc.get("tiktok_publish_id"):
		return doc.tiktok_publish_id  # dedupe: never send twice
	business_id = cstr(s.get("tiktok_business_id"))
	if not business_id:
		raise TikTokError("TikTok is not connected.")
	if pending_photo_sends(doc.name) > 0:
		raise TikTokError("An earlier send was never confirmed.", code="unconfirmed")
	token = refresh_token_if_needed()
	caption = cstr(doc.get("caption")).strip()
	body = {
		"business_id": business_id,
		"photo_images": list(photo_urls),
		"photo_cover_index": 0,
		"post_info": {
			"title": photo_title(caption),
			"caption": caption,
			"privacy_level": "SELF_ONLY",
			"is_brand_organic": False,
			"is_branded_content": False,
			"is_draft": True,
		},
	}
	resume.write_log(doc.name, "TikTok", PENDING_STEP, False, response={"photos": len(photo_urls)}, strict=True)  # committed before the call
	started = time.time()
	try:
		data = _post_photo_publish(token, body)
	except TikTokError as exc:
		if exc.code is not None or exc.http_status is not None:  # TikTok (or our own guard) answered: nothing was made
			resume.write_log(doc.name, "TikTok", CLEARED_STEP, True)
		_log(doc.name, "photo_draft", PHOTO_PATH, body, {"error": str(exc), "code": exc.code}, 0, exc.code or "", int((time.time() - started) * 1000))
		raise
	share_id = ((data.get("data") or {}).get("share_id")) or ""
	if not share_id:
		raise TikTokError("TikTok did not return a share_id.", code="unconfirmed")  # accepted, id unknown: stays pending
	doc.db_set("tiktok_publish_id", share_id)
	resume.write_log(doc.name, "TikTok", CLEARED_STEP, True)
	_log(doc.name, "photo_draft", PHOTO_PATH, body, data, 1, duration_ms=int((time.time() - started) * 1000))
	return share_id


# --------------------------------------------------------------------------- status poll and reads


def fetch_status(token: str, business_id: str, publish_id: str) -> dict:
	return (_request("GET", "/business/publish/status/", token=token, params={"business_id": business_id, "publish_id": publish_id}).get("data")) or {}


def list_videos(token: str, business_id: str, fields: list[str], max_count: int = 20) -> list[dict]:
	"""The newest videos of the account (read only). ``fields`` must include ``item_id``."""
	params = {"business_id": business_id, "fields": json.dumps(fields), "max_count": min(max(cint(max_count), 1), 20)}
	return ((_request("GET", "/business/video/list/", token=token, params=params).get("data")) or {}).get("videos") or []


def poll_status() -> dict:
	"""Cron every 5 min: posts with a publish id and no final state yet."""
	s = _settings()
	if not cint(s.get("tiktok_enabled")) or not is_connected(s):
		return {"skipped": True}
	posts = frappe.get_all(
		"Social Post",
		filters={"tiktok_publish_id": ["is", "set"], "modified": [">=", add_days(now_datetime(), -3)]},
		fields=["name", "tiktok_publish_id"],
	)
	if not posts:
		return {"checked": 0}
	done = set(
		frappe.get_all(
			"Publish Log",
			filters={"social_post": ["in", [p["name"] for p in posts]], "channel": "TikTok", "step": "status_final"},
			pluck="social_post",
		)
	)
	pending = [p for p in posts if p["name"] not in done]
	if not pending:
		return {"checked": 0}
	try:
		token = refresh_token_if_needed()
	except Exception:
		frappe.log_error(title="jarz_social: TikTok token refresh failed")
		return {"error": "token"}
	business_id = cstr(s.get("tiktok_business_id"))
	checked = failed = 0
	for p in pending:
		try:
			data = fetch_status(token, business_id, p["tiktok_publish_id"])
		except Exception as exc:
			_log(p["name"], "status", "/business/publish/status/", {"publish_id": p["tiktok_publish_id"]},
				{"error": str(exc)}, 0, getattr(exc, "code", "") or "")
			continue
		checked += 1
		status_text = data.get("status")
		if status_text not in FINAL_STATES:
			continue
		ok = status_text != "FAILED"
		_log(p["name"], "status_final", "/business/publish/status/", {"publish_id": p["tiktok_publish_id"]}, data, ok,
			cstr(data.get("reason")) if not ok else "")
		if not ok:
			failed += 1
			_alert_failed(p["name"], data.get("reason"))
			try:
				from jarz_social.services import tiktok_photo

				tiktok_photo.on_draft_failed(p["name"], data.get("reason"))
			except Exception:
				frappe.log_error(title="jarz_social: TikTok draft failure not recorded")
	return {"checked": checked, "failed": failed}


def _alert_failed(post_name: str, reason) -> None:
	try:
		from jarz_social.services import alerts

		alerts.send_alert(
			f"TikTok publish failed: {post_name}",
			f"TikTok reported FAILED for {post_name}. Reason: {reason or 'unknown'}.",
			social_post=post_name,
		)
	except Exception:
		frappe.log_error(title="jarz_social: TikTok failure alert failed")
