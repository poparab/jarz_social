"""Comment inbox for Instagram and Facebook (v2). Polled every 15 minutes, no webhooks.

Facts checked 2026-10-21 (see report):
- Instagram comments: GET /{ig-media-id}/comments, GET /{ig-comment-id}/replies,
  POST /{ig-comment-id}/replies (message), POST /{ig-comment-id} (hide=true|false).
  Permission with Facebook Login: instagram_manage_comments (+ instagram_basic,
  pages_read_engagement). Standard Access covers Instagram professional accounts you own or
  manage and have added to the app, so no App Review for our own account.
  https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/comment-moderation
- Facebook Page comments: GET /{post-id}/comments (needs MODERATE task on the Page to get ids),
  reply with POST /{comment-id}/comments (pages_manage_engagement or a Page token of a
  moderator), hide with POST /{comment-id} is_hidden=true (Page comments only).
  https://developers.facebook.com/docs/graph-api/reference/v23.0/object/comments
  https://developers.facebook.com/docs/graph-api/reference/comment/

All HTTP goes through ``meta_client`` (W2) so tests mock one place.
"""

from __future__ import annotations

import frappe
from frappe.utils import add_days, cint, cstr, get_datetime, now_datetime

from jarz_social.services import meta_client
from jarz_social.services.meta_client import should_defer

LOOKBACK_DAYS = 30
MAX_PAGES = 10
MAX_REPLY_CHARS = 2200  # Instagram comment limit
IG_FIELDS = "id,text,username,timestamp,like_count,hidden"
FB_FIELDS = "id,message,from{name},created_time,like_count,is_hidden,parent{id}"


def _settings():
	return frappe.get_single("Social Account Settings")


# --------------------------------------------------------------------------- fetching


def _paged(path: str, params: dict, token: str | None = None) -> list[dict]:
	"""Follow Graph cursor paging (``paging.cursors.after``) up to MAX_PAGES."""
	out: list[dict] = []
	params = dict(params)
	for _ in range(MAX_PAGES):
		resp = meta_client.graph_get(path, params, token=token) or {}
		out.extend(resp.get("data") or [])
		paging = resp.get("paging") or {}
		after = (paging.get("cursors") or {}).get("after")
		if not (paging.get("next") and after):
			break
		params["after"] = after
	return out


def normalize_ig(item: dict, parent_id: str | None = None) -> dict:
	return {
		"comment_id": cstr(item.get("id")),
		"parent_comment_id": parent_id or "",
		"username": cstr(item.get("username")),
		"text": cstr(item.get("text")),
		"commented_at": item.get("timestamp"),
		"like_count": cint(item.get("like_count")),
		"hidden": 1 if item.get("hidden") else 0,
	}


def normalize_fb(item: dict) -> dict:
	return {
		"comment_id": cstr(item.get("id")),
		"parent_comment_id": cstr((item.get("parent") or {}).get("id")),
		"username": cstr((item.get("from") or {}).get("name")),
		"text": cstr(item.get("message")),
		"commented_at": item.get("created_time"),
		"like_count": cint(item.get("like_count")),
		"hidden": 1 if item.get("is_hidden") else 0,
	}


def fetch_ig_comments(media_id: str) -> list[dict]:
	"""Top-level comments plus their replies, normalised."""
	fields = IG_FIELDS + ",replies{" + IG_FIELDS + "}"
	out: list[dict] = []
	for item in _paged(f"/{media_id}/comments", {"fields": fields, "limit": 50}):
		out.append(normalize_ig(item))
		for reply in ((item.get("replies") or {}).get("data")) or []:
			out.append(normalize_ig(reply, parent_id=cstr(item.get("id"))))
	return out


def page_token(page_id: str) -> str:
	return meta_client.graph_get(f"/{page_id}", {"fields": "access_token"})["access_token"]


def fetch_fb_comments(post_id: str, token: str) -> list[dict]:
	# filter=stream returns replies too, as flat items with a ``parent``.
	params = {"fields": FB_FIELDS, "filter": "stream", "order": "chronological", "limit": 50}
	return [normalize_fb(i) for i in _paged(f"/{post_id}/comments", params, token=token)]


# --------------------------------------------------------------------------- storing


def upsert_comment(item: dict, social_post: str, channel: str, media_id: str) -> bool:
	"""Insert or refresh one comment. Returns True when it is new.

	An existing row only gets its volatile fields refreshed (likes, text, hidden flag);
	status, assignee and reply data are never touched, so a handled comment is never
	re-marked as New.
	"""
	cid = item["comment_id"]
	if not cid:
		return False
	if frappe.db.exists("Social Comment", cid):
		frappe.db.set_value(
			"Social Comment",
			cid,
			{"like_count": item["like_count"], "text": item["text"], "hidden": item["hidden"]},
			update_modified=False,
		)
		return False
	# Our own reply comes back from the API as a comment: do not show it as New.
	if frappe.db.exists("Social Comment", {"reply_comment_id": cid}):
		return False
	doc = frappe.get_doc(
		{
			"doctype": "Social Comment",
			"comment_id": cid,
			"social_post": social_post,
			"channel": channel,
			"media_id": media_id,
			"parent_comment_id": item["parent_comment_id"],
			"username": item["username"],
			"text": item["text"],
			"commented_at": _to_site_time(item.get("commented_at")),
			"like_count": item["like_count"],
			"hidden": item["hidden"],
			"status": "New",
		}
	)
	doc.insert(ignore_permissions=True)
	return True


def _to_site_time(value):
	"""Graph timestamps are UTC with an offset; the site stores naive Africa/Cairo time."""
	if not value:
		return None
	dt = get_datetime(value)
	if dt.tzinfo is None:
		return dt
	try:
		from frappe.utils import convert_utc_to_system_timezone

		return convert_utc_to_system_timezone(dt).replace(tzinfo=None)
	except Exception:
		return dt.replace(tzinfo=None)


def notify_moderators(new_count: int, first_comment: str | None) -> None:
	"""One Notification Log per moderator per run, however many comments arrived."""
	if not new_count:
		return
	users = frappe.get_all(
		"Has Role", filters={"role": "Social Moderator", "parenttype": "User"}, pluck="parent"
	)
	users = [u for u in set(users) if u not in ("Administrator", "Guest")]
	if not users:
		return
	enabled = set(frappe.get_all("User", filters={"name": ["in", users], "enabled": 1}, pluck="name"))
	subject = f"{new_count} new social comment{'s' if new_count != 1 else ''}"
	for user in sorted(enabled):
		try:
			frappe.get_doc(
				{
					"doctype": "Notification Log",
					"subject": subject,
					"for_user": user,
					"type": "Alert",
					"document_type": "Social Comment",
					"document_name": first_comment,
				}
			).insert(ignore_permissions=True)
		except Exception:
			frappe.log_error(title="jarz_social: comment notification failed")


# --------------------------------------------------------------------------- poll


def poll() -> dict:
	"""Scheduler entry (every 15 min). Skips unless comments_sync_enabled."""
	if should_defer("comments"):
		try:
			frappe.logger("jarz_social").info("comments poll deferred: Meta rate limit pause")
		except Exception:
			pass
		return {"skipped": True, "deferred": True}
	settings = _settings()
	if not cint(settings.get("comments_sync_enabled")):
		return {"skipped": True}

	since = add_days(now_datetime(), -LOOKBACK_DAYS)
	posts = frappe.get_all(
		"Social Post",
		filters={"status": "Published", "published_at": [">=", since]},
		fields=["name", "ig_media_id", "fb_post_id"],
	)
	new_count = 0
	first_new = None
	errors = 0
	token = None
	for post in posts:
		batches = []
		try:
			if post.get("ig_media_id"):
				batches.append(("Instagram", post["ig_media_id"], fetch_ig_comments(post["ig_media_id"])))
		except Exception:
			errors += 1
			frappe.log_error(title=f"jarz_social: IG comment poll failed for {post['name']}")
		try:
			if post.get("fb_post_id") and settings.get("fb_page_id"):
				if token is None:
					token = page_token(settings.fb_page_id)
				batches.append(
					("Facebook", post["fb_post_id"], fetch_fb_comments(post["fb_post_id"], token))
				)
		except Exception:
			errors += 1
			frappe.log_error(title=f"jarz_social: FB comment poll failed for {post['name']}")
		for channel, media_id, items in batches:
			for item in items:
				try:
					if upsert_comment(item, post["name"], channel, media_id):
						new_count += 1
						first_new = first_new or item["comment_id"]
				except Exception:
					errors += 1
					frappe.log_error(title="jarz_social: comment upsert failed")
	notify_moderators(new_count, first_new)
	frappe.db.set_single_value("Social Account Settings", "comments_last_synced_at", now_datetime())
	frappe.db.commit()
	return {"posts": len(posts), "new": new_count, "errors": errors}


# --------------------------------------------------------------------------- actions


def _write(doc, action: str, path: str, data: dict) -> dict:
	"""The one place a comment action reaches Meta. The kill switch, host guard and Shadow mode are checked first
	(``publish.checks.guard_comment_action``), before the page token is fetched, so a refusal makes no network call."""
	from jarz_social.services.studio.publish import checks

	checks.guard_comment_action(action, doc.name, doc.get("social_post"))
	if doc.channel == "Facebook":
		return meta_client.graph_post(path, data, token=page_token(_settings().fb_page_id))
	return meta_client.graph_post(path, data)


def reply(name: str, text: str) -> dict:
	text = cstr(text).strip()
	if not text:
		frappe.throw("Write a reply first.")
	if len(text) > MAX_REPLY_CHARS:
		frappe.throw(f"A reply can be at most {MAX_REPLY_CHARS} characters.")
	doc = frappe.get_doc("Social Comment", name)
	edge = "comments" if doc.channel == "Facebook" else "replies"
	resp = _write(doc, "reply", f"/{doc.comment_id}/{edge}", {"message": text})
	doc.db_set(
		{
			"status": "Replied",
			"reply_text": text,
			"replied_at": now_datetime(),
			"replied_by": frappe.session.user,
			"reply_comment_id": cstr((resp or {}).get("id")),
		}
	)
	return {"ok": True, "reply_comment_id": cstr((resp or {}).get("id"))}


def hide(name: str, hide: bool = True) -> dict:
	hide = bool(cint(hide)) if not isinstance(hide, bool) else hide
	doc = frappe.get_doc("Social Comment", name)
	flag = "true" if hide else "false"
	key = "is_hidden" if doc.channel == "Facebook" else "hide"
	_write(doc, "hide" if hide else "unhide", f"/{doc.comment_id}", {key: flag})
	values = {"hidden": 1 if hide else 0}
	if hide:
		values["status"] = "Hidden"
	elif doc.status == "Hidden":
		values["status"] = "New"
	doc.db_set(values)
	return {"ok": True, "hidden": values["hidden"]}


def assign(name: str, user: str) -> dict:
	if user and not frappe.db.exists("User", user):
		frappe.throw(f"User {user} does not exist.")
	frappe.db.set_value("Social Comment", name, "assigned_to", user or None)
	return {"ok": True, "assigned_to": user or None}
