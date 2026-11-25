"""Read-only Meta Marketing API sync: ad-level daily insights -> Social Ad / Social Ad Daily.

NEVER writes to the ad account: only GET calls, plus the one POST that Meta defines for
starting an *asynchronous insights report* (a read job, it creates nothing in the account).

Sources (Meta Marketing API):
- Insights edge + fields:  https://developers.facebook.com/docs/marketing-api/reference/ad-account/insights
  (inline_link_clicks, actions, action_values, video_play_actions, video_p25_watched_actions,
  video_avg_time_watched_actions are lists of AdsActionStats = [{"action_type", "value"}, ...])
- Insights guide:          https://developers.facebook.com/docs/marketing-api/insights
- Ad creative fields:      https://developers.facebook.com/docs/marketing-api/reference/ad-creative
  (effective_instagram_media_id, effective_object_story_id "<pageid>_<postid>", instagram_permalink_url,
  object_type, thumbnail_url)
- Ad object:               https://developers.facebook.com/docs/marketing-api/reference/adgroup
- Async report runs:       https://developers.facebook.com/docs/marketing-api/insights/best-practices
  and https://developers.facebook.com/docs/marketing-api/reference/ad-report-run
  POST /act_<id>/insights -> {"report_run_id"}; GET /<report_run_id>?fields=async_status,
  async_percent_completion; when async_status == "Job Completed" read GET /<report_run_id>/insights.
- Rate limits:             https://developers.facebook.com/docs/graph-api/overview/rate-limiting
  (codes 4, 17, 32, 613; insights/ads management 80000-series; usage in the
  x-business-use-case-usage / x-fb-ads-insights-throttle response headers).
- Permissions:             https://developers.facebook.com/docs/marketing-api/overview/authorization
  (`ads_read` is enough to read insights; the system user needs access to the ad account).

Pure parsing/aggregation lives in plain functions (parse_actions, map_daily_row, rollup,
match_post) so they test without a site.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

import frappe
from frappe.utils import cint, flt
from jarz_social.services.ads_token import ads_read_token

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Purchases, in priority order. `omni_purchase` already includes the pixel + app + offline
#: variants, so the first present key wins (adding them would double count).
PURCHASE_KEYS = ("omni_purchase", "purchase", "offsite_conversion.fb_pixel_purchase")
#: Click-to-message conversations started (7-day attribution variant).
MESSAGING_KEYS = ("onsite_conversion.messaging_conversation_started_7d",)
#: In `actions`, `video_view` is a 3-second video play (Meta's definition).
VIDEO_3S_KEYS = ("video_view",)

_CREATIVE_FIELDS = (
	"creative{id,object_type,video_id,thumbnail_url,effective_instagram_media_id,"
	"effective_object_story_id,instagram_permalink_url}"
)
# The fields the sync always read. If Meta refuses the account-structure fields below, the sync falls back to these,
# so the ads numbers keep coming in (the paid rulebook then says the structure is not available).
BASE_AD_FIELDS = "id,name,status,effective_status,created_time,campaign{id,name,objective},adset{id,name}," + _CREATIVE_FIELDS
AD_FIELDS = (
	"id,name,status,effective_status,created_time,"
	"campaign{id,name,objective,effective_status,daily_budget,created_time},"
	"adset{id,name,effective_status,daily_budget,daily_min_spend_target,learning_stage_info,start_time,created_time},"
	+ _CREATIVE_FIELDS
)

INSIGHT_FIELDS = (
	"ad_id,ad_name,campaign_name,spend,impressions,reach,frequency,clicks,inline_link_clicks,"
	"ctr,cpm,cpc,actions,action_values,video_play_actions,video_thruplay_watched_actions,"
	"video_p25_watched_actions,video_p50_watched_actions,video_p75_watched_actions,"
	"video_p100_watched_actions,video_avg_time_watched_actions"
)

#: Meta error codes meaning "slow down" (app / user / page / custom / ads-insights limits).
RATE_LIMIT_CODES = {4, 17, 32, 613, 80000, 80003, 80004}
#: Code 1 / 5xx with this wording = the sync query is too heavy -> use an async report run.
TOO_MUCH_DATA_HINTS = ("reduce the amount of data", "timed out", "timeout", "unknown error")

PAGE_LIMIT = 500
#: The ads edge with nested creative fields; Meta answered code 1 for 100 per page on prod.
ADS_PAGE_LIMIT = 50
MAX_PAGES = 400
CHUNK_DAYS = 7
ASYNC_POLL_MAX_SECONDS = 600
RESUME_CACHE_KEY = "jarz_social_ads_resume_since"

SUM_KEYS = (
	"spend", "impressions", "reach", "clicks", "link_clicks", "video_plays_3s", "thruplays",
	"purchases", "purchase_value", "messaging_conversations",
)


class AdsRateLimited(Exception):
	"""Raised internally to stop the run cleanly; `sync` catches it and reports resume point."""

	def __init__(self, message: str, resume_since: str | None = None):
		super().__init__(message)
		self.resume_since = resume_since


# ---------------------------------------------------------------------------
# Plain parsing / aggregation functions (no frappe DB)
# ---------------------------------------------------------------------------

def safe_div(a: Any, b: Any) -> float:
	b = flt(b)
	return flt(a) / b if b else 0.0


def parse_actions(actions: Any, keys: Iterable[str]) -> float:
	"""Value of the FIRST key in `keys` present in a Meta AdsActionStats list; 0 if none.

	First-present (not sum) because e.g. `omni_purchase` already contains the pixel purchases.
	"""
	if not actions or isinstance(actions, str):
		return 0.0
	by_type: dict[str, float] = {}
	for row in actions:
		if isinstance(row, dict) and row.get("action_type") is not None:
			by_type[str(row["action_type"])] = by_type.get(str(row["action_type"]), 0.0) + flt(row.get("value"))
	for key in keys:
		if key in by_type:
			return by_type[key]
	return 0.0


def parse_video_stat(stats: Any) -> float:
	"""video_* fields: list with one entry (action_type "video_view"); take it, else the first."""
	if not stats or isinstance(stats, str):
		return 0.0
	v = parse_actions(stats, ("video_view",))
	if v:
		return v
	first = stats[0] if isinstance(stats, list) and stats else None
	return flt(first.get("value")) if isinstance(first, dict) else 0.0


def map_daily_row(ins: dict) -> dict:
	"""One Meta insights row (level=ad, time_increment=1) -> Social Ad Daily field values."""
	impressions = cint(ins.get("impressions"))
	clicks = cint(ins.get("clicks"))
	spend = flt(ins.get("spend"))
	actions = ins.get("actions")
	values = ins.get("action_values")
	return {
		"ad_id": str(ins.get("ad_id") or ""),
		"date": str(ins.get("date_start") or "")[:10],
		"spend": spend,
		"impressions": impressions,
		"reach": cint(ins.get("reach")),
		"frequency": flt(ins.get("frequency")),
		"clicks": clicks,
		"link_clicks": cint(ins.get("inline_link_clicks")),
		"ctr": safe_div(clicks, impressions) * 100,
		"cpm": safe_div(spend, impressions) * 1000,
		"cpc": safe_div(spend, clicks),
		"video_plays_3s": cint(parse_actions(actions, VIDEO_3S_KEYS)),
		"thruplays": cint(parse_video_stat(ins.get("video_thruplay_watched_actions"))),
		"video_p25": cint(parse_video_stat(ins.get("video_p25_watched_actions"))),
		"video_p50": cint(parse_video_stat(ins.get("video_p50_watched_actions"))),
		"video_p75": cint(parse_video_stat(ins.get("video_p75_watched_actions"))),
		"video_p100": cint(parse_video_stat(ins.get("video_p100_watched_actions"))),
		"avg_watch_time_s": parse_video_stat(ins.get("video_avg_time_watched_actions")),
		"purchases": cint(parse_actions(actions, PURCHASE_KEYS)),
		"purchase_value": parse_actions(values, PURCHASE_KEYS),
		"messaging_conversations": cint(parse_actions(actions, MESSAGING_KEYS)),
		"raw_actions": json.dumps({"actions": actions or [], "action_values": values or []}),
	}


def rollup(daily_rows: Iterable[dict]) -> dict:
	"""Lifetime (or range) totals from daily rows. Ratios are computed from the sums.

	`reach` is the SUM of daily reach: Meta cannot give a de-duplicated multi-day reach without
	a separate un-broken-down query, so treat it as an upper bound (frequency is therefore a
	lower bound).
	"""
	tot = {k: 0.0 for k in SUM_KEYS}
	first = last = None
	for row in daily_rows:
		for k in SUM_KEYS:
			tot[k] += flt(row.get(k))
		d = str(row.get("date") or "")[:10]
		if d and flt(row.get("spend")) > 0:
			first = d if first is None or d < first else first
			last = d if last is None or d > last else last
	return {
		"spend": tot["spend"],
		"impressions": int(tot["impressions"]),
		"reach": int(tot["reach"]),
		"frequency": safe_div(tot["impressions"], tot["reach"]),
		"clicks": int(tot["clicks"]),
		"link_clicks": int(tot["link_clicks"]),
		"ctr": safe_div(tot["clicks"], tot["impressions"]) * 100,
		"cpm": safe_div(tot["spend"], tot["impressions"]) * 1000,
		"cpc": safe_div(tot["spend"], tot["clicks"]),
		"video_plays": int(tot["video_plays_3s"]),
		"thruplays": int(tot["thruplays"]),
		"hook_rate": safe_div(tot["video_plays_3s"], tot["impressions"]) * 100,
		"hold_rate": safe_div(tot["thruplays"], tot["video_plays_3s"]) * 100,
		"purchases": int(tot["purchases"]),
		"purchase_value": tot["purchase_value"],
		"roas": safe_div(tot["purchase_value"], tot["spend"]),
		"cost_per_purchase": safe_div(tot["spend"], tot["purchases"]),
		"messaging_conversations": int(tot["messaging_conversations"]),
		"cost_per_message": safe_div(tot["spend"], tot["messaging_conversations"]),
		"first_spend_date": first,
		"last_spend_date": last,
	}


def aggregate_by_ad(daily_rows: Iterable[dict]) -> dict[str, dict]:
	"""{ad_id: rollup(rows of that ad)} - used by the reports."""
	grouped: dict[str, list[dict]] = {}
	for row in daily_rows:
		grouped.setdefault(str(row.get("ad_id")), []).append(row)
	return {ad_id: rollup(rows) for ad_id, rows in grouped.items()}


def _id_tail(value: str) -> str:
	return str(value or "").split("_")[-1]


def match_post(ad: dict, posts_by_media: dict[str, str], posts_by_fb: dict[str, str]) -> tuple[str | None, str]:
	"""Find the Social Post an ad boosts. Returns (post_name | None, match_method | "").

	1. ad.instagram_media_id == Social Post.ig_media_id
	2. ad.fb_post_id (effective_object_story_id "<page>_<post>") ends with Social Post.fb_post_id
	   (the post's id may be stored as "<page>_<post>" or bare "<post>").
	"""
	media = str(ad.get("instagram_media_id") or "")
	if media and media in posts_by_media:
		return posts_by_media[media], "instagram_media_id"
	story = str(ad.get("fb_post_id") or "")
	if story:
		for fb_id, name in posts_by_fb.items():
			if fb_id and (story == fb_id or _id_tail(story) == _id_tail(fb_id)):
				return name, "fb_post_id"
	return None, ""


def creative_type(creative: dict | None) -> str:
	creative = creative or {}
	if creative.get("video_id") or creative.get("object_type") == "VIDEO":
		return "video"
	obj = str(creative.get("object_type") or "")
	if obj == "PHOTO":
		return "image"
	return obj.lower()


def _naive(value) -> str | None:
	"""A Meta timestamp ("2026-10-01T09:00:00+0300") as a naive local string, or None."""
	text = str(value or "")
	return text[:19].replace("T", " ") if text else None


def map_ad(ad: dict) -> dict:
	"""Meta ad node -> Social Ad fields (no totals)."""
	creative = ad.get("creative") or {}
	campaign = ad.get("campaign") or {}
	adset = ad.get("adset") or {}
	created = str(ad.get("created_time") or "")
	return {
		"ad_id": str(ad.get("id") or ""),
		"ad_name": ad.get("name") or "",
		"status": ad.get("status") or "",
		"effective_status": ad.get("effective_status") or "",
		"campaign_id": campaign.get("id") or "",
		"campaign_name": campaign.get("name") or "",
		"objective": campaign.get("objective") or "",
		"adset_id": adset.get("id") or "",
		"adset_name": adset.get("name") or "",
		"creative_id": creative.get("id") or "",
		"creative_type": creative_type(creative),
		"thumbnail_url": creative.get("thumbnail_url") or "",
		"instagram_media_id": creative.get("effective_instagram_media_id") or "",
		"fb_post_id": creative.get("effective_object_story_id") or "",
		# "2026-10-01T09:00:00+0300" -> naive local string
		"created_time": created[:19].replace("T", " ") if created else None,
		# the account structure the paid rulebook reads (jobs/paid_rules.py); budgets arrive in minor units (piastres)
		"campaign_status": campaign.get("effective_status") or "",
		"campaign_budget": flt(campaign.get("daily_budget")) / 100,
		"campaign_created_time": _naive(campaign.get("created_time")),
		"adset_status": adset.get("effective_status") or "",
		"adset_budget": flt(adset.get("daily_budget")) / 100,
		"adset_min_spend": flt(adset.get("daily_min_spend_target")) / 100,
		"adset_learning": ((adset.get("learning_stage_info") or {}).get("status") or ""),
		"adset_start_time": _naive(adset.get("start_time")),
		"adset_created_time": _naive(adset.get("created_time")),
	}


def post_paid_totals(ad_rollups: Iterable[dict]) -> dict:
	"""Sum of the lifetime rollups of all ads of one post -> Social Post paid fields."""
	spend = value = 0.0
	purchases = count = 0
	for r in ad_rollups:
		count += 1
		spend += flt(r.get("spend"))
		value += flt(r.get("purchase_value"))
		purchases += cint(r.get("purchases"))
	return {
		"ad_count": count,
		"ad_spend": spend,
		"ad_purchases": purchases,
		"ad_purchase_value": value,
		"ad_roas": safe_div(value, spend),
	}


# ---------------------------------------------------------------------------
# Meta access (read-only)
# ---------------------------------------------------------------------------

def _mc():
	from jarz_social.services import meta_client

	return meta_client


def _is_meta_error(exc: Exception) -> bool:
	return type(exc).__name__ == "MetaAPIError"


def _is_rate_limit(exc: Exception) -> bool:
	code = cint(getattr(exc, "code", 0))
	subcode = cint(getattr(exc, "subcode", 0))
	status = cint(getattr(exc, "http_status", 0))
	return code in RATE_LIMIT_CODES or subcode in RATE_LIMIT_CODES or status == 429


def _is_too_much_data(exc: Exception) -> bool:
	code = cint(getattr(exc, "code", 0))
	status = cint(getattr(exc, "http_status", 0))
	msg = str(exc).lower()
	return code in (1, 2) or status >= 500 or any(h in msg for h in TOO_MUCH_DATA_HINTS)


def _get(path: str, params: dict, token: str) -> dict:
	return _mc().graph_get(path, params, token=token)


def _paged(path: str, params: dict, token: str, min_limit: int | None = None) -> Iterable[dict]:
	"""Yield every row of a paged edge, following paging.cursors.after while paging.next exists.

	With `min_limit`, a "too much data" error halves the page size and retries the same page,
	down to `min_limit` (nested creative fields make big pages fail; 100 ads failed on prod).
	"""
	params = dict(params)
	for _ in range(MAX_PAGES):
		while True:
			try:
				resp = _get(path, params, token) or {}
				break
			except Exception as exc:
				limit = cint(params.get("limit"))
				if not (min_limit and limit > min_limit and _is_meta_error(exc)
						and not _is_rate_limit(exc) and _is_too_much_data(exc)):
					raise
				params["limit"] = max(min_limit, limit // 2)
		yield from resp.get("data") or []
		paging = resp.get("paging") or {}
		after = (paging.get("cursors") or {}).get("after")
		if not (paging.get("next") and after):
			return
		params["after"] = after
	raise RuntimeError(f"Paging did not finish after {MAX_PAGES} pages for {path}")


def _insight_params(since: str, until: str) -> dict:
	return {
		"level": "ad",
		"time_increment": "1",
		"time_range": json.dumps({"since": since, "until": until}),
		"fields": INSIGHT_FIELDS,
		# Same attribution as Ads Manager's account setting (7d click + 1d view by default).
		"use_unified_attribution_setting": "true",
		"limit": PAGE_LIMIT,
	}


def _fetch_insights_async(account: str, since: str, until: str, token: str) -> Iterable[dict]:
	"""Start a report run, poll it, then page its results. Read-only job."""
	mc = _mc()
	started = mc.graph_post(f"{account}/insights", _insight_params(since, until), token=token)
	run_id = (started or {}).get("report_run_id")
	if not run_id:
		raise RuntimeError("Meta did not return a report_run_id")
	deadline = time.time() + ASYNC_POLL_MAX_SECONDS
	delay = 3
	while True:
		status = _get(str(run_id), {"fields": "async_status,async_percent_completion"}, token) or {}
		state = status.get("async_status")
		if state == "Job Completed":
			break
		if state in ("Job Failed", "Job Skipped"):
			raise RuntimeError(f"Meta report run {run_id} ended as {state}")
		if time.time() > deadline:
			raise RuntimeError(f"Meta report run {run_id} still {state} after {ASYNC_POLL_MAX_SECONDS}s")
		time.sleep(delay)
		delay = min(delay * 2, 30)
	return _paged(f"{run_id}/insights", {"limit": PAGE_LIMIT}, token)


def fetch_insights(account: str, since: str, until: str, token: str) -> list[dict]:
	"""Daily ad-level insight rows for [since, until]; sync call first, async run if too heavy."""
	try:
		return list(_paged(f"{account}/insights", _insight_params(since, until), token))
	except Exception as exc:
		if not _is_meta_error(exc):
			raise
		if _is_rate_limit(exc):
			raise AdsRateLimited(str(exc), since) from exc
		if _is_too_much_data(exc):
			try:
				return list(_fetch_insights_async(account, since, until, token))
			except Exception as exc2:
				if _is_meta_error(exc2) and _is_rate_limit(exc2):
					raise AdsRateLimited(str(exc2), since) from exc2
				raise
		raise


STRUCTURE_CONFIG_KEY = "jarz_ads_structure_fields"


def structure_fields_on() -> bool:
	"""The structure fields are asked for only where the site config says so (``bench set-config
	jarz_ads_structure_fields 1``): staging proves them first; a site without the key reads exactly what it always read."""
	try:
		return bool(int(frappe.conf.get(STRUCTURE_CONFIG_KEY) or 0))
	except (TypeError, ValueError, AttributeError):
		return False


def fetch_ads(account: str, token: str) -> list[dict]:
	"""Every ad; with the structure fields switched on, also its campaign and ad-set structure. If Meta refuses those
	fields (an error that is not a rate limit), the ads are read again with the fields the sync always used, and the
	refusal is logged."""
	if not structure_fields_on():
		return list(_paged(f"{account}/ads", {"fields": BASE_AD_FIELDS, "limit": ADS_PAGE_LIMIT}, token, min_limit=5))
	try:
		return list(_paged(f"{account}/ads", {"fields": AD_FIELDS, "limit": ADS_PAGE_LIMIT}, token, min_limit=5))
	except Exception as exc:
		if not _is_meta_error(exc) or _is_rate_limit(exc) or _is_too_much_data(exc):
			raise
		_log_structure_refused(exc)
	return list(_paged(f"{account}/ads", {"fields": BASE_AD_FIELDS, "limit": ADS_PAGE_LIMIT}, token, min_limit=5))


def _log_structure_refused(exc: Exception) -> None:
	try:
		frappe.log_error(title="Ads sync: structure fields refused, read without them", message=str(exc)[:2000])
	except Exception:
		pass


def date_chunks(since: str, until: str, days: int = CHUNK_DAYS) -> list[tuple[str, str]]:
	start, end = date.fromisoformat(since), date.fromisoformat(until)
	out = []
	while start <= end:
		stop = min(start + timedelta(days=days - 1), end)
		out.append((start.isoformat(), stop.isoformat()))
		start = stop + timedelta(days=1)
	return out


# ---------------------------------------------------------------------------
# Database writes
# ---------------------------------------------------------------------------

def _upsert_ad(fields: dict, existing: dict | None) -> None:
	ad_id = fields["ad_id"]
	if existing is None:
		doc = frappe.get_doc({"doctype": "Social Ad", **fields})
		doc.flags.ignore_permissions = True
		doc.insert(ignore_permissions=True, ignore_if_duplicate=True)
		return
	changed = {k: v for k, v in fields.items() if k != "ad_id" and (existing.get(k) or "") != (v or "")}
	if changed:
		frappe.db.set_value("Social Ad", ad_id, changed, update_modified=False)


def _upsert_daily(row: dict, existing_names: set[str]) -> bool:
	"""Insert or overwrite one (ad_id, date) row. Returns True if the DB was written."""
	name = f"{row['ad_id']}-{row['date']}"
	values = {**row, "social_ad": row["ad_id"]}
	if name in existing_names:
		frappe.db.set_value("Social Ad Daily", name, {k: v for k, v in values.items() if k not in ("ad_id", "date")}, update_modified=False)
		return True
	doc = frappe.get_doc({"doctype": "Social Ad Daily", **values})
	doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=True, ignore_if_duplicate=True)
	existing_names.add(name)
	return True


def _post_indexes() -> tuple[dict[str, str], dict[str, str]]:
	posts = frappe.get_all(
		"Social Post",
		filters=[["ig_media_id", "!=", ""]],
		fields=["name", "ig_media_id"],
		limit_page_length=0,
	)
	by_media = {p["ig_media_id"]: p["name"] for p in posts}
	fb = frappe.get_all(
		"Social Post",
		filters=[["fb_post_id", "!=", ""]],
		fields=["name", "fb_post_id"],
		limit_page_length=0,
	)
	by_fb = {p["fb_post_id"]: p["name"] for p in fb}
	return by_media, by_fb


DAILY_FIELDS = ["ad_id", "date", *SUM_KEYS]


def refresh_ad_totals(ad_ids: Iterable[str]) -> dict[str, dict]:
	"""Roll up each ad's lifetime totals from ALL its daily rows, match to posts, save."""
	ad_ids = sorted(set(ad_ids))
	if not ad_ids:
		return {}
	by_media, by_fb = _post_indexes()
	rollups: dict[str, dict] = {}
	for ad_id in ad_ids:
		rows = frappe.get_all("Social Ad Daily", filters={"ad_id": ad_id}, fields=DAILY_FIELDS, limit_page_length=0)
		totals = rollup(rows)
		rollups[ad_id] = totals
		ad = frappe.db.get_value(
			"Social Ad", ad_id,
			["instagram_media_id", "fb_post_id", "social_post", "match_method"], as_dict=True,
		) or {}
		update = {k: v for k, v in totals.items() if k != "frequency"}
		if ad.get("match_method") != "manual":
			post, method = match_post(ad, by_media, by_fb)
			update["social_post"] = post
			update["match_method"] = method
		frappe.db.set_value("Social Ad", ad_id, update, update_modified=False)
	return rollups


def refresh_post_paid_fields() -> int:
	"""Write ad_count/spend/purchases/value/roas on every matched post (and zero stale ones)."""
	ads = frappe.get_all(
		"Social Ad", filters=[["social_post", "!=", ""]],
		fields=["social_post", "spend", "purchases", "purchase_value"], limit_page_length=0,
	)
	grouped: dict[str, list[dict]] = {}
	for ad in ads:
		grouped.setdefault(ad["social_post"], []).append(ad)
	stale = frappe.get_all("Social Post", filters=[["ad_count", ">", 0]], pluck="name", limit_page_length=0)
	for name in set(stale) - set(grouped):
		frappe.db.set_value("Social Post", name, post_paid_totals([]), update_modified=False)
	for name, rows in grouped.items():
		totals = post_paid_totals(rows)
		if totals["ad_spend"] > 0:
			totals["sent_to_paid"] = 1
		frappe.db.set_value("Social Post", name, totals, update_modified=False)
	return len(grouped)


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def _settings():
	return frappe.get_single("Social Account Settings")


def _today() -> str:
	return frappe.utils.nowdate()


def sync(since: str, until: str | None = None) -> dict:
	"""Pull ads + daily insights for [since, until] and refresh totals. Idempotent.

	On a rate limit it commits what it has, remembers the day to resume from (cache), and
	returns {"status": "rate_limited", ...}; the next daily_sync starts from that day.
	"""
	settings = _settings()
	account = (settings.ad_account_id or "").strip()
	token, _source = ads_read_token(settings)
	if not account or not token:
		return {"status": "not_configured"}
	if not account.startswith("act_"):
		account = "act_" + account
	until = until or _today()
	result: dict[str, Any] = {"status": "ok", "since": since, "until": until, "ads": 0, "daily_rows": 0}
	touched: set[str] = set()
	try:
		existing_ads = {a["ad_id"]: a for a in frappe.get_all("Social Ad", fields=["*"], limit_page_length=0)}
		for ad in fetch_ads(account, token):
			fields = map_ad(ad)
			if not fields["ad_id"]:
				continue
			_upsert_ad(fields, existing_ads.get(fields["ad_id"]))
			existing_ads[fields["ad_id"]] = {**fields}
			result["ads"] += 1
		frappe.db.commit()

		for chunk_since, chunk_until in date_chunks(since, until):
			rows = fetch_insights(account, chunk_since, chunk_until, token)
			existing = set(
				frappe.get_all(
					"Social Ad Daily", filters=[["date", "between", [chunk_since, chunk_until]]],
					pluck="name", limit_page_length=0,
				)
			)
			for ins in rows:
				row = map_daily_row(ins)
				if not row["ad_id"] or not row["date"]:
					continue
				if row["ad_id"] not in existing_ads:  # ad not returned by the ads edge (e.g. deleted)
					stub = {"ad_id": row["ad_id"], "ad_name": ins.get("ad_name") or row["ad_id"], "campaign_name": ins.get("campaign_name") or ""}
					_upsert_ad(stub, None)
					existing_ads[row["ad_id"]] = stub
				_upsert_daily(row, existing)
				touched.add(row["ad_id"])
				result["daily_rows"] += 1
			frappe.db.commit()
	except AdsRateLimited as exc:
		result.update(status="rate_limited", message=str(exc), resume_since=exc.resume_since)
		try:
			frappe.cache().set_value(RESUME_CACHE_KEY, exc.resume_since)
		except Exception:
			pass
		frappe.log_error(f"Ads sync stopped by Meta rate limit; resume from {exc.resume_since}: {exc}", "Jarz Social ads sync")
	else:
		try:
			frappe.cache().delete_value(RESUME_CACHE_KEY)
		except Exception:
			pass

	if touched:
		refresh_ad_totals(touched)
	result["posts_updated"] = refresh_post_paid_fields()
	if result["status"] == "ok":
		frappe.db.set_single_value("Social Account Settings", "ads_last_synced_at", frappe.utils.now_datetime())
	frappe.db.commit()
	return result


def lookback_since(days: int | None = None) -> str:
	settings = _settings()
	days = cint(days) or cint(settings.ads_lookback_days) or 7
	since = (date.fromisoformat(_today()) - timedelta(days=days)).isoformat()
	try:
		resume = frappe.cache().get_value(RESUME_CACHE_KEY)
	except Exception:
		resume = None
	if resume and str(resume) < since:
		since = str(resume)
	return since


def daily_sync() -> dict | None:
	"""Scheduler entry (06:15 Cairo). Re-pulls the last `ads_lookback_days` (Meta restates)."""
	try:
		from jarz_social.services.meta_client import should_defer
	except ImportError:  # helper not deployed yet: never defer
		should_defer = None
	if should_defer is not None and should_defer("ads"):
		return None
	if not cint(frappe.db.get_single_value("Social Account Settings", "ads_sync_enabled")):
		return None
	try:
		result = sync(lookback_since())
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Jarz Social ads daily_sync")
		return {"status": "error"}
	if (result or {}).get("status") == "ok":
		# A fatigue failure must never fail (or mask) a good sync.
		try:
			from jarz_social.services import fatigue

			fatigue.run()
		except Exception:
			frappe.log_error(frappe.get_traceback(), "Jarz Social fatigue check")
	return result
