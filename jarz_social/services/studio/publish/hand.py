"""Hand-posted kinds (statics and carousels by the founder, story photos by the story lead): ported from the old
``ig_feed.do_hand``. The system never posts them. At slot time the poster is told; when the post appears on the
account it is matched to its slot. ``match_hand_posts`` and ``reminders`` are pure: they take the fetched account
media as an argument, so tests need no network.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

import frappe

from jarz_social.services.studio import post_rules
from jarz_social.services.studio.publish import config, resume, tell

MATCH_CHANNELS = ("Feed static", "Feed carousel")  # story photos are not in /media: the lead taps "I posted it"
MEDIA_TYPES = ("IMAGE", "CAROUSEL_ALBUM")
CAPTION_CHARS = 120  # old cap_key: first 120 characters
READY, LATE = "ready", "late"


def cap_key(text) -> str:
	"""Caption fingerprint: hashtags dropped, whitespace collapsed, lower case, first 120 characters."""
	text = re.sub(r"#\w+", " ", text or "")
	return " ".join(text.lower().split())[:CAPTION_CHARS]


def _dt(value):
	if isinstance(value, datetime):
		return value
	return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def media_time(timestamp, convert=None) -> datetime:
	"""The media's timestamp as site-local naive time. A stamp without a zone is already local."""
	t = _dt(timestamp)
	if t.tzinfo is None:
		return t
	return (convert or _to_site)(t)


def _to_site(t: datetime) -> datetime:
	from datetime import timezone

	utc = t.astimezone(timezone.utc).replace(tzinfo=None)
	return frappe.utils.convert_utc_to_system_timezone(utc).replace(tzinfo=None)


def hand_slots(posts, now, before_h) -> list[dict]:
	"""Planned static/carousel slots whose window opened (slot minus ``before_h`` has come)."""
	out = []
	for p in posts or ():
		if p.get("studio_channel") not in MATCH_CHANNELS or p.get("status") not in post_rules.PLANNED_STATES:
			continue
		if _dt(p["slot_time"]) - timedelta(hours=before_h) <= now:
			out.append(p)
	return sorted(out, key=lambda p: _dt(p["slot_time"]))


def match_hand_posts(posts, media, now, taken=(), *, before_h, convert=None) -> list[dict]:
	"""Pair each hand-posted slot with the account media that is its post: an image or carousel, posted from
	``before_h`` before the slot, with the same caption fingerprint, not already used. Returns
	``[{"post": row, "media": item, "time": local datetime}]``. Oldest media first, each used once."""
	used = set(taken or ())
	items = []
	for m in media or ():
		if m.get("media_type") in MEDIA_TYPES and m.get("timestamp"):
			items.append((media_time(m["timestamp"], convert), m))
	items.sort(key=lambda x: x[0])
	out = []
	for p in hand_slots(posts, now, before_h):
		key, slot = cap_key(p.get("caption")), _dt(p["slot_time"])
		if not key:
			continue
		for when, m in items:
			if m.get("id") in used or when < slot - timedelta(hours=before_h) or cap_key(m.get("caption")) != key:
				continue
			used.add(m.get("id"))
			out.append({"post": p, "media": m, "time": when})
			break
	return out


def reminders(posts, matched, now, late_h, until_h, outcomes=None, feed_rules=True) -> list[dict]:
	"""Who to tell about ready hand-posted slots that have no post yet: ``post_rules.hand_post_ready``, the definition
	the lists and the Today line use. ``outcomes`` is ``{version name: review_outcome}``. ``READY`` from the slot,
	``LATE`` from ``late_h`` after it, nothing after ``until_h``. A matched slot is skipped.

	A By hand feed post (a static, a carousel or a trial-share Feed reel; ``feed_rules``) is told sooner: ``READY`` from
	``HAND_FEED_LEAD_MIN`` before its slot, ``LATE`` from ``HAND_FEED_LATE_MIN`` after it."""
	done = {m["post"]["name"] for m in matched or ()}
	out = []
	for p in posts or ():
		ready = post_rules.hand_post_ready(
			status=p.get("status"), posting_mode=p.get("posting_mode"), studio_channel=p.get("studio_channel"),
			review_outcome=(outcomes or {}).get(p.get("studio_version")), post_how=p.get("post_how"), note=p.get("studio_note"),
		)  # fmt: skip
		if not ready or p["name"] in done:
			continue
		slot = _dt(p["slot_time"])
		feed = feed_rules and post_rules.hand_feed_kind(p.get("studio_channel"), p.get("post_how"), p.get("studio_note"))
		lead_min = post_rules.HAND_FEED_LEAD_MIN if feed else 0
		late_after = timedelta(minutes=post_rules.HAND_FEED_LATE_MIN) if feed else timedelta(hours=late_h)
		if not post_rules.hand_post_due(studio_channel=p.get("studio_channel"), slot_time=slot, now=now, lead_min=lead_min) or now > slot + timedelta(hours=until_h):
			continue
		kind = LATE if now >= slot + late_after else READY
		out.append({"post": p, "kind": kind})
	return out


def tiktok_photo_reminders(posts, now, late_h, until_h) -> list[dict]:
	"""TikTok photo posts (a TikTok-channel post whose first file is a photo): the system cannot send them (no photo
	drafts yet), so the poster is told at the slot (``READY``) and again ``late_h`` after it (``LATE``), nothing after
	``until_h``. ``posts``: Scheduled TikTok rows already known to be photo posts."""
	out = []
	for p in posts or ():
		if p.get("status") != "Scheduled" or p.get("posted_how") in ("hand", "matched"):
			continue
		slot = _dt(p["slot_time"])
		if now < slot or now > slot + timedelta(hours=until_h):
			continue
		out.append({"post": p, "kind": LATE if now >= slot + timedelta(hours=late_h) else READY})
	return out


# ------------------------------------------------------------------ glue


def fetch_account_media(limit: int = 50) -> list[dict]:
	"""The newest media of the Instagram account (the only network read of this module)."""
	from jarz_social.services import meta_client

	ig = frappe.db.get_single_value("Social Account Settings", "ig_user_id")
	if not ig:
		return []
	res = meta_client.graph_get(
		f"{ig}/media", {"fields": "id,caption,permalink,timestamp,media_type", "limit": limit}, step="hand_match"
	)
	return list((res or {}).get("data") or [])


ACTUALS_FRESH_S = 30 * 60  # the actuals job runs every 15 minutes; older than two runs and the tick fetches itself
KIND_MEDIA_TYPE = {"feed": "IMAGE", "carousel": "CAROUSEL_ALBUM", "reel": "VIDEO", "story": "VIDEO"}


def media_from_actuals(now=None, days: int = 3) -> list[dict] | None:
	"""The account media in the shape ``match_hand_posts`` takes, from the Studio Actual rows the actuals job wrote,
	when its last good Instagram fetch is fresh. ``None`` means "not fresh": the caller fetches itself."""
	import time

	stamp = frappe.cache().get_value("studio_actuals_ok_at")
	try:
		fresh = stamp is not None and 0 <= time.time() - float(stamp) <= ACTUALS_FRESH_S
	except (TypeError, ValueError):
		fresh = False
	if not fresh:
		return None
	now = now or frappe.utils.now_datetime()
	rows = frappe.get_all(
		"Studio Actual",
		filters={"platform": "instagram", "kind": ["in", ["feed", "carousel"]], "posted_at": [">=", (now - timedelta(days=days)).isoformat(sep=" ")]},
		fields=["ext_id", "caption", "permalink", "posted_at", "kind"],
		limit_page_length=0,
	)
	return [
		{"id": r["ext_id"], "caption": r.get("caption"), "permalink": r.get("permalink"), "timestamp": r["posted_at"], "media_type": KIND_MEDIA_TYPE[r["kind"]]}
		for r in rows or ()
		if r.get("posted_at")
	]


def apply_match(match: dict) -> None:
	"""Mark the slot Published from the account: ``posted_by`` instagram, ``posted_how`` matched. Never un-posts."""
	post, media = match["post"], match["media"]
	name = post["name"]
	if frappe.db.get_value("Social Post", name, "status") == "Published":
		return
	frappe.db.set_value(
		"Social Post",
		name,
		{
			"status": "Published",
			"workflow_state": "Published",
			"published_at": match["time"],
			"posted_by": "instagram",
			"posted_how": "matched",
			"ig_media_id": media.get("id"),
			"ig_permalink": media.get("permalink"),
		},
	)
	frappe.db.commit()
	resume.write_log(name, "Instagram", "matched", True, ext_id=media.get("id"), permalink=media.get("permalink"))
	tell.posted(name)


def _tiktok_photo_asks(now, until_h) -> list[dict]:
	"""The by-hand TikTok photo posts that are due a ready card or a reminder now."""
	rows = frappe.get_all(
		"Social Post",
		filters={
			"studio_channel": "TikTok",
			"status": "Scheduled",
			"slot_time": ["between", [now - timedelta(hours=until_h), now]],
		},
		fields=HAND_FIELDS + ["posted_how"],
		limit_page_length=100,
	)
	rows = [dict(r) for r in rows or ()]
	from jarz_social.services.studio.publish import schedule

	types = schedule.first_asset_types([r["name"] for r in rows])
	photos = [r for r in rows if types.get(r["name"]) and str(types[r["name"]]).upper() != "VIDEO"]
	return tiktok_photo_reminders(photos, now, config.rule_number("hand_late_remind_h"), until_h)


HAND_FIELDS = ["name", "status", "studio_channel", "slot_time", "caption", "assignee", "posting_mode", "posted_by", "studio_version", "post_how", "studio_note"]
HAND_CHANNELS = list(post_rules.HAND_CHANNELS)


def hand_check(now=None, account_media=None) -> dict:
	"""Match and remind. ``account_media`` is fetched only when None and there is a slot to match."""
	now = now or frappe.utils.now_datetime()
	until_h = config.rule_number("hand_remind_until_h")
	before_h = config.rule_number("hand_match_before_h")
	rows = frappe.get_all(
		"Social Post",
		filters={
			"studio_channel": ["in", HAND_CHANNELS],
			"status": ["in", list(post_rules.PLANNED_STATES)],
			# the slot window: from where the reminders end to where the match window opens. Selecting on ``modified``
			# lost every imported post (the importer restores the old modified times).
			"slot_time": ["between", [now - timedelta(hours=until_h), now + timedelta(hours=before_h)]],
		},
		fields=HAND_FIELDS,
		limit_page_length=100,
	)
	rows = [dict(r) for r in rows or ()]
	rows += [dict(r) for r in frappe.get_all(  # a Feed reel that shares a trial reel to followers is posted by hand
		"Social Post",
		filters={
			"studio_channel": "Feed reel", "posting_mode": "By hand", "status": ["in", list(post_rules.PLANNED_STATES)],
			"slot_time": ["between", [now - timedelta(hours=until_h), now + timedelta(hours=before_h)]],
		},
		fields=HAND_FIELDS, limit_page_length=100,
	) or ()]  # fmt: skip
	rows = list({r["name"]: r for r in rows}.values())
	from jarz_social.services.studio.publish import schedule

	types = schedule.first_asset_types([r["name"] for r in rows if r.get("studio_channel") == "Story"])
	rows = [r for r in rows if not schedule.posted_by_system(r, types.get(r["name"]))]  # a story video goes by the system
	matched = []
	if hand_slots(rows, now, before_h):
		media = account_media
		if media is None:
			media = media_from_actuals(now)  # already pulled by the actuals job: no second Graph read
		if media is None:
			try:
				media = fetch_account_media()
			except Exception:  # Instagram unreachable: still remind, never mark
				media = []
		taken = {m.get("id") for m in media if m.get("id") and frappe.db.exists("Social Post", {"ig_media_id": m["id"]})}
		matched = match_hand_posts(rows, media, now, taken, before_h=before_h)
		for m in matched:
			apply_match(m)
	outcomes = {}
	versions = sorted({r["studio_version"] for r in rows if r.get("studio_version") and r.get("status") == "Checked"})
	if versions:  # only a Checked post needs its version's review outcome to be ready
		got = frappe.get_all("Studio Version", filters={"name": ["in", versions]}, fields=["name", "review_outcome"], limit_page_length=0)
		outcomes = {v["name"]: v.get("review_outcome") for v in got or ()}
	asks = reminders(rows, matched, now, config.rule_number("hand_late_remind_h"), until_h, outcomes)
	asks += _tiktok_photo_asks(now, until_h)
	for a in asks:
		p = a["post"]
		feed = post_rules.hand_feed_kind(p.get("studio_channel"), p.get("post_how"), p.get("studio_note"))
		if feed and a["kind"] == READY:
			tell.hand_post_soon(p["name"], p.get("assignee"), p.get("slot_time"))
		elif feed:
			tell.hand_didnt_go(p["name"], p.get("assignee"))
		elif a["kind"] == READY:
			tell.ready_to_post(p["name"], p.get("studio_channel"), p.get("assignee"))
		else:
			tell.hand_late(p["name"])
	return {"matched": [m["post"]["name"] for m in matched], "reminded": [a["post"]["name"] for a in asks]}
