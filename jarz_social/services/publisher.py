"""Publishes approved Social Posts to Instagram and the Facebook Page.

Safety rules (do not weaken):

* ``publishing_enabled`` (kill switch) is checked in ``run_due`` and again right before every
  Meta write inside ``publish_post``.
* The post is set to Publishing and committed BEFORE the first Meta call.
* A post is never published twice: container id, media id and Facebook id are saved and committed
  the moment Meta returns them; a retry resumes from the saved step.
* Only a post whose content still matches the approved hash is published.
* Before any network call the checks of ``services/studio/publish`` run (kill switch, host guard, Studio
  mode, version, approval, gate); the order and every refusal code are in that folder's README.md.
* The scheduler tick enqueues one job per post and approval; the system never posts hand-posted kinds.
"""

from __future__ import annotations

import json
import re
import time
from datetime import timedelta

import frappe
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

from jarz_social.services import meta_client
from jarz_social.services.alerts import send_alert
from jarz_social.services.meta_client import MetaAPIError
from jarz_social.services.studio.publish import checks, config as publish_config, resume, schedule, story_bake, story_frames, tell

SETTINGS = "Social Account Settings"
STUCK_MINUTES = 15
POLL_INTERVAL_S = 20
POLL_MAX = 30
TRANSIENT_CODES = {1, 2, 4, 17, 32, 341, 9007}
TRANSIENT_NETWORK = {"timeout", "network"}
FB_PHOTO_LIMIT = 10


class KillSwitchOff(Exception):
	"""publishing_enabled was switched off while a post was being published."""


class PublishError(Exception):
	"""A failure that retrying will not fix (bad media, rejected asset, approval mismatch)."""


# --------------------------------------------------------------------------- pure decision logic


def next_backoff(attempts: int, base=2, cap=60) -> int:
	"""Minutes to wait after the ``attempts``-th failed attempt: 2, 4, 8, 16, then 32 (cap 60).
	``base`` (first wait, doubling) and ``cap`` come from the rules ``post_retry_base_min`` / ``post_retry_cap_min``."""
	return int(min(base * 2 ** (max(int(attempts or 1), 1) - 1), cap))


def _code_int(value):
	try:
		return int(str(value).split("/")[0])
	except (TypeError, ValueError):
		return None


def classify_error(err) -> str:
	"""'transient' (retry with backoff) or 'permanent'."""
	if isinstance(err, PublishError):
		return "permanent"
	if not isinstance(err, MetaAPIError):
		return "transient"
	if err.code in TRANSIENT_NETWORK:
		return "transient"
	if err.http_status and err.http_status >= 500:
		return "transient"
	if _code_int(err.code) in TRANSIENT_CODES:
		return "transient"
	return "permanent"


def is_trial_refusal(err) -> bool:
	return isinstance(err, MetaAPIError) and "trial" in (err.message or "").lower()


def interpret_status(status_code: str | None) -> str:
	"""Map an IG container status_code to 'done' / 'wait' / 'error'."""
	code = (status_code or "").upper()
	if code in ("FINISHED", "PUBLISHED"):
		return "done"
	if code in ("ERROR", "EXPIRED"):
		return "error"
	return "wait"


def should_run(status, modified, now, stale_minutes=STUCK_MINUTES) -> bool:
	"""Scheduled posts run; a Publishing post only resumes when it has been stuck."""
	if status == "Scheduled":
		return True
	if status == "Publishing" and modified:
		return get_datetime(modified) <= get_datetime(now) - timedelta(minutes=stale_minutes)
	return False


def is_due(next_attempt_at, now) -> bool:
	return not next_attempt_at or get_datetime(next_attempt_at) <= get_datetime(now)


def _g(doc, key, default=None):
	if isinstance(doc, dict):
		return doc.get(key, default)
	return getattr(doc, key, default)


def approval_ok(doc) -> bool:
	return bool(
		_g(doc, "approved_by")
		and _g(doc, "content_hash")
		and _g(doc, "content_hash") == _g(doc, "approval_hash")
	)


def parse_collaborators(text) -> list[str]:
	names = [p.strip().lstrip("@") for p in re.split(r"[,\s;]+", text or "") if p.strip()]
	return names[:3]


def parse_user_tags(text):
	if not text:
		return None
	try:
		tags = json.loads(text) if isinstance(text, str) else text
	except ValueError:
		return None
	return tags if isinstance(tags, list) and tags else None


def ordered_assets(doc) -> list:
	assets = list(_g(doc, "assets") or [])
	return sorted(assets, key=lambda a: cint(_g(a, "idx", 0)))


def _common_fields(doc) -> dict:
	out = {}
	if _g(doc, "caption"):
		out["caption"] = _g(doc, "caption")
	if _g(doc, "location_id"):
		out["location_id"] = _g(doc, "location_id")
	collabs = parse_collaborators(_g(doc, "collaborators"))
	if collabs:
		out["collaborators"] = collabs
	if cint(_g(doc, "ai_label")):
		out["is_ai_generated"] = True
	return out


def build_carousel_child_params(asset) -> dict:
	if _g(asset, "media_type") == "VIDEO":
		return {"media_type": "VIDEO", "video_url": _g(asset, "url"), "is_carousel_item": True}
	return {"image_url": _g(asset, "url"), "is_carousel_item": True}


def build_story_frame_params(doc, asset) -> dict:
	"""``POST /{ig_user_id}/media`` parameters of ONE story item (a single-clip story, or one clip of several). A frame
	with a current rendered clip (``baked_url``, set by ``story_bake.attach_baked``) posts the clip, always a video."""
	p = {"media_type": "STORIES"}
	baked = _g(asset, "baked_url")
	if baked:
		p["video_url"] = baked
	else:
		p["video_url" if _g(asset, "media_type") == "VIDEO" else "image_url"] = _g(asset, "url")
	if cint(_g(doc, "ai_label")):
		p["is_ai_generated"] = True
	return p


def build_container_params(doc, settings: dict | None = None, children: list | None = None, include_trial=True) -> dict:
	"""Parameters for the parent ``POST /{ig_user_id}/media`` call of this post.

	``children`` are the carousel child container ids (Carousel only). ``include_trial`` False is
	the fallback after Meta refuses ``trial_params``.
	"""
	settings = settings or {}
	post_type = _g(doc, "post_type")
	assets = ordered_assets(doc)
	if post_type == "Reel":
		p = _common_fields(doc)
		p.update(
			{
				"media_type": "REELS",
				"video_url": _g(assets[0], "url"),
				"share_to_feed": bool(cint(_g(doc, "share_to_feed"))),
			}
		)
		if _g(doc, "cover_url"):
			p["cover_url"] = _g(doc, "cover_url")
		elif cint(_g(doc, "thumb_offset")):
			p["thumb_offset"] = cint(_g(doc, "thumb_offset"))
		if _g(doc, "audio_name"):
			p["audio_name"] = _g(doc, "audio_name")
		if include_trial and cint(_g(doc, "trial_reel")):
			p["trial_params"] = {"graduation_strategy": settings.get("graduation_strategy") or "MANUAL"}
		return p
	if post_type == "Image":
		p = _common_fields(doc)
		p["image_url"] = _g(assets[0], "url")
		if _g(doc, "alt_text"):
			p["alt_text"] = _g(doc, "alt_text")
		tags = parse_user_tags(_g(doc, "user_tags"))
		if tags:
			p["user_tags"] = tags
		return p
	if post_type == "Carousel":
		p = _common_fields(doc)
		p.update({"media_type": "CAROUSEL", "children": ",".join(children or [])})
		return p
	if post_type == "Story":
		return build_story_frame_params(doc, assets[0])
	raise PublishError(f"Unknown post type: {post_type}")


# --------------------------------------------------------------------------- state helpers


def _publishing_enabled() -> bool:
	return bool(cint(frappe.db.get_single_value(SETTINGS, "publishing_enabled")))


def _guard():
	"""Raise before a Meta write when the kill switch is off. Always reads the live value."""
	if not _publishing_enabled():
		raise KillSwitchOff()


def _set(name, **fields):
	frappe.db.set_value("Social Post", name, fields, update_modified=True)
	frappe.db.commit()


def _set_status(name, status, **fields):
	if status != "Publishing":
		fields.setdefault("publish_lock", "")  # the claim ends with the attempt
	fields.setdefault("studio_fail_kind", "Error" if status == "Failed" else "")  # why it failed (Error / Missed / Refused)
	_set(name, status=status, workflow_state=status, **fields)


def _note(name, text):
	try:
		frappe.get_doc("Social Post", name).add_comment("Comment", text)
		frappe.db.commit()
	except Exception:
		pass


def _step_logged_ok(name, step) -> bool:
	return bool(frappe.db.exists("Publish Log", {"social_post": name, "step": step, "ok": 1}))


# --------------------------------------------------------------------------- scheduler entry


DUE_FIELDS = [
	"name", "next_attempt_at", "slot_time", "approval_hash", "studio_channel", "studio_piece", "studio_version",
	"posting_mode", "posted_by", "posted_how",
]  # fmt: skip


def run_due():
	"""Cron every 5 minutes (never faster). Enqueues one job per due post the SYSTEM posts, marks the slots that
	are past the grace window as Missed, and runs hand-post detection. It posts nothing itself."""
	if not _publishing_enabled():
		return
	if _site_problems():  # not the posting site: no job, no attempt
		return
	now = now_datetime()
	rows = frappe.get_all(
		"Social Post",
		**schedule.due_query(now),
		fields=DUE_FIELDS,
		order_by="slot_time asc",
		limit_page_length=50,
	)
	stuck = frappe.get_all(
		"Social Post",
		filters={"status": "Publishing", "modified": ("<=", add_to_date(now, minutes=-STUCK_MINUTES))},
		pluck="name",
		limit_page_length=20,
	)
	plan = schedule.plan_due(rows, stuck, now)
	for name, approval_hash in plan["post"]:
		enqueue_publish(name, approval_hash)
	schedule.run_side_jobs(plan, now)


def _site_problems() -> list:
	"""Host guard: posting is allowed only on the site named in site config ``studio_publish_host``."""
	return checks.environment_problems(True, publish_config.conf_value(publish_config.HOST_KEY), publish_config.site_name())


def _gate(doc) -> list:
	"""The pre-post checks (kill switch, host, Studio publishable); empty means the post may go out."""
	return checks.check_post(doc)


def job_id(name, approval_hash=None) -> str:
	"""One job per post and approval: a re-approved post is a new job, a double enqueue is the same job."""
	return f"social-publish-{name}-{str(approval_hash)[:12]}" if approval_hash and isinstance(approval_hash, str) else f"social-publish-{name}"


def enqueue_publish(name, approval_hash=None):
	if not approval_hash:
		approval_hash = frappe.db.get_value("Social Post", name, "approval_hash")
	frappe.enqueue(
		"jarz_social.services.publisher.publish_post",
		queue="long",
		timeout=1800,
		job_id=job_id(name, approval_hash),
		deduplicate=True,
		name=name,
	)


@frappe.whitelist()
def stop_all(reason=None):
	"""Kill switch: nothing publishes until publishing_enabled is turned back on."""
	frappe.only_for(("Social Approver", "System Manager"))
	doc = frappe.get_single(SETTINGS)
	doc.publishing_enabled = 0
	doc.kill_reason = reason or "Stopped manually"
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	send_alert("Publishing stopped", f"Kill switch pressed by {frappe.session.user}. {doc.kill_reason}")
	return {"publishing_enabled": 0}


# --------------------------------------------------------------------------- publish_post


def publish_post(name):
	"""Publish (or resume) one post. Safe to call twice.

	Order: kill switch, host guard, row lock and status, the pre-post gate, the resume decision, the claim
	(Publishing, committed), the gate again, then the network. See services/studio/publish/README.md.
	"""
	if not _publishing_enabled():
		return
	site = _site_problems()
	if site:
		_log_refusal(name, site)
		return
	row = frappe.db.get_value("Social Post", name, ["status", "modified"], as_dict=True, for_update=True)
	if not row or not should_run(row.status, row.modified, now_datetime()):
		frappe.db.rollback()
		return
	doc = frappe.get_doc("Social Post", name)
	problems = _gate(doc)
	if problems:
		_refuse(name, problems, claimed=False)
		return
	if not approval_ok(doc):
		_set_status(name, "Failed", last_error="Not approved, or changed after approval. Approve it again.", studio_fail_kind="Refused")
		send_alert("Post blocked", "Post is not approved or changed after approval; nothing was published.", name)
		tell.failed(name, "Not approved, or changed after approval.")
		return
	if row.status == "Publishing" and not _resumable(name, doc):
		return
	if doc.post_type == "Story":
		reasons = schedule.story_problems([name]).get(name)
		if reasons:  # every frame a 9:16 video of 60 s or less (or its rendered clip), never the same file twice
			refused, _waiting = schedule.split_story_problems({name: reasons})
			if refused:
				schedule.route_story_to_hand(name, reasons)
			frappe.db.rollback()  # waiting for the bake: stays Scheduled, the next tick looks again
			return
	if _tiktok_photo_only(doc):  # never posted here: ``tiktok_photo.send_due`` sends the draft, a person posts it (hand.tiktok_photo_reminders)
		frappe.db.rollback()
		return

	attempt = cint(doc.attempts) + 1
	token = f"{str(doc.approval_hash or '')[:12]}:{now_datetime():%Y%m%d%H%M%S}:{attempt}"
	_set_status(name, "Publishing", attempts=attempt, next_attempt_at=None, last_error=None, publish_lock=token)  # the claim, committed before Meta
	problems = _gate(doc)  # fresh, immediately before the network: an approval withdrawn since the first check stops here
	if problems:
		_refuse(name, problems, claimed=True, attempt=attempt)
		return
	settings = _settings_dict()
	try:
		if cint(doc.post_to_instagram):
			_publish_instagram(doc, settings, attempt)
		if cint(doc.post_to_facebook) == 1 and doc.post_type != "Story":  # Facebook only when explicitly 1 on this post
			_publish_facebook(doc, settings, attempt)
		tiktok_error = _publish_tiktok(doc)
		if tiktok_error is not None:
			if _tiktok_retry(doc, tiktok_error, attempt, settings):
				text = f"TikTok: {tiktok_error}"[:900]
				wait = next_backoff(attempt, settings.get("retry_base_min", 2), settings.get("retry_cap_min", 60))
				_set_status(name, "Scheduled", last_error=text, next_attempt_at=add_to_date(now_datetime(), minutes=wait))
				return
			if not cint(doc.post_to_instagram) and not cint(doc.post_to_facebook):  # a TikTok-only post: it did not go out
				text = f"TikTok publish failed: {tiktok_error}"[:900]
				_set_status(name, "Failed", last_error=text)
				tell.failed(name, text)
				send_alert("TikTok publish failed", f"Post {name} did not go to TikTok: {tiktok_error}", name)
				return
			send_alert("TikTok publish failed", f"Instagram/Facebook went out for {name}, TikTok did not: {tiktok_error}", name)
		_set_status(name, "Published", published_at=now_datetime(), last_error=None, posted_by="claude", posted_how="system")
		tell.posted(name)
	except KillSwitchOff:
		frappe.db.rollback()
		_set_status(name, "Scheduled", attempts=max(attempt - 1, 0))
	except Exception as err:
		frappe.db.rollback()
		_handle_failure(name, err, attempt, settings)


def _resumable(name, doc) -> bool:
	"""A Publishing post that was claimed earlier and stalled: decide from the ids and the Publish Log whether a
	second attempt may go on. False (and the post is failed for a person to check) when it may already be live."""
	decision = resume.decide(doc.ig_media_id, doc.ig_container_id, resume.load_rows(name))
	if decision["action"] == resume.NEEDS_PERSON:
		text = f"{decision['reason']} Check the account before retrying."
		resume.write_log(name, "Alert", "resume_refused", False, response=text, error_code="needs_person")
		_set_status(name, "Failed", last_error=text[:900])
		send_alert("Post may already be live", f"Post {name}: {text}", name)
		tell.failed(name, text)
		return False
	if decision["action"] == resume.RECOVER:
		_set(name, ig_media_id=decision["media_id"])
		doc.ig_media_id = decision["media_id"]
	return True


def _refuse(name, problems, claimed, attempt=0):
	"""Record a refusal in Publish Log and leave the post as the state machine says: a problem of the site (Shadow
	mode, wrong host, kill switch) leaves it Scheduled for later; a problem of the post (approval withdrawn, not the
	current version, changed, gate) fails it so a person looks at it."""
	_log_refusal(name, problems, attempt)
	if checks.is_environment_only(problems):
		if claimed:
			_set_status(name, "Scheduled", attempts=max(attempt - 1, 0))
		else:
			frappe.db.rollback()
		return
	text = checks.summary(problems)
	_set_status(name, "Failed", last_error=text, studio_fail_kind="Refused")
	send_alert("Post blocked", f"Nothing was published: {text}", name)
	tell.failed(name, text)


def _log_refusal(name, problems, attempt=0):
	resume.write_log(
		name,
		"Alert",
		"refused",
		False,
		attempt=attempt or None,
		response=schedule.refusal_payload(problems),
		error_code=(checks.codes(problems) or [None])[0],
	)


def _settings_dict() -> dict:
	s = frappe.get_single(SETTINGS)
	return {
		"ig_user_id": s.ig_user_id,
		"fb_page_id": s.fb_page_id,
		"max_attempts": int(publish_config.rule_number("post_max_attempts")),
		"retry_base_min": publish_config.rule_number("post_retry_base_min"),
		"retry_cap_min": publish_config.rule_number("post_retry_cap_min"),
		"graduation_strategy": "MANUAL",
	}


def _handle_failure(name, err, attempt, settings):
	kind = classify_error(err)
	text = str(err)[:900]
	if kind == "transient" and attempt < settings["max_attempts"]:
		wait = next_backoff(attempt, settings.get("retry_base_min", 2), settings.get("retry_cap_min", 60))
		_set_status(name, "Scheduled", last_error=text, next_attempt_at=add_to_date(now_datetime(), minutes=wait))
		return
	_set_status(name, "Failed", last_error=text)
	tell.failed(name, text)
	send_alert(
		"Post failed",
		f"Post {name} failed after {attempt} attempt(s): {text}. Instagram may already be live; check the post before retrying.",
		name,
	)


# --------------------------------------------------------------------------- Instagram


def _call(fn, path, data_or_params, *, name, attempt, step, channel="Instagram", token=None, **kw):
	return fn(path, data_or_params, token=token, social_post=name, channel=channel, step=step, attempt=attempt, **kw)


def _publish_instagram(doc, settings, attempt):
	name = doc.name
	ig = settings["ig_user_id"]
	if not ig:
		raise PublishError("Instagram user id is not set in Social Account Settings")
	if _g(doc, "post_type") == "Story":
		story_bake.attach_baked(doc)  # a frame with a rendered clip posts the clip, not its source file
	if _is_multi_clip_story(doc):
		return _publish_story_frames(doc, settings, attempt)
	media_id = doc.ig_media_id
	if not media_id:
		container = doc.ig_container_id or _create_container(doc, settings, attempt)
		_poll_container(name, container, attempt)
		_guard()
		resume.mark_started(name, "Instagram", "publish", attempt)  # the one call that makes it public
		res = _call(
			meta_client.graph_post, f"{ig}/media_publish", {"creation_id": container},
			name=name, attempt=attempt, step="publish",
		)
		media_id = res.get("id")
		if not media_id:
			raise MetaAPIError("media_publish returned no id", code="no_id")
		_set(name, ig_media_id=media_id, published_at=now_datetime())
		doc.ig_media_id = media_id
	if not doc.ig_permalink:
		try:
			info = _call(
				meta_client.graph_get, str(media_id), {"fields": "permalink"},
				name=name, attempt=attempt, step="permalink",
			)
			if info.get("permalink"):
				_set(name, ig_permalink=info["permalink"])
		except MetaAPIError:
			pass
	if _g(doc, "first_comment") and not _step_logged_ok(name, "first_comment"):
		try:
			_guard()
			_call(
				meta_client.graph_post, f"{media_id}/comments", {"message": doc.first_comment},
				name=name, attempt=attempt, step="first_comment",
			)
		except MetaAPIError as err:
			send_alert("First comment failed", f"Post {name} is live but the first comment failed: {err}", name)


# --------------------------------------------------------------------------- Instagram: a story of several clips


def _is_multi_clip_story(doc) -> bool:
	return _g(doc, "post_type") == "Story" and len(ordered_assets(doc)) > 1


def _frame_error(err, i, n):
	"""The same error with the clip named, so a Failed post says which clip stopped it (class and codes are kept, so
	the retry decision stays the same)."""
	label = story_frames.label(i, n)
	if isinstance(err, MetaAPIError):
		err.message = f"{label}: {err.message}"
		return err
	if isinstance(err, PublishError):
		return PublishError(f"{label}: {err}")
	return RuntimeError(f"{label}: {type(err).__name__}: {str(err)[:300]}")


def _set_frame(asset, **fields):
	"""Per-clip state, committed at once on the Post Asset row (and updated in memory)."""
	if _g(asset, "name"):
		frappe.db.set_value("Post Asset", _g(asset, "name"), fields, update_modified=False)
		frappe.db.commit()
	for k, v in fields.items():
		setattr(asset, k, v)


def _frame_log_rows(name, i) -> list:
	steps = [story_frames.step(i, "publish"), resume.started_step(story_frames.step(i, "publish"))]
	return list(
		frappe.get_all(
			"Publish Log",
			filters={"social_post": name, "step": ["in", steps]},
			fields=["step", "ok", "response", "error_code", "http_status"],
			order_by="creation asc",
			limit_page_length=0,
		)
		or []
	)


def _publish_story_frames(doc, settings, attempt):
	"""A story with several clips: each clip is published as its own story item, in frame order, a short gap between
	them. A clip already live (its media id is on its Post Asset row, or its answer is in the Publish Log) is never
	posted again, so a retry after a failure carries on from the first clip that is not out. The post is Published
	only when the last clip is out; the post keeps the first clip's id and permalink. A failure names the clip."""
	name, ig = doc.name, settings["ig_user_id"]
	assets = ordered_assets(doc)
	n = len(assets)
	posted_now = False
	for i, asset in enumerate(assets, 1):
		if story_frames.frame_done(asset):
			continue
		try:
			if posted_now:
				time.sleep(story_frames.GAP_SECONDS)
			_publish_story_frame(doc, asset, i, n, ig, attempt)
			posted_now = True
		except KillSwitchOff:
			raise
		except Exception as err:
			raise _frame_error(err, i, n) from err
	first = assets[0]
	if not doc.ig_media_id:
		_set(name, ig_media_id=_g(first, "ig_media_id"), published_at=now_datetime())
		doc.ig_media_id = _g(first, "ig_media_id")
	if not doc.ig_permalink:
		try:
			info = _call(
				meta_client.graph_get, str(doc.ig_media_id), {"fields": "permalink"},
				name=name, attempt=attempt, step="permalink",
			)
			if info.get("permalink"):
				_set(name, ig_permalink=info["permalink"])
		except MetaAPIError:
			pass


def _publish_story_frame(doc, asset, i, n, ig, attempt):
	name = doc.name
	state, media_id = story_frames.frame_publish_state(i, _frame_log_rows(name, i))
	if state == story_frames.UNSAFE:
		_set_frame(asset, ig_container_id="")
		raise PublishError(story_frames.unsafe_message(i, n))
	if state == story_frames.DONE:  # live: Instagram answered, only the save was lost
		_set_frame(asset, ig_media_id=media_id, ig_posted_url=_g(asset, "url"), ig_container_id="")
		return
	container = _g(asset, "ig_container_id")
	if not container:
		container = _create_one(ig, build_story_frame_params(doc, asset), name, attempt, story_frames.step(i, "create"))
		_set_frame(asset, ig_container_id=container)  # a retry polls this, never recreates it
	_poll_container(
		name, container, attempt, step=story_frames.step(i, "poll"), on_error=lambda: _set_frame(asset, ig_container_id="")
	)
	_guard()
	publish_step = story_frames.step(i, "publish")
	resume.mark_started(name, "Instagram", publish_step, attempt)  # the call that makes this clip public
	res = _call(
		meta_client.graph_post, f"{ig}/media_publish", {"creation_id": container},
		name=name, attempt=attempt, step=publish_step,
	)
	media_id = res.get("id")
	if not media_id:
		raise MetaAPIError("media_publish returned no id", code="no_id")
	_set_frame(asset, ig_media_id=media_id, ig_posted_url=_g(asset, "url"), ig_container_id="")


def _create_one(ig, params, name, attempt, step):
	_guard()
	res = _call(meta_client.graph_post, f"{ig}/media", params, name=name, attempt=attempt, step=step)
	if not res.get("id"):
		raise MetaAPIError("Container create returned no id", code="no_id")
	return res["id"]


def _create_container(doc, settings, attempt) -> str:
	name, ig = doc.name, settings["ig_user_id"]
	children = None
	if doc.post_type == "Carousel":
		children = [
			_create_one(ig, build_carousel_child_params(a), name, attempt, "create_child")
			for a in ordered_assets(doc)
		]
	params = build_container_params(doc, settings, children=children)
	try:
		container = _create_one(ig, params, name, attempt, "create_container")
	except MetaAPIError as err:
		if "trial_params" not in params or not is_trial_refusal(err):
			raise
		params = build_container_params(doc, settings, include_trial=False)
		container = _create_one(ig, params, name, attempt, "create_container_no_trial")
		_set(name, trial_reel=0)
		_note(name, "Posted as a normal reel: Meta refused trial.")
		send_alert("Reel posted as normal, not trial", f"Meta refused trial_params for {name}: {err}", name)
	_set(name, ig_container_id=container)  # persisted at once: a retry polls this, never recreates it
	doc.ig_container_id = container
	return container


def _poll_container(name, container, attempt, step="poll_status", on_error=None):
	for _ in range(POLL_MAX):
		info = _call(
			meta_client.graph_get, str(container), {"fields": "status_code"},
			name=name, attempt=attempt, step=step,
		)
		state = interpret_status(info.get("status_code"))
		if state == "done":
			return
		if state == "error":
			if on_error:
				on_error()
			else:
				_set(name, ig_container_id="")
			raise PublishError(
				f"Instagram rejected the media (container {info.get('status_code')}). Check the file and caption, then retry."
			)
		time.sleep(POLL_INTERVAL_S)
	raise MetaAPIError("Instagram is still processing the media", code=9007)


# --------------------------------------------------------------------------- Facebook


def _page_token(name, attempt, page_id):
	res = _call(
		meta_client.graph_get, page_id, {"fields": "access_token"},
		name=name, attempt=attempt, step="fb_page_token", channel="Facebook",
	)
	if not res.get("access_token"):
		raise PublishError("Could not get a Page token for the Facebook Page")
	return res["access_token"]


def _publish_facebook(doc, settings, attempt):
	name, page = doc.name, settings["fb_page_id"]
	if doc.fb_post_id:
		return
	if not page:
		raise PublishError("Facebook Page id is not set in Social Account Settings")
	_guard()
	token = _page_token(name, attempt, page)
	assets = ordered_assets(doc)
	caption = doc.caption or ""

	def fb(path, data, step):
		_guard()
		if step in ("fb_publish", "fb_reel_finish"):
			resume.mark_started(name, "Facebook", step, attempt)
		return _call(
			meta_client.graph_post, path, data,
			name=name, attempt=attempt, step=step, channel="Facebook", token=token,
		)

	if doc.post_type == "Image":
		res = fb(f"{page}/photos", {"url": assets[0].url, "caption": caption, "published": True}, "fb_publish")
		post_id = res.get("post_id") or res.get("id")
	elif doc.post_type == "Carousel":
		photos = [a for a in assets if a.media_type == "IMAGE"][:FB_PHOTO_LIMIT]
		if not photos:
			raise PublishError("Facebook multi-photo posts need images; this carousel has none")
		ids = [fb(f"{page}/photos", {"url": a.url, "published": False}, "fb_photo")["id"] for a in photos]
		data = {"message": caption}
		for i, pid in enumerate(ids):
			data[f"attached_media[{i}]"] = {"media_fbid": pid}
		post_id = fb(f"{page}/feed", data, "fb_publish").get("id")
	elif doc.post_type == "Reel":
		start = fb(f"{page}/video_reels", {"upload_phase": "start"}, "fb_reel_start")
		video_id, upload_url = start.get("video_id"), start.get("upload_url")
		if not video_id:
			raise MetaAPIError("Facebook reel start returned no video_id", code="no_id")
		_guard()
		meta_client.graph_post(
			upload_url or f"https://rupload.facebook.com/video-upload/{video_id}",
			{},
			token=token,
			headers={"Authorization": f"OAuth {token}", "file_url": assets[0].url},
			social_post=name,
			channel="Facebook",
			step="fb_reel_upload",
			attempt=attempt,
		)
		fb(
			f"{page}/video_reels",
			{"video_id": video_id, "upload_phase": "finish", "video_state": "PUBLISHED", "description": caption},
			"fb_reel_finish",
		)
		post_id = video_id
	else:
		return
	if not post_id:
		raise MetaAPIError("Facebook returned no post id", code="no_id")
	fields = {"fb_post_id": post_id}
	if doc.post_type == "Reel":
		fields["fb_permalink"] = f"https://www.facebook.com/reel/{post_id}"
	_set(name, **fields)
	if doc.post_type != "Reel":
		try:
			info = _call(
				meta_client.graph_get, str(post_id), {"fields": "permalink_url"},
				name=name, attempt=attempt, step="fb_permalink", channel="Facebook", token=token,
			)
			if info.get("permalink_url"):
				_set(name, fb_permalink=info["permalink_url"])
		except MetaAPIError:
			pass


# --------------------------------------------------------------------------- TikTok


def _has_video(doc) -> bool:
	return any(_g(a, "media_type") == "VIDEO" and _g(a, "url") for a in ordered_assets(doc))


def _tiktok_photo_only(doc) -> bool:
	"""A post that goes to TikTok only and has no video: nothing the system can send."""
	return bool(cint(_g(doc, "post_to_tiktok")) and not cint(_g(doc, "post_to_instagram")) and ordered_assets(doc) and not _has_video(doc))


def _tiktok_transient(err) -> bool:
	"""A TikTok error worth a retry: network trouble, HTTP 429 or 5xx; a setup problem (off, not connected, no video,
	wrong length, a refused host guard, a TikTok business error) is not."""
	if type(err).__name__ != "TikTokError":
		return True  # a crash or a network error
	status = getattr(err, "http_status", None)
	return bool(status and (status >= 500 or status == 429)) or getattr(err, "code", None) in TRANSIENT_NETWORK


def _tiktok_retry(doc, err, attempt, settings) -> bool:
	"""Retry the TikTok part only inside the same grace window a post has (``trial_grace_h``) and the attempt cap."""
	if not _tiktok_transient(err) or attempt >= settings.get("max_attempts", 5):
		return False
	slot = _g(doc, "slot_time")
	if not slot:
		return True
	try:
		grace = publish_config.grace_hours()
	except Exception:
		grace = 3.0
	return now_datetime() + timedelta(minutes=next_backoff(attempt)) <= get_datetime(slot) + timedelta(hours=grace)


def _publish_tiktok(doc):
	"""The TikTok part of a post. Returns None when it went out (or is a person's job), or the error when it failed;
	the failure is recorded on the post (``tiktok_status`` Failed, ``tiktok_error``) and in the Publish Log. A post that
	already has ``tiktok_publish_id`` is never sent twice. A photo is never sent as a video: it goes by hand."""
	if not cint(_g(doc, "post_to_tiktok")) or _g(doc, "post_type") == "Story":  # TikTok has no story API
		return None
	name = doc.name
	if _g(doc, "tiktok_publish_id"):
		if not _has_video(doc):
			return None  # a photo draft already in his TikTok drafts (tiktok_photo): its status stays Draft sent
		_set(name, tiktok_status="Sent", tiktok_error="")
		return None
	if not _has_video(doc):  # a photo: ``tiktok_photo.send_due`` sends the draft; this only keeps the by-hand card as the fallback
		if _g(doc, "tiktok_status") != "By hand":
			_set(name, tiktok_status="By hand", tiktok_error="")
		tell.ready_to_post(name, "TikTok", _g(doc, "assignee"))
		return None
	try:
		from jarz_social.services import tiktok

		tiktok.publish(doc)
	except Exception as err:
		meta_client.log_call(
			social_post=name, channel="TikTok", step="publish", request_path="tiktok.publish",
			ok=False, response=str(err)[:1000], error_code="tiktok",
		)
		_set(name, tiktok_status="Failed", tiktok_error=str(err)[:900])
		return err
	_set(name, tiktok_status="Sent", tiktok_error="")
	return None
