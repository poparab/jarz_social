"""Health checks for the Meta connection, so a dead token is found before a post fails.

``run_check`` asks Meta (and our own site) six questions, scores each ok / warn / fail with a plain
English "what to do", saves the result on Social Account Settings and alerts only when something
changed. Three scheduled entries use it:

* ``daily_check``: once a day;
* ``precheck_upcoming``: every 10 min, runs a fresh check when a post is about to go out;
* ``stuck_publishing_alert``: every 10 min, one alert per post stuck in Publishing.

A token value is never returned, logged or written to the report.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import frappe
import requests
from frappe.utils import cint, get_url, now_datetime

from jarz_social.services import meta_client
from jarz_social.services.ads_token import ads_read_token
from jarz_social.services.alerts import send_alert
from jarz_social.services.meta_client import MetaAPIError

SETTINGS = "Social Account Settings"

OK, WARN, FAIL = "ok", "warn", "fail"
_RANK = {OK: 0, WARN: 1, FAIL: 2}

BASE_SCOPES = (
	"instagram_basic",
	"instagram_content_publish",
	"instagram_manage_insights",
	"pages_show_list",
	"pages_read_engagement",
	"pages_manage_posts",
)
COMMENT_SCOPES = ("instagram_manage_comments", "pages_manage_engagement")
ADS_WRITE_SCOPES = ("ads_management",)

TOKEN_WARN_DAYS = 7
QUOTA_WARN_PCT = 80
RECHECK_HOURS = 6
STUCK_MINUTES = 30
ALERT_TTL_S = 24 * 3600

# ad account_status values (Marketing API). 1 is the only one that can run ads.
ACCOUNT_STATUS = {
	1: "active",
	2: "disabled",
	3: "unsettled (payment due)",
	7: "pending risk review",
	8: "pending settlement",
	9: "in grace period",
	100: "pending closure",
	101: "closed",
	201: "any active",
	202: "any closed",
}
ACCOUNT_STATUS_WARN = {8, 9, 201}


# --------------------------------------------------------------------------- pure helpers


def required_scopes(comments_enabled: bool) -> list[str]:
	scopes = list(BASE_SCOPES)
	if comments_enabled:
		scopes += COMMENT_SCOPES
	return scopes


def missing_scopes(granted, comments_enabled: bool) -> list[str]:
	have = {str(s) for s in (granted or [])}
	return [s for s in required_scopes(comments_enabled) if s not in have]


def check(key: str, label: str, status: str, message: str) -> dict:
	return {"key": key, "label": label, "status": status, "message": message}


def overall_status(checks: list[dict]) -> str:
	worst = OK
	for c in checks:
		if _RANK.get(c.get("status"), 0) > _RANK[worst]:
			worst = c["status"]
	return worst


def days_until(epoch: int | float | None, now_epoch: float) -> float | None:
	"""Days from now to a Unix timestamp. 0 / empty means 'never expires' -> None."""
	if not epoch:
		return None
	return (float(epoch) - now_epoch) / 86400.0


def token_check(
	data: dict, comments_enabled: bool, now_epoch: float, label="Access token", key="token"
) -> dict:
	"""Score the ``data`` part of a /debug_token answer."""
	if not data.get("is_valid"):
		return check(
			key,
			label,
			FAIL,
			"Meta says this token is not valid (expired, revoked or password changed). "
			"Create a new system-user token (RUNBOOK: token dead) and paste it into Access Token.",
		)
	missing = missing_scopes(data.get("scopes"), comments_enabled)
	if missing:
		return check(
			key,
			label,
			FAIL,
			f"Token is missing permissions: {', '.join(missing)}. "
			"Generate a new token with these permissions ticked and paste it into Access Token.",
		)
	left = days_until(data.get("expires_at"), now_epoch)
	if left is not None and left < TOKEN_WARN_DAYS:
		return check(
			key,
			label,
			WARN,
			f"Token expires in {max(left, 0):.1f} days. Create a new one before then (RUNBOOK: token dead).",
		)
	data_left = days_until(data.get("data_access_expires_at"), now_epoch)
	if data_left is not None and data_left < TOKEN_WARN_DAYS:
		return check(
			key,
			label,
			WARN,
			f"Data access for this token expires in {max(data_left, 0):.1f} days. "
			"Re-authorise the app, or create a new token.",
		)
	return check(key, label, OK, "Token is valid with all required permissions.")


def ads_token_check(data: dict, now_epoch: float) -> dict:
	"""The ads token only needs ads_read. Write scopes are not needed, so they are flagged."""
	if not data.get("is_valid"):
		return check(
			"ads_token",
			"Ads token",
			FAIL,
			"Meta says the ads token is not valid. Create a new read-only system-user token "
			"with ads_read and paste it into Ads Access Token.",
		)
	scopes = {str(s) for s in (data.get("scopes") or [])}
	if "ads_read" not in scopes:
		return check(
			"ads_token",
			"Ads token",
			FAIL,
			"Ads token is missing ads_read. Generate a new token with ads_read and paste it into Ads Access Token.",
		)
	left = days_until(data.get("expires_at"), now_epoch)
	if left is not None and left < TOKEN_WARN_DAYS:
		return check(
			"ads_token", "Ads token", WARN, f"Ads token expires in {max(left, 0):.1f} days. Create a new one."
		)
	write = [s for s in ADS_WRITE_SCOPES if s in scopes]
	if write:
		return check(
			"ads_token",
			"Ads token",
			WARN,
			f"Ads token also has write permission ({', '.join(write)}). Jarz Social only reads ads: "
			"use a read-only token (ads_read) so a mistake can never touch campaigns.",
		)
	return check("ads_token", "Ads token", OK, "Ads token is valid and read-only.")


def limit_check(resp: dict) -> dict:
	row = ((resp or {}).get("data") or [{}])[0]
	used = row.get("quota_usage")
	total = (row.get("config") or {}).get("quota_total")
	if used is None or not total:
		return check("limit", "Publishing limit", OK, "Instagram did not report a publishing quota.")
	pct = used * 100.0 / total
	if pct >= QUOTA_WARN_PCT:
		return check(
			"limit",
			"Publishing limit",
			WARN,
			f"Instagram publishing quota is {used}/{total} for the last 24 hours ({pct:.0f}%). "
			"Move some posts to later slots.",
		)
	return check("limit", "Publishing limit", OK, f"Instagram publishing quota {used}/{total} in 24 hours.")


def ad_account_check(resp: dict) -> dict:
	try:
		status = int((resp or {}).get("account_status"))
	except (TypeError, ValueError):
		status = None
	name = (resp or {}).get("name") or "ad account"
	if status == 1:
		return check("ad_account", "Ad account", OK, f"{name} is active.")
	label = ACCOUNT_STATUS.get(status, f"status {status}")
	level = WARN if status in ACCOUNT_STATUS_WARN else FAIL
	return check(
		"ad_account",
		"Ad account",
		level,
		f"{name} is {label}, so ads data may stop. Fix it in Meta Ads Manager (payment or review).",
	)


def in_window(slot_time, now: datetime, minutes: int) -> bool:
	"""True when ``slot_time`` falls between now and now + ``minutes``."""
	if not slot_time:
		return False
	at = slot_time if isinstance(slot_time, datetime) else datetime.fromisoformat(str(slot_time))
	return now <= at <= now + timedelta(minutes=minutes)


def needs_recheck(last_checked_at, last_status, now: datetime, hours: int = RECHECK_HOURS) -> bool:
	"""Re-run the check when it never ran, is older than ``hours`` or was not ok."""
	if not last_checked_at or last_status != OK:
		return True
	at = (
		last_checked_at
		if isinstance(last_checked_at, datetime)
		else datetime.fromisoformat(str(last_checked_at))
	)
	return at <= now - timedelta(hours=hours)


def alert_for_change(previous: str | None, current: str) -> str | None:
	"""'problem' (ok -> warn/fail, warn -> fail), 'recovered' (fail -> ok) or None."""
	prev = previous or OK
	if prev == OK and current in (WARN, FAIL):
		return "problem"
	if prev == WARN and current == FAIL:
		return "problem"
	if prev == FAIL and current == OK:
		return "recovered"
	return None


def build_report(checks: list[dict]) -> str:
	tag = {OK: "OK  ", WARN: "WARN", FAIL: "FAIL"}
	return "\n".join(f"[{tag.get(c['status'], '?')}] {c['label']}: {c['message']}" for c in checks)


def first_failure(checks: list[dict]) -> str:
	"""The first fail message (or warn), for 'post will fail because ...'."""
	for level in (FAIL, WARN):
		for c in checks:
			if c["status"] == level:
				return f"{c['label']}: {c['message']}"
	return "unknown problem"


def _clean(text) -> str:
	return str(meta_client.redact(str(text)))[:400]


# --------------------------------------------------------------------------- individual checks


def _debug_token(token: str) -> dict:
	res = meta_client.graph_get("debug_token", {"input_token": token}, token=token, step="health_debug_token")
	return res.get("data") or {}


def _check_token(settings, comments_enabled, now_epoch) -> tuple[dict, dict]:
	token = meta_client._default_token(settings)
	if not token:
		return check(
			"token", "Access token", FAIL, "No access token is saved. Paste the system-user token."
		), {}
	try:
		data = _debug_token(token)
	except MetaAPIError as err:
		return check(
			"token",
			"Access token",
			FAIL,
			f"Meta refused to inspect the token ({_clean(err)}). Create a new system-user token.",
		), {}
	return token_check(data, comments_enabled, now_epoch), data


def _check_instagram(settings) -> dict:
	if not settings.get("ig_user_id"):
		return check(
			"instagram", "Instagram account", FAIL, "Instagram Business Account ID is empty. Fill it in."
		)
	try:
		prof = meta_client.graph_get(
			settings.ig_user_id, {"fields": "username,followers_count"}, step="health_profile"
		)
	except MetaAPIError as err:
		return check(
			"instagram",
			"Instagram account",
			FAIL,
			f"Cannot read the Instagram account ({_clean(err)}). Check the ID and that the token owner "
			"still has access to it.",
		)
	return check(
		"instagram",
		"Instagram account",
		OK,
		f"@{prof.get('username')} reachable, {prof.get('followers_count', '?')} followers.",
	)


def _check_limit(settings) -> dict:
	if not settings.get("ig_user_id"):
		return check("limit", "Publishing limit", WARN, "Skipped: no Instagram ID.")
	try:
		resp = meta_client.graph_get(
			f"{settings.ig_user_id}/content_publishing_limit",
			{"fields": "quota_usage,config"},
			step="health_limit",
		)
	except MetaAPIError as err:
		return check(
			"limit", "Publishing limit", WARN, f"Could not read the publishing quota ({_clean(err)})."
		)
	return limit_check(resp)


def _check_page(settings) -> dict:
	page_id = settings.get("fb_page_id")
	if not page_id:
		return check("page", "Facebook Page", OK, "No Facebook Page set: Instagram only.")
	try:
		res = meta_client.graph_get(
			page_id, {"fields": "access_token"}, channel="Facebook", step="health_page_token"
		)
		page_token = res.get("access_token")
		if not page_token:
			return check(
				"page",
				"Facebook Page",
				FAIL,
				"Meta gave no Page token. The token needs pages_show_list and a role on the Page.",
			)
		page = meta_client.graph_get(
			page_id, {"fields": "name"}, token=page_token, channel="Facebook", step="health_page"
		)
	except MetaAPIError as err:
		return check(
			"page",
			"Facebook Page",
			FAIL,
			f"Cannot reach the Facebook Page ({_clean(err)}). Check the Page ID and the token's access to the Page.",
		)
	return check("page", "Facebook Page", OK, f"Page {page.get('name') or page_id} reachable.")


def _check_ads(settings, now_epoch) -> list[dict]:
	out = []
	token, source = ads_read_token(settings)
	if not token:
		return [check("ads_token", "Ads token", FAIL, "Ads sync is on but no Ads Access Token is saved.")]
	try:
		tok = ads_token_check(_debug_ads(token), now_epoch)
		if source == "meta_capi" and isinstance(tok, dict):
			tok["message"] = f"{tok.get('message', '')} (token from Meta CAPI Settings)".strip()
		out.append(tok)
	except MetaAPIError as err:
		return [
			check("ads_token", "Ads token", FAIL, f"Meta refused to inspect the ads token ({_clean(err)}).")
		]
	if not settings.get("ad_account_id"):
		out.append(check("ad_account", "Ad account", FAIL, "Ad Account Id is empty."))
		return out
	try:
		resp = meta_client.graph_get(
			settings.ad_account_id,
			{"fields": "name,account_status"},
			token=token,
			channel="Ads",
			step="health_ad_account",
		)
	except MetaAPIError as err:
		out.append(check("ad_account", "Ad account", FAIL, f"Cannot read the ad account ({_clean(err)})."))
		return out
	out.append(ad_account_check(resp))
	return out


def _debug_ads(token: str) -> dict:
	try:
		res = meta_client.graph_get(
			"debug_token", {"input_token": token}, token=token, channel="Ads", step="health_debug_ads"
		)
		return res.get("data") or {}
	except MetaAPIError as err:
		# A system user that is not a developer of its app may not debug its own token (code 100,
		# seen on prod 2026-10-25); /me/permissions still lists the granted scopes.
		if getattr(err, "code", None) != 100:
			raise
	res = meta_client.graph_get("me/permissions", {}, token=token, channel="Ads", step="health_ads_perms")
	granted = [p.get("permission") for p in (res.get("data") or []) if p.get("status") == "granted"]
	return {"is_valid": True, "scopes": granted}


def _check_public_url() -> dict:
	"""Best effort: Instagram downloads media from our site, so it must answer 200 over HTTPS."""
	url = get_url()
	if not str(url).lower().startswith("https://"):
		return check(
			"public_url",
			"Public site URL",
			WARN,
			f"Site URL {url} is not HTTPS. Instagram can only fetch media over HTTPS: set the site's host_name.",
		)
	try:
		resp = requests.get(url, timeout=10, allow_redirects=True)
	except Exception as exc:
		return check(
			"public_url",
			"Public site URL",
			WARN,
			f"Could not reach {url} from the server ({type(exc).__name__}). Instagram must be able to reach it.",
		)
	if resp.status_code != 200:
		return check(
			"public_url",
			"Public site URL",
			WARN,
			f"{url} answered HTTP {resp.status_code}, not 200. Instagram fetches media from this site.",
		)
	return check("public_url", "Public site URL", OK, f"{url} answers HTTP 200 over HTTPS.")


def _safe(fn, key, label, *args):
	"""Run one check; an unexpected bug becomes a fail row instead of killing the whole report."""
	try:
		return fn(*args)
	except Exception as exc:
		return check(
			key, label, FAIL, f"Check crashed unexpectedly ({type(exc).__name__}). See the Error Log."
		)


# --------------------------------------------------------------------------- persistence


def _to_system_datetime(epoch):
	if not epoch:
		return None
	try:
		naive = datetime.fromtimestamp(float(epoch), tz=timezone.utc).replace(tzinfo=None)
		return frappe.utils.convert_utc_to_system_timezone(naive).replace(tzinfo=None)
	except Exception:
		return None


def _persist(status, report, token_expiry, missing, snapshot):
	frappe.db.set_value(
		SETTINGS,
		SETTINGS,
		{
			"health_status": status,
			"health_checked_at": now_datetime(),
			"health_report": report,
			"token_expires_at": _to_system_datetime(token_expiry),
			"missing_scopes": ", ".join(missing),
			"rate_limit_usage_pct": snapshot.get("usage_pct") or 0,
			"rate_limit_pause_until": snapshot.get("pause_until"),
		},
	)
	frappe.db.commit()


def _cache_once(key: str) -> bool:
	"""True the first time ``key`` is seen within ALERT_TTL_S (and marks it)."""
	try:
		cache = frappe.cache()
		if cache.get_value(key):
			return False
		cache.set_value(key, 1, expires_in_sec=ALERT_TTL_S)
	except Exception:
		return True
	return True


# --------------------------------------------------------------------------- entry points


def run_check(notify: bool = True) -> dict:
	"""Run every check. Returns ``{status, checks, report, ...}``; never contains a token."""
	settings = frappe.get_single(SETTINGS)
	now_epoch = time.time()
	comments_enabled = bool(cint(settings.get("comments_sync_enabled")))

	checks: list[dict] = []
	token_data: dict = {}
	try:
		token_row, token_data = _check_token(settings, comments_enabled, now_epoch)
	except Exception as exc:
		token_row = check(
			"token", "Access token", FAIL, f"Check crashed unexpectedly ({type(exc).__name__})."
		)
	checks.append(token_row)
	checks.append(_safe(_check_instagram, "instagram", "Instagram account", settings))
	checks.append(_safe(_check_limit, "limit", "Publishing limit", settings))
	checks.append(_safe(_check_page, "page", "Facebook Page", settings))
	if cint(settings.get("ads_sync_enabled")):
		try:
			checks.extend(_check_ads(settings, now_epoch))
		except Exception as exc:
			checks.append(check("ads", "Ads", FAIL, f"Check crashed unexpectedly ({type(exc).__name__})."))
	checks.append(_safe(_check_public_url, "public_url", "Public site URL"))

	status = overall_status(checks)
	report = build_report(checks)
	missing = missing_scopes(token_data.get("scopes"), comments_enabled) if token_data.get("is_valid") else []
	previous = frappe.db.get_single_value(SETTINGS, "health_status")
	snapshot = meta_client.usage_snapshot()
	_persist(status, report, token_data.get("expires_at"), missing, snapshot)

	if notify:
		_notify(previous, status, report, checks, token_data, now_epoch)

	return {
		"status": status,
		"previous_status": previous,
		"checks": checks,
		"report": report,
		"missing_scopes": missing,
		"token_expires_at": token_data.get("expires_at") or None,
		"rate_limit": {
			"usage_pct": snapshot.get("usage_pct"),
			"paused": snapshot.get("paused"),
			"pause_until": str(snapshot["pause_until"]) if snapshot.get("pause_until") else None,
		},
	}


def _notify(previous, status, report, checks, token_data, now_epoch):
	change = alert_for_change(previous, status)
	if change == "problem":
		send_alert(f"Meta connection {status.upper()}", f"{first_failure(checks)}\n\n{report}")
	elif change == "recovered":
		send_alert("Meta connection recovered", "All health checks are OK again.\n\n" + report)
	left = days_until(token_data.get("expires_at"), now_epoch) if token_data.get("is_valid") else None
	if left is not None and left < TOKEN_WARN_DAYS and change != "problem":
		stamp = now_datetime().date().isoformat()
		if _cache_once(f"jarz_social:token_expiry_alert:{stamp}"):
			send_alert(
				"Meta token expires soon", f"The access token expires in {max(left, 0):.1f} days.\n\n{report}"
			)


def daily_check() -> dict:
	"""Cron 06:00 daily."""
	return run_check(notify=True)


def precheck_upcoming() -> dict:
	"""Cron every 10 min. Check the connection shortly before a post is due, alert once per post."""
	if not cint(frappe.db.get_single_value(SETTINGS, "publishing_enabled")):
		return {"skipped": "publishing off"}
	window = cint(frappe.db.get_single_value(SETTINGS, "health_check_before_post_min")) or 30
	now = now_datetime()
	rows = frappe.get_all(
		"Social Post",
		filters={"status": "Scheduled", "slot_time": ("<=", now + timedelta(minutes=window))},
		fields=["name", "slot_time"],
		order_by="slot_time asc",
		limit_page_length=50,
	)
	posts = [r for r in rows if in_window(r.get("slot_time"), now, window)]
	if not posts:
		return {"posts": 0}
	last_at = frappe.db.get_single_value(SETTINGS, "health_checked_at")
	last_status = frappe.db.get_single_value(SETTINGS, "health_status")
	if needs_recheck(last_at, last_status, now):
		result = run_check(notify=True)
	else:
		result = {"status": OK, "checks": []}
	if result["status"] != FAIL:
		return {"posts": len(posts), "status": result["status"]}
	reason = first_failure(result["checks"])
	alerted = []
	for row in posts:
		if _cache_once(f"jarz_social:precheck_alert:{row['name']}"):
			send_alert(
				f"Post {row['name']} at {row['slot_time']} will fail: {reason}",
				f"{reason}\n\nFix it before the slot or the post will fail.",
				social_post=row["name"],
			)
			alerted.append(row["name"])
	return {"posts": len(posts), "status": FAIL, "alerted": alerted}


def stuck_publishing_alert() -> dict:
	"""Cron every 10 min. One alert per post that sits in Publishing for over 30 minutes."""
	cutoff = now_datetime() - timedelta(minutes=STUCK_MINUTES)
	rows = frappe.get_all(
		"Social Post",
		filters={"status": "Publishing", "modified": ("<", cutoff)},
		fields=["name", "modified"],
		limit_page_length=50,
	)
	alerted = []
	for row in rows:
		if _cache_once(f"jarz_social:stuck_alert:{row['name']}"):
			send_alert(
				f"Post {row['name']} stuck in Publishing",
				f"It has been in Publishing since {row['modified']}. Check Instagram first: it may already "
				"be live. If not, open the post and press Retry (RUNBOOK: stuck in Publishing).",
				social_post=row["name"],
			)
			alerted.append(row["name"])
	return {"stuck": len(rows), "alerted": alerted}
