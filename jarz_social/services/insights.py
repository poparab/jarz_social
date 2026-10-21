"""Results pull: Instagram / Facebook insights for published Social Posts.

Metric names (checked 2026-10-21):

Instagram media insights - https://developers.facebook.com/docs/instagram-platform/reference/instagram-media/insights
  * REELS: reach, views, shares, saved, likes, comments, total_interactions,
    ig_reels_avg_watch_time (ms), ig_reels_video_view_total_time (ms), reels_skip_rate,
    reposts, crossposted_views, facebook_views.
  * FEED (image / carousel parent): reach, views, shares, saved, likes, comments,
    total_interactions, follows, profile_visits, profile_activity, reposts.
  * STORY: reach, views, shares, total_interactions, replies, follows, navigation, link_clicks.
  * Deprecated: ``impressions`` (media created after 2024-07-02). ``plays`` and ``video_views``
    are not listed on the page at all: never requested.
  * Insights are not available for the children inside a carousel (album), only the parent.

Facebook post insights - https://developers.facebook.com/docs/graph-api/reference/v23.0/insights
  * ``post_media_view`` (lifetime) -> fb_views; ``post_impressions_unique`` (lifetime) -> fb_reach.
    The latter is marked "Deprecated above Graph API v25", so it is optional and dropped on
    error code 100 like every other unsupported metric.

An unsupported metric makes Graph answer error code 100: we drop the offending metric(s) and
retry once.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

import frappe
from frappe.utils import get_datetime, now_datetime

from jarz_social.services import meta_client
from jarz_social.services.meta_client import should_defer

# (bucket, window start hours, window end hours). A bucket missed beyond its window is
# pulled once, late, and still labelled with its bucket.
BUCKET_WINDOWS = (("24h", 20, 36), ("3d", 66, 90), ("7d", 160, 200))
LOOKBACK_DAYS = 9  # covers the whole 7d window (200 h = 8.3 days)

IG_METRICS = {
	"Reel": [
		"reach",
		"views",
		"shares",
		"saved",
		"likes",
		"comments",
		"total_interactions",
		"ig_reels_avg_watch_time",
		"ig_reels_video_view_total_time",
		"reels_skip_rate",
	],
	"Image": ["reach", "views", "shares", "saved", "likes", "comments"],
	"Carousel": ["reach", "views", "shares", "saved", "likes", "comments"],
	"Story": ["reach", "views", "shares", "total_interactions", "replies"],
}
FB_METRICS = ["post_media_view", "post_impressions_unique"]

RESULT_FIELDS = (
	"reach",
	"views",
	"shares",
	"saves",
	"likes",
	"comments_count",
	"avg_watch_time_ms",
	"total_watch_time_ms",
	"skip_rate",
	"shares_per_reach",
	"fb_reach",
	"fb_views",
)
SUMMARY_FIELDS = (
	"reach",
	"views",
	"shares",
	"saves",
	"likes",
	"comments_count",
	"avg_watch_time_ms",
	"skip_rate",
	"shares_per_reach",
)


# ---------------------------------------------------------------------------
# Pure helpers (no frappe state)
# ---------------------------------------------------------------------------

def bucket_for(age_hours: float, existing_buckets: Iterable[str] | None = None) -> str | None:
	"""Which age bucket (if any) a post of ``age_hours`` should be pulled for now.

	In-window and missing wins. Otherwise the earliest bucket already passed and still missing is
	pulled late. A bucket that already has a row is never returned (one row per post per bucket).
	"""
	existing = set(existing_buckets or ())
	for bucket, start, end in BUCKET_WINDOWS:
		if bucket not in existing and start <= age_hours <= end:
			return bucket
	for bucket, _start, end in BUCKET_WINDOWS:
		if bucket not in existing and age_hours > end:
			return bucket
	return None


def shares_per_reach(shares: Any, reach: Any) -> float:
	"""shares / reach * 100, 0 when reach is 0 or missing."""
	try:
		reach_n = float(reach or 0)
		shares_n = float(shares or 0)
	except (TypeError, ValueError):
		return 0.0
	if reach_n <= 0:
		return 0.0
	return round(shares_n / reach_n * 100.0, 4)


def _num(value: Any) -> float | None:
	if isinstance(value, bool):
		return None
	if isinstance(value, int | float):
		return value
	if isinstance(value, str):
		try:
			return float(value)
		except ValueError:
			return None
	return None


def parse_insights(payload: dict | None) -> dict[str, float]:
	"""Graph insights JSON -> ``{metric_name: number}``.

	Handles ``values[0].value`` (media / post insights) and ``total_value.value``. Metrics whose
	value is not a number (breakdown dicts) are skipped.
	"""
	out: dict[str, float] = {}
	for item in (payload or {}).get("data") or []:
		name = item.get("name")
		if not name:
			continue
		value = None
		values = item.get("values")
		if values:
			value = _num(values[0].get("value"))
		if value is None and isinstance(item.get("total_value"), dict):
			value = _num(item["total_value"].get("value"))
		if value is not None:
			out[name] = value
	return out


def ig_fields(metrics: dict[str, float]) -> dict[str, Any]:
	"""Map IG metric names onto Post Results field names."""
	reach = int(metrics.get("reach", 0) or 0)
	shares = int(metrics.get("shares", 0) or 0)
	fields: dict[str, Any] = {
		"reach": reach,
		"views": int(metrics.get("views", 0) or 0),
		"shares": shares,
		"saves": int(metrics.get("saved", 0) or 0),
		"likes": int(metrics.get("likes", 0) or 0),
		"comments_count": int(metrics.get("comments", 0) or 0),
		"shares_per_reach": shares_per_reach(shares, reach),
	}
	if "ig_reels_avg_watch_time" in metrics:
		fields["avg_watch_time_ms"] = int(metrics["ig_reels_avg_watch_time"])
	if "ig_reels_video_view_total_time" in metrics:
		fields["total_watch_time_ms"] = int(metrics["ig_reels_video_view_total_time"])
	if "reels_skip_rate" in metrics:
		fields["skip_rate"] = float(metrics["reels_skip_rate"])
	return fields


def fb_fields(metrics: dict[str, float]) -> dict[str, Any]:
	fields: dict[str, Any] = {}
	if "post_impressions_unique" in metrics:
		fields["fb_reach"] = int(metrics["post_impressions_unique"])
	if "post_media_view" in metrics:
		fields["fb_views"] = int(metrics["post_media_view"])
	return fields


def unsupported_metrics(message: str, requested: list[str]) -> list[str]:
	"""Metric names named in a Graph 'does not support metric' message."""
	text = message or ""
	named = [m for m in requested if re.search(rf"\b{re.escape(m)}\b", text)]
	return named


def _is_unsupported(err: Exception) -> bool:
	return str(getattr(err, "code", "")) == "100"


# ---------------------------------------------------------------------------
# Graph calls
# ---------------------------------------------------------------------------

def fetch_metrics(object_id: str, metrics: list[str], token: str | None = None) -> tuple[dict, list[str]]:
	"""GET ``/{object_id}/insights``. On code 100 drop unsupported metric(s) and retry once.

	Returns ``(parsed_metrics, dropped_metric_names)``.
	"""
	wanted = list(metrics)
	dropped: list[str] = []
	for attempt in (1, 2):
		try:
			payload = meta_client.graph_get(
				f"{object_id}/insights", {"metric": ",".join(wanted)}, token=token
			)
			return parse_insights(payload), dropped
		except meta_client.MetaAPIError as err:
			if attempt == 2 or not _is_unsupported(err):
				raise
			named = unsupported_metrics(str(err), wanted)
			if not named:
				# Message does not say which: drop the least essential, keep the core set.
				named = [m for m in wanted if m not in ("reach", "views", "shares")][-3:] or wanted[-1:]
			dropped = named
			wanted = [m for m in wanted if m not in named]
			if not wanted:
				raise
	return {}, dropped  # pragma: no cover


def _page_token(settings) -> str | None:
	page_id = getattr(settings, "fb_page_id", None)
	if not page_id:
		return None
	data = meta_client.graph_get(page_id, {"fields": "access_token"})
	return (data or {}).get("access_token")


# ---------------------------------------------------------------------------
# Frappe-facing
# ---------------------------------------------------------------------------

def _age_hours(published_at, now=None) -> float:
	now = now or now_datetime()
	return (get_datetime(now) - get_datetime(published_at)).total_seconds() / 3600.0


def _existing_buckets(post_name: str) -> set[str]:
	rows = frappe.get_all(
		"Post Results", filters={"social_post": post_name}, fields=["age_bucket"], limit_page_length=0
	)
	return {r.get("age_bucket") for r in rows if r.get("age_bucket")}


def pull_post(name: str, bucket: str = "manual") -> str | None:
	"""Pull insights for one post and write one Post Results row plus the Social Post summary.

	Returns the new Post Results name, or None when a non-manual bucket already has a row or
	the post has nothing to pull. Meta errors propagate (the caller decides to retry later).
	"""
	post = frappe.get_doc("Social Post", name)
	if post.status != "Published" or not post.ig_media_id:
		return None
	if bucket != "manual" and bucket in _existing_buckets(name):
		return None

	settings = frappe.get_single("Social Account Settings")
	ig_metrics_wanted = IG_METRICS.get(post.post_type) or IG_METRICS["Image"]
	metrics, dropped = fetch_metrics(post.ig_media_id, ig_metrics_wanted)
	fields = ig_fields(metrics)
	raw: dict[str, Any] = {"ig": metrics, "ig_dropped": dropped}

	if post.get("fb_post_id"):
		try:
			fb_metrics, fb_dropped = fetch_metrics(post.fb_post_id, FB_METRICS, token=_page_token(settings))
			fields.update(fb_fields(fb_metrics))
			raw["fb"] = fb_metrics
			raw["fb_dropped"] = fb_dropped
		except Exception as err:  # the Facebook side never fails the Instagram pull
			raw["fb_error"] = str(err)[:300]

	if bucket != "manual" and bucket in _existing_buckets(name):
		return None  # another worker got there first
	row = frappe.get_doc(
		{
			"doctype": "Post Results",
			"social_post": name,
			"pulled_at": now_datetime(),
			"age_bucket": bucket,
			"raw": json.dumps(raw, ensure_ascii=False),
			**fields,
		}
	)
	row.insert(ignore_permissions=True)

	summary = {k: fields[k] for k in SUMMARY_FIELDS if k in fields}
	summary["results_updated_at"] = now_datetime()
	frappe.db.set_value("Social Post", name, summary, update_modified=False)
	return row.name


def due_posts(now=None) -> list[tuple[str, str]]:
	"""``[(post_name, bucket)]`` for every Published post that needs a pull right now."""
	now = get_datetime(now or now_datetime())
	cutoff = now - timedelta(days=LOOKBACK_DAYS)
	posts = frappe.get_all(
		"Social Post",
		filters={
			"status": "Published",
			"published_at": [">=", cutoff],
			"ig_media_id": ["is", "set"],
			"post_type": ["!=", "Story"],
		},
		fields=["name", "published_at"],
		limit_page_length=0,
	)
	out = []
	for p in posts:
		bucket = bucket_for(_age_hours(p["published_at"], now), _existing_buckets(p["name"]))
		if bucket:
			out.append((p["name"], bucket))
	return out


def _note_deferred() -> None:
	try:
		frappe.logger("jarz_social").info("insights pull deferred: Meta rate limit pause")
	except Exception:
		pass


def pull_due() -> None:
	"""Scheduler entry (every 30 min). One failing post never stops the others."""
	if should_defer("insights"):
		_note_deferred()
		return
	for name, bucket in due_posts():
		try:
			pull_post(name, bucket)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Social insights pull failed: {name} ({bucket})")
