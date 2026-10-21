"""TikTok Content Posting API (v2) - Direct Post with PULL_FROM_URL (v2).

Facts checked 2026-10-21 (see report):
- creator info: POST /v2/post/publish/creator_info/query/ (scope video.publish)
  https://developers.tiktok.com/doc/content-posting-api-reference-query-creator-info
- publish: POST /v2/post/publish/video/init/ ; post_info.privacy_level must be one of the
  creator's privacy_level_options; title max 2200 UTF-16 runes; source_info.source =
  PULL_FROM_URL needs video_url on a domain/URL prefix verified in the developer portal
  (else error url_ownership_unverified); unaudited clients can only post privately
  (error unaudited_client_can_only_post_to_private_accounts).
  https://developers.tiktok.com/doc/content-posting-api-reference-direct-post
- status: POST /v2/post/publish/status/fetch/ {"publish_id"} -> status in
  PROCESSING_UPLOAD / PROCESSING_DOWNLOAD / SEND_TO_USER_INBOX / PUBLISH_COMPLETE / FAILED, fail_reason
  https://developers.tiktok.com/doc/content-posting-api-reference-get-video-status
- token refresh: POST /v2/oauth/token/ (form: client_key, client_secret,
  grant_type=refresh_token, refresh_token); the response refresh_token may differ: store it.
  https://developers.tiktok.com/doc/oauth-user-access-token-management

TikTok is not a Graph API, so this module has its own ``_request``; tests patch it.
"""

from __future__ import annotations

import json
import time

import frappe
import requests
from frappe.utils import add_days, add_to_date, cint, cstr, get_datetime, now_datetime

BASE = "https://open.tiktokapis.com"
TITLE_MAX = 2200
TIMEOUT = 30
FINAL_STATES = ("PUBLISH_COMPLETE", "FAILED", "SEND_TO_USER_INBOX")
REFRESH_MARGIN_MIN = 30

FRIENDLY_ERRORS = {
	"url_ownership_unverified": "TikTok has not verified our video domain. Add and verify the video URL "
	"prefix in the TikTok developer portal (Manage apps > URL properties).",
	"unaudited_client_can_only_post_to_private_accounts": "The TikTok app is not audited yet, so it can only "
	"post privately (SELF_ONLY). Pass the TikTok audit before public posting.",
	"access_token_invalid": "The TikTok access token is invalid. Reconnect TikTok in settings.",
	"scope_not_authorized": "The TikTok token lacks the video.publish scope.",
	"spam_risk_too_many_posts": "TikTok daily post limit reached for this account.",
}


class TikTokError(Exception):
	def __init__(self, message, code=None, http_status=None, log_id=None):
		super().__init__(message)
		self.code = code
		self.http_status = http_status
		self.log_id = log_id


def _settings():
	return frappe.get_single("Social Account Settings")


# --------------------------------------------------------------------------- http


def _request(path: str, body: dict | None = None, token: str | None = None, form: dict | None = None) -> dict:
	"""POST to TikTok. Returns parsed JSON; raises TikTokError on HTTP or business error."""
	headers = {}
	if token:
		headers["Authorization"] = f"Bearer {token}"
	kwargs = {"headers": headers, "timeout": TIMEOUT}
	if form is not None:
		kwargs["data"] = form
	else:
		headers["Content-Type"] = "application/json; charset=UTF-8"
		kwargs["data"] = json.dumps(body or {})
	resp = requests.post(BASE + path, **kwargs)
	try:
		data = resp.json()
	except Exception:
		raise TikTokError(f"TikTok returned non-JSON (HTTP {resp.status_code})", http_status=resp.status_code)
	err = data.get("error") or {}
	# The token endpoint returns errors at top level as strings (error / error_description).
	if not isinstance(err, dict):
		raise TikTokError(cstr(data.get("error_description") or err), code=cstr(err), http_status=resp.status_code)
	code = err.get("code")
	if code and code != "ok":
		msg = FRIENDLY_ERRORS.get(code) or cstr(err.get("message") or code)
		raise TikTokError(msg, code=code, http_status=resp.status_code, log_id=err.get("log_id") or data.get("logid"))
	if resp.status_code >= 400:
		raise TikTokError(f"TikTok HTTP {resp.status_code}", http_status=resp.status_code)
	return data


def _log(social_post, step, path, payload, response, ok, error_code="", duration_ms=0):
	"""Write a Publish Log row (channel TikTok). Never raises, never stores tokens."""
	try:
		frappe.get_doc(
			{
				"doctype": "Publish Log",
				"social_post": social_post,
				"channel": "TikTok",
				"step": step,
				"request_path": path,
				"request_payload": json.dumps(payload or {}, default=str)[:60000],
				"response": json.dumps(response or {}, default=str)[:60000],
				"ok": 1 if ok else 0,
				"error_code": cstr(error_code),
				"duration_ms": cint(duration_ms),
			}
		).insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="jarz_social: TikTok publish log failed")


# --------------------------------------------------------------------------- token


def refresh_token_if_needed(force: bool = False) -> str:
	"""Return a valid access token, refreshing it when it expires within 30 minutes."""
	s = _settings()
	access = s.get_password("tiktok_access_token", raise_exception=False)
	expires = get_datetime(s.get("tiktok_token_expires_at")) if s.get("tiktok_token_expires_at") else None
	soon = add_to_date(now_datetime(), minutes=REFRESH_MARGIN_MIN)
	if access and expires and expires > soon and not force:
		return access
	refresh = s.get_password("tiktok_refresh_token", raise_exception=False)
	if not refresh:
		if access and not expires:
			return access  # nothing to refresh with; let the API judge the token
		raise TikTokError("TikTok is not connected: no refresh token in settings.")
	form = {
		"client_key": s.get("tiktok_client_key"),
		"client_secret": s.get_password("tiktok_client_secret", raise_exception=False),
		"grant_type": "refresh_token",
		"refresh_token": refresh,
	}
	started = time.time()
	try:
		data = _request("/v2/oauth/token/", form=form)
	except TikTokError as exc:
		_log(None, "refresh_token", "/v2/oauth/token/", {"grant_type": "refresh_token"}, {"error": str(exc)}, 0, exc.code or "")
		raise
	new_access = data.get("access_token")
	if not new_access:
		raise TikTokError("TikTok token refresh returned no access_token.")
	s.tiktok_access_token = new_access
	# The refresh token may rotate: always store what came back.
	s.tiktok_refresh_token = data.get("refresh_token") or refresh
	s.tiktok_token_expires_at = add_to_date(now_datetime(), seconds=cint(data.get("expires_in") or 86400))
	s.save(ignore_permissions=True)
	_log(None, "refresh_token", "/v2/oauth/token/", {"grant_type": "refresh_token"},
		{"expires_in": data.get("expires_in")}, 1, duration_ms=int((time.time() - started) * 1000))
	return new_access


# --------------------------------------------------------------------------- publish


def query_creator_info(token: str) -> dict:
	return (_request("/v2/post/publish/creator_info/query/", {}, token=token).get("data")) or {}


def choose_privacy(settings, options: list[str]) -> str:
	"""SELF_ONLY unless the app is audited; the choice must be offered by the creator."""
	if not cint(settings.get("tiktok_audited")):
		wanted = "SELF_ONLY"
	else:
		wanted = settings.get("tiktok_privacy_level") or "SELF_ONLY"
	if options and wanted not in options:
		if "SELF_ONLY" in options:
			return "SELF_ONLY"
		raise TikTokError(f"TikTok offers no usable privacy level (options: {', '.join(options)}).")
	return wanted


def _video_asset(doc):
	for row in doc.get("assets") or []:
		if row.get("media_type") == "VIDEO" and row.get("url"):
			return row
	return None


def publish(doc) -> str:
	"""Start a TikTok Direct Post for a reel. Returns publish_id (stored on the post)."""
	s = _settings()
	if not cint(s.get("tiktok_enabled")):
		raise TikTokError("TikTok is switched off in settings.")
	if doc.get("tiktok_publish_id"):
		return doc.tiktok_publish_id  # idempotent: never post twice
	asset = _video_asset(doc)
	if not asset:
		raise TikTokError("TikTok needs a video; this post has none.")
	token = refresh_token_if_needed()
	info = query_creator_info(token)
	max_s = cint(info.get("max_video_post_duration_sec"))
	if max_s and asset.get("duration_s") and float(asset.duration_s) > max_s:
		raise TikTokError(f"Video is {asset.duration_s:.0f}s; TikTok allows {max_s}s for this account.")
	privacy = choose_privacy(s, info.get("privacy_level_options") or [])
	title = cstr(doc.get("caption"))[:TITLE_MAX]
	body = {
		"post_info": {
			"title": title,
			"privacy_level": privacy,
			"disable_comment": bool(info.get("comment_disabled")),
			"is_aigc": bool(cint(doc.get("ai_label"))),
		},
		"source_info": {"source": "PULL_FROM_URL", "video_url": asset.url},
	}
	path = "/v2/post/publish/video/init/"
	started = time.time()
	try:
		data = _request(path, body, token=token)
	except TikTokError as exc:
		_log(doc.name, "init", path, body, {"error": str(exc), "code": exc.code}, 0, exc.code or "",
			int((time.time() - started) * 1000))
		raise
	publish_id = ((data.get("data") or {}).get("publish_id")) or ""
	if not publish_id:
		raise TikTokError("TikTok did not return a publish_id.")
	doc.db_set("tiktok_publish_id", publish_id)
	_log(doc.name, "init", path, body, data, 1, duration_ms=int((time.time() - started) * 1000))
	return publish_id


# --------------------------------------------------------------------------- status poll


def fetch_status(token: str, publish_id: str) -> dict:
	return (_request("/v2/post/publish/status/fetch/", {"publish_id": publish_id}, token=token).get("data")) or {}


def poll_status() -> dict:
	"""Cron every 5 min: posts with a publish_id and no final state yet."""
	s = _settings()
	if not cint(s.get("tiktok_enabled")):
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
	checked = failed = 0
	for p in pending:
		try:
			data = fetch_status(token, p["tiktok_publish_id"])
		except Exception as exc:
			_log(p["name"], "status", "/v2/post/publish/status/fetch/", {"publish_id": p["tiktok_publish_id"]},
				{"error": str(exc)}, 0, getattr(exc, "code", "") or "")
			continue
		checked += 1
		status = data.get("status")
		if status not in FINAL_STATES:
			continue
		ok = status != "FAILED"
		_log(p["name"], "status_final", "/v2/post/publish/status/fetch/", {"publish_id": p["tiktok_publish_id"]}, data, ok,
			cstr(data.get("fail_reason")) if not ok else "")
		if not ok:
			failed += 1
			_alert_failed(p["name"], data.get("fail_reason"))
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
