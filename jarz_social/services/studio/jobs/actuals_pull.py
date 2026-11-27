"""What really went out on the accounts: the one writer of Studio Actual (DATA_MODEL 5.7 ``drift.sync_actuals``).

The old system pulled the Instagram, Facebook and Meta ads accounts in ``scripts/today/reconcile.py`` and posted the
rows to ``/api/st/admin/actuals``. Nothing in the new app did that: the drift list, "unplanned posts", the Today
lines and hand-post matching all read Studio Actual rows that no scheduled code wrote. This job is that writer.

Every 15 minutes (never faster):

1. **Fetch** the recent posts of the accounts, read-only (Graph GET and the TikTok video list; it never posts):
   Instagram media and stories, Facebook page posts, and TikTok videos. A fetcher is injectable; tests use a fake.
   Reading is allowed on any site, but only when a token is configured (Social Account Settings); TikTok is read on
   the posting host only, because refreshing its token rotates it. A Meta rate-limit pause skips the run.
2. **Upsert** ``Studio Actual`` by ``{platform}:{ext_id}``, idempotently: a new post is created, a changed caption,
   link, thumbnail or time is updated, an unchanged one is not touched. ``match``, ``post`` and ``score`` are never
   changed here once a person or an earlier run set them.
3. **Link** unmatched actuals to the post the system already knows went out: the Social Post that holds the
   platform id (``ig_media_id``, ``fb_post_id``) is linked at score 1.0, else a published post with the same caption
   fingerprint (``publish.hand.cap_key``) posted within ``CAPTION_WINDOW_H`` hours, at 0.8. Only posts that are
   already ``Published`` (or ``Publishing``) are linked, so nothing here changes a post, notifies anyone or marks a
   slot posted. A hand-posted static or carousel is matched to its slot by ``publish.hand`` (it reads these rows when
   they are fresh), which sets the post's ``ig_media_id``; the next run links the actual to it. What stays unmatched is
   what the drift list calls unplanned: a person matches or ignores it.
4. **History**: when ``Studio Settings.history_cutoff`` is set (``mark_history``), an actual still open and posted
   before it gets ``match = "history"``: old, not "ignored by a person", and out of every "posted without a plan"
   list. History is **not matchable** (``match_actuals`` skips it): the cut-off is a decision to stop caring about
   what went out before the switch, and an old row silently linking to a new post (or flipping its slot to Published)
   would be a surprise. A person can still match or ignore a history row by hand.

It writes records but notifies nobody, so it runs in Shadow too (the actuals are what the drift read needs to be
checked against the old system). The old picture hashing is not ported: matching is by id and caption.
Failures: one platform failing is logged and the others still land; every platform failing fails the run.
"""

from __future__ import annotations

import re
import time
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Mapping

import frappe

from jarz_social.services.studio import actual_rules
from jarz_social.services.studio.jobs import base
from jarz_social.services.studio.publish import checks, config, hand

NAME = "actuals_pull"
CAPTION_WINDOW_H = 6
MAX_PAGES = 6
PAGE_LIMIT = 50
CAPTION_CHARS = 1000
OK_STAMP_KEY = "studio_actuals_ok_at"  # epoch seconds of the last good Instagram fetch (publish.hand reads it)
THROTTLE_KEY = "studio_actuals_last_run"
THROTTLE_S = 14 * 60
LINKABLE = ("Published", "Publishing")
IG_FIELDS = "id,caption,media_type,media_product_type,permalink,timestamp,thumbnail_url,media_url"
FB_FIELDS = "id,created_time,message,permalink_url,full_picture,attachments{media_type}"
TT_FIELDS = ["item_id", "create_time", "share_url", "caption", "thumbnail_url"]  # Accounts API business/video/list
COMPARE = ("kind", "permalink", "caption", "thumb_url", "posted_at")

Fetcher = Callable[[datetime], Mapping[str, Any]]


# ------------------------------------------------------------------ pure: normalising what the platforms return


def parse_ts(value) -> datetime | None:
	"""An ISO stamp from Meta (``2026-11-25T12:00:00+0000``, ``...Z``, ``...+00:00``) as an aware or naive datetime."""
	if isinstance(value, datetime):
		return value
	text = str(value or "").strip().replace("Z", "+00:00")
	text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text)
	try:
		return datetime.fromisoformat(text)
	except ValueError:
		return None


def media_kind(m: Mapping[str, Any], story: bool = False) -> str:
	"""``story``, ``reel``, ``carousel`` or ``feed`` (the old ``media_kind``)."""
	product = str(m.get("media_product_type") or "").upper()
	if story or product == "STORY":
		return "story"
	if product in ("REELS", "REEL"):
		return "reel"
	if str(m.get("media_type") or "").upper() == "CAROUSEL_ALBUM":
		return "carousel"
	return "feed"


def _clip(value, n) -> str:
	return str(value or "")[:n]


def normalize_ig(m: Mapping[str, Any], story: bool = False, convert=None) -> dict | None:
	when = parse_ts(m.get("timestamp"))
	if not m.get("id") or when is None:
		return None
	thumb = m.get("thumbnail_url") if str(m.get("media_type") or "").upper() == "VIDEO" else (m.get("media_url") or m.get("thumbnail_url"))
	return {
		"platform": "instagram",
		"kind": media_kind(m, story),
		"ext_id": str(m["id"]),
		"permalink": _clip(m.get("permalink"), 500),
		"posted_at": hand.media_time(when, convert),
		"caption": _clip(m.get("caption"), CAPTION_CHARS),
		"thumb_url": _clip(thumb, 1000),
	}


def normalize_fb(p: Mapping[str, Any], convert=None) -> dict | None:
	when = parse_ts(p.get("created_time"))
	if not p.get("id") or when is None:
		return None
	first = ((p.get("attachments") or {}).get("data") or [{}])[0]
	video = str(first.get("media_type") or "").lower() == "video"
	return {
		"platform": "facebook",
		"kind": "reel" if video else "feed",
		"ext_id": str(p["id"]),
		"permalink": _clip(p.get("permalink_url"), 500),
		"posted_at": hand.media_time(when, convert),
		"caption": _clip(p.get("message"), CAPTION_CHARS),
		"thumb_url": _clip(p.get("full_picture"), 1000),
	}


def normalize_tiktok(v: Mapping[str, Any], convert=None) -> dict | None:
	stamp = v.get("create_time")
	ext_id = v.get("item_id") or v.get("id")
	if not ext_id or not stamp:
		return None
	from datetime import timezone

	when = datetime.fromtimestamp(int(stamp), tz=timezone.utc)
	return {
		"platform": "tiktok",
		"kind": "reel",
		"ext_id": str(ext_id),
		"permalink": _clip(v.get("share_url"), 500),
		"posted_at": hand.media_time(when, convert),
		"caption": _clip(v.get("caption") or v.get("video_description"), CAPTION_CHARS),
		"thumb_url": _clip(v.get("thumbnail_url") or v.get("cover_image_url"), 1000),
	}


# ------------------------------------------------------------------ pure: what to write


def _key(value) -> str:
	if isinstance(value, datetime):
		return value.replace(second=0, microsecond=0, tzinfo=None).isoformat(sep=" ")
	return str(value or "")[:16]


def plan_upserts(fetched: Iterable[Mapping[str, Any]], existing: Mapping[str, Mapping[str, Any]]) -> list[dict]:
	"""``[{action: create|update, name, values}]``. ``existing``: ``{name: row}`` of the Studio Actual rows already
	stored. An unchanged row is skipped; an update carries only the fields that changed (never ``post``, ``match``,
	``score``). A repeat of the same id inside one fetch is written once."""
	out, seen = [], set()
	for item in fetched:
		name = actual_rules.actual_name(item["platform"], item["ext_id"])
		if name in seen:
			continue
		seen.add(name)
		old = existing.get(name)
		if old is None:
			out.append({"action": "create", "name": name, "values": dict(item)})
			continue
		changed = {}
		for field in COMPARE:
			new = item.get(field)
			if field == "posted_at":
				if _key(new) != _key(old.get(field)):
					changed[field] = new
			elif (new or "") != (old.get(field) or "") and not (field in ("permalink", "thumb_url", "caption") and not new):
				changed[field] = new
		if changed:
			out.append({"action": "update", "name": name, "values": changed})
	return out


def _tail(value) -> str:
	return str(value or "").split("_")[-1]


def _channel(post: Mapping[str, Any]) -> str | None:
	return post.get("studio_channel") or ("TikTok" if post.get("post_to_tiktok") else None)


def match_actuals(actuals: Iterable[Mapping[str, Any]], posts: Iterable[Mapping[str, Any]], taken: Iterable[tuple[str, str]] = (), window_h: float = CAPTION_WINDOW_H) -> list[dict]:
	"""Link unmatched actuals to posts that are already out. ``actuals``: ``name, platform, kind, ext_id, posted_at,
	caption, post, match``. ``posts``: ``name, status, ig_media_id, fb_post_id, studio_channel, post_to_tiktok,
	published_at, caption``. ``taken``: ``(platform, post)`` pairs already linked (a post owns one actual per platform).
	Returns ``[{actual, post, score, how}]``: by id at 1.0, then by caption inside the window at 0.8."""
	used = set(taken)
	posts = [p for p in posts if p.get("status") in LINKABLE]
	open_actuals = [a for a in actuals if not a.get("post") and a.get("match") not in ("hand", "ignored", actual_rules.HISTORY)]
	open_actuals.sort(key=lambda a: (str(a.get("posted_at") or ""), a["name"]))
	out, linked = [], set()
	for a in open_actuals:
		for p in posts:
			if (a["platform"], p["name"]) in used:
				continue
			if a["platform"] == "instagram" and a["ext_id"] and a["ext_id"] == str(p.get("ig_media_id") or ""):
				hit = True
			elif a["platform"] == "facebook" and p.get("fb_post_id") and _tail(a["ext_id"]) == _tail(p["fb_post_id"]):
				hit = True
			else:
				hit = False
			if hit:
				used.add((a["platform"], p["name"]))
				linked.add(a["name"])
				out.append({"actual": a["name"], "post": p["name"], "score": 1.0, "how": "id"})
				break
	for a in open_actuals:
		key = hand.cap_key(a.get("caption"))
		when = hand.media_time(a["posted_at"]) if a.get("posted_at") else None
		if a["name"] in linked or not key or when is None or a.get("kind") == "story":
			continue
		best = None
		for p in posts:
			if (a["platform"], p["name"]) in used or not p.get("published_at"):
				continue
			if not actual_rules.platform_fits_channel(a["platform"], _channel(p)) or hand.cap_key(p.get("caption")) != key:
				continue
			gap = abs((hand.media_time(p["published_at"]) - when).total_seconds())
			if gap <= window_h * 3600 and (best is None or gap < best[0]):
				best = (gap, p)
		if best:
			used.add((a["platform"], best[1]["name"]))
			out.append({"actual": a["name"], "post": best[1]["name"], "score": 0.8, "how": "caption"})
	return out


# ------------------------------------------------------------------ pure: history (what went out before the switch)


def _naive(value) -> datetime | None:
	"""A stored or given time as naive Cairo wall time (an aware value is converted, a string parsed)."""
	when = parse_ts(value) if not isinstance(value, datetime) else value
	if when is None:
		return None
	return hand.media_time(when) if when.tzinfo else when


def plan_history(actuals: Iterable[Mapping[str, Any]], cutoff) -> list[str]:
	"""Names of the actuals to mark history: open (no post, no match yet) and posted before ``cutoff``. A row a person
	decided (hand, ignored), one the matcher linked (auto, or any post) and one already history are never touched, so a
	second run plans nothing. An empty cutoff plans nothing."""
	limit = _naive(cutoff) if cutoff else None
	if limit is None:
		return []
	out = []
	for a in actuals:
		when = _naive(a.get("posted_at")) if a.get("posted_at") else None
		if a.get("post") or a.get("match") or when is None or when >= limit:
			continue
		out.append(a["name"])
	return sorted(out)


# ------------------------------------------------------------------ glue: the network (GET only)


def _settings():
	return frappe.get_single("Social Account Settings")


def configured() -> bool:
	"""A Meta token and at least one account to read. Reading needs no posting host; without a token nothing is read."""
	try:
		s = _settings()
		token = s.get_password("access_token", raise_exception=False)
		return bool(token and (s.get("ig_user_id") or s.get("fb_page_id")))
	except Exception:
		return False


def _graph_paged(path: str, params: dict, since: datetime | None, stamp_key: str, token: str | None = None) -> list[dict]:
	"""Follow Graph cursor paging until a page is older than ``since`` (newest first) or ``MAX_PAGES``."""
	from jarz_social.services import meta_client

	rows: list[dict] = []
	params = dict(params, limit=PAGE_LIMIT)
	for _ in range(MAX_PAGES):
		res = meta_client.graph_get(path, params, token=token, step="actuals", log=False) or {}
		page = list(res.get("data") or [])
		rows.extend(page)
		after = ((res.get("paging") or {}).get("cursors") or {}).get("after")
		if not (res.get("paging") or {}).get("next") or not after or not page:
			break
		last = parse_ts(page[-1].get(stamp_key))
		if since is not None and last is not None and hand.media_time(last) < since:
			break
		params["after"] = after
	return rows


def fetch_instagram(since: datetime) -> list[dict]:
	ig = _settings().get("ig_user_id")
	if not ig:
		return []
	items = []
	for m in _graph_paged(f"/{ig}/media", {"fields": IG_FIELDS}, since, "timestamp"):
		items.append(normalize_ig(m))
	try:  # stories live 24 hours; losing them is not a failure of the pull
		for m in _graph_paged(f"/{ig}/stories", {"fields": IG_FIELDS}, None, "timestamp"):
			items.append(normalize_ig(m, story=True))
	except Exception:
		pass
	return [i for i in items if i]


def fetch_facebook(since: datetime) -> list[dict]:
	from jarz_social.services import meta_client

	page = _settings().get("fb_page_id")
	if not page:
		return []
	token = (meta_client.graph_get(f"/{page}", {"fields": "access_token"}, step="actuals", log=False) or {}).get("access_token")
	if not token:
		raise RuntimeError("no Facebook page token")
	rows = _graph_paged(f"/{page}/posts", {"fields": FB_FIELDS}, since, "created_time", token=token)
	return [i for i in (normalize_fb(p) for p in rows) if i]


def fetch_tiktok(since: datetime) -> list[dict]:
	"""The newest TikTok videos of the account. Only on the posting host: refreshing the token rotates it."""
	if checks.environment_problems(True, config.conf_value(config.HOST_KEY), config.site_name()):
		return []
	from jarz_social.services import tiktok

	if not frappe.utils.cint(_settings().get("tiktok_enabled")):
		return []
	business_id = (_settings().get("tiktok_business_id") or "").strip()
	if not business_id:
		return []
	token = tiktok.refresh_token_if_needed()
	videos = tiktok.list_videos(token, business_id, TT_FIELDS, max_count=20)
	return [i for i in (normalize_tiktok(v) for v in videos) if i]


def fetch_all(since: datetime) -> dict:
	"""``{items, errors, ok}``: ``ok`` lists the platforms that answered. Each platform on its own, so one failure does not hide the others."""
	items: list[dict] = []
	errors: list[str] = []
	ok: list[str] = []
	for platform, fn in (("instagram", fetch_instagram), ("facebook", fetch_facebook), ("tiktok", fetch_tiktok)):
		try:
			items.extend(fn(since))
			ok.append(platform)
		except Exception as exc:
			errors.append(f"{platform}: {str(exc)[:140]}")
	return {"items": items, "errors": errors, "ok": ok}


# ------------------------------------------------------------------ glue: the site


def load_existing(names: Iterable[str]) -> dict:
	names = list(names)
	if not names:
		return {}
	rows = frappe.get_all(
		"Studio Actual",
		filters={"name": ["in", names]},
		fields=["name", "platform", "kind", "ext_id", "permalink", "posted_at", "caption", "thumb_url", "post", "match"],
		limit_page_length=0,
	)
	return {r["name"]: dict(r) for r in rows}


def _write(row: Mapping[str, Any], now: datetime) -> None:
	if row["action"] == "create":
		doc = frappe.get_doc({"doctype": "Studio Actual", **row["values"], "synced_at": now})
		doc.insert(ignore_permissions=True)
	else:
		frappe.db.set_value("Studio Actual", row["name"], {**row["values"], "synced_at": now})


def _link(m: Mapping[str, Any], now: datetime) -> None:
	frappe.db.set_value("Studio Actual", m["actual"], {"post": m["post"], "match": "auto", "score": m["score"], "synced_at": now})


def load_link_facts(since: datetime) -> tuple[list[dict], list[dict], set]:
	"""Unmatched actuals (the window and any older still open), the posts that could own them, and the (platform, post) pairs already taken."""
	cols = ["name", "platform", "kind", "ext_id", "posted_at", "caption", "post", "match"]
	rows = [dict(r) for r in frappe.get_all("Studio Actual", filters={"posted_at": [">=", since.isoformat(sep=" ")]}, fields=cols, limit_page_length=0)]
	# An open actual older than the window is still looked at (by id): the old Studio's posts came in with their ids
	# long after they went out, and "linked by id" must not depend on how recent the post is.
	rows += [dict(r) for r in frappe.get_all("Studio Actual", filters={"post": ["is", "not set"], "posted_at": ["<", since.isoformat(sep=" ")]}, fields=cols, limit_page_length=0)]
	linked = frappe.get_all("Studio Actual", filters={"post": ["is", "set"]}, fields=["platform", "post"], limit_page_length=0)
	taken = {(r["platform"], r["post"]) for r in rows if r.get("post")} | {(r["platform"], r["post"]) for r in linked}
	actuals = [r for r in rows if not r.get("post") and r.get("match") not in ("hand", "ignored", actual_rules.HISTORY)]
	fields = ["name", "status", "ig_media_id", "fb_post_id", "studio_channel", "post_to_tiktok", "published_at", "caption"]
	posts: dict[str, dict] = {}
	ig_ids = [a["ext_id"] for a in actuals if a["platform"] == "instagram"]
	fb_ids = [a["ext_id"] for a in actuals if a["platform"] == "facebook"]
	for filters in (
		{"ig_media_id": ["in", ig_ids]} if ig_ids else None,
		{"fb_post_id": ["in", fb_ids + [_tail(i) for i in fb_ids]]} if fb_ids else None,
		{"status": ["in", list(LINKABLE)], "published_at": [">=", (since - timedelta(days=1)).isoformat(sep=" ")]},
	):
		if filters:
			for p in frappe.get_all("Social Post", filters=filters, fields=fields, limit_page_length=0):
				posts[p["name"]] = dict(p)
	return actuals, list(posts.values()), taken


def history_cutoff():
	"""``Studio Settings.history_cutoff`` as a naive datetime, or None (no cut-off)."""
	try:
		return _naive(frappe.db.get_single_value("Studio Settings", "history_cutoff") or None)
	except Exception:
		return None


def _apply_history(cutoff, now: datetime) -> list[str]:
	rows = frappe.get_all(
		"Studio Actual",
		filters={"post": ["is", "not set"], "posted_at": ["<", _naive(cutoff).isoformat(sep=" ")]},
		fields=["name", "post", "match", "posted_at"],
		limit_page_length=0,
	)
	names = plan_history([dict(r) for r in rows], cutoff)
	for name in names:
		frappe.db.set_value("Studio Actual", name, {"match": actual_rules.HISTORY, "synced_at": now})
	return names


def mark_history(cutoff, now: datetime | None = None) -> dict:
	"""Bench console: ``mark_history("2026-11-28 02:00")``. Stores the cut-off in Studio Settings (once, where Today and
	the pull job read it) and marks every open actual posted before it as history, so the founder never has to match the
	old posts by hand. Idempotent. A row with a post or a match (auto, hand, ignored) is never touched. Run it after the
	importer so the id matches have already linked what they can; returns ``{cutoff, marked, names}``."""
	limit = _naive(cutoff)
	if limit is None:
		raise ValueError(f"mark_history: {cutoff!r} is not a time")
	now = now or limit
	frappe.db.set_single_value("Studio Settings", "history_cutoff", limit)
	names = _apply_history(limit, now)
	return {"cutoff": limit.isoformat(sep=" "), "marked": len(names), "names": names}


def _run(ctx: base.Ctx, fetcher: Fetcher | None = None) -> None:
	if fetcher is None:
		if not configured():
			ctx.count("no_token")
			return
		from jarz_social.services import meta_client

		if meta_client.should_defer("actuals"):
			ctx.count("deferred")
			return
	cache = frappe.cache()
	if cache.get_value(THROTTLE_KEY):
		ctx.count("throttled")
		return
	cache.set_value(THROTTLE_KEY, int(time.time()), expires_in_sec=THROTTLE_S)
	since = ctx.now - timedelta(days=int(base.rule("drift_days")))
	got = (fetcher or fetch_all)(since)
	items = list(got.get("items") or [])
	for err in got.get("errors") or ():
		ctx.fail("fetch", err)
	ctx.count("fetched", len(items))
	plan = plan_upserts(items, load_existing(actual_rules.actual_name(i["platform"], i["ext_id"]) for i in items))
	for row in plan:
		ctx.item(f"{row['action']} {row['name']}", _write, row, ctx.now)
	ctx.count("created", sum(1 for r in plan if r["action"] == "create"))
	ctx.count("updated", sum(1 for r in plan if r["action"] == "update"))
	actuals, posts, taken = load_link_facts(since)
	for m in match_actuals(actuals, posts, taken):
		ctx.item(f"link {m['actual']}", _link, m, ctx.now)
		ctx.count("linked")
	cutoff = history_cutoff()
	if cutoff is not None:  # an old post fetched after the switch is history too (after the id match above had its say)
		ctx.count("history", len(_apply_history(cutoff, ctx.now)))
	ok = got.get("ok")
	if ok is None:  # a fetcher that does not say: no errors means it worked
		ok = [] if got.get("errors") else ["fetcher"]
	if ok:
		ctx.items_ok += 1  # at least one platform answered: the run is good even if another failed
	if "instagram" in ok or (not got.get("errors") and got.get("ok") is None):
		cache.set_value(OK_STAMP_KEY, time.time(), expires_in_sec=3600)


SPEC = base.JobSpec(NAME, "Posts found on the accounts", 15, True, _run, "*/15 * * * *")


def run(now=None, fetcher: Fetcher | None = None) -> dict:
	spec = replace(SPEC, runner=lambda ctx: _run(ctx, fetcher)) if fetcher is not None else SPEC
	return base.run_job(spec, now)
