"""Send to TikTok now: the founder sends only the TikTok part of a post whose Instagram part is already out.

Why it exists: the publisher takes Scheduled posts only, a Published post cannot move, Retry works on Failed posts only,
and putting a Published post back to Scheduled would run its Facebook and first-comment steps again. This sends the
TikTok part and nothing else; it never calls Instagram, Facebook or the first comment and never changes the post's
status, slot or approval hash.

Allowed only when the post is Published, goes to TikTok, has no ``tiktok_publish_id`` and its ``tiktok_status`` is not
Sent or Draft sent (so: planned, missed past the grace, Failed or By hand). It passes the locks of any publish (kill
switch, posting host, Shadow mode via ``checks.guard_publish_action``; ``tiktok_enabled``; connected) and the approval
check (approved, hash unchanged since approval). A video goes through ``tiktok.publish``; a photo post goes the way it
goes at its slot: converted if needed and sent to the founder's TikTok drafts (``tiktok_photo``).

One send only: a pending Publish Log row is written and committed before the request, and a second call while one is
unsettled is refused (a settled send has a ``tiktok_publish_id`` and is refused by the first rule).
"""

from __future__ import annotations

import frappe
from frappe.utils import cint, cstr

from jarz_social.services import tiktok, tiktok_photo
from jarz_social.services.studio import approval, calendar_api, errors, lifecycle_facts, post_rules, words
from jarz_social.services.studio.gate import problem
from jarz_social.services.studio.publish import checks, resume, tell

POST = "Social Post"
PENDING_STEP, CLEARED_STEP, AUDIT_STEP = "send_now_pending", "send_now_cleared", "send_now"


def _g(row, key, default=None):
	return row.get(key, default) if hasattr(row, "get") else getattr(row, key, default)


def _assets(doc) -> list:
	return sorted(list(_g(doc, "assets") or []), key=lambda a: cint(_g(a, "idx", 0)))


def kind_of(doc) -> str | None:
	"""``video`` (any video file: it goes as a video, as the publisher does), ``photo`` (every file a picture) or None."""
	assets = _assets(doc)
	if any(cstr(_g(a, "media_type")).upper() == "VIDEO" and _g(a, "url") for a in assets):
		return "video"
	if assets and all(cstr(_g(a, "media_type")).upper() == "IMAGE" and _g(a, "url") for a in assets):
		return "photo"
	return None


def refusal(row) -> tuple[str, str] | None:
	"""``(code, plain reason)`` when the TikTok part of this post cannot be sent now, else None. Pure over the row."""
	no = post_rules.tiktok_now_refusal({k: _g(row, k) for k in ("status", "post_to_tiktok", "tiktok_publish_id", "tiktok_status")})
	if no:
		return no
	if kind_of(row) is None:
		return "no_files", "This post has no video or pictures to send to TikTok."
	return None


def pending_sends(post_name: str) -> int:
	"""Sends started and never settled, video and photo: pending rows minus cleared rows."""
	f = {"social_post": post_name, "channel": "TikTok"}
	mine = frappe.db.count("Publish Log", {**f, "step": PENDING_STEP}) - frappe.db.count("Publish Log", {**f, "step": CLEARED_STEP})
	return max(0, mine) + max(0, tiktok.pending_photo_sends(post_name))


def approval_problems(doc) -> list[dict]:
	"""The approval check of any publish, for a post that is already Published: approved by someone, the version still
	approved and current, the gate still passing, and the stored approval hash equal to the hash of what is stored now.
	Fails closed."""
	try:
		post, facts = lifecycle_facts.load_post_facts(doc.name)
		recomputed = checks.recompute_hash(doc)
		post["content_hash"] = recomputed
		out = [p for p in approval.publishable({**post, "status": "Scheduled"}, facts) if p["code"] != "not_scheduled"]
		stamped = _g(doc, "approved_by") and _g(doc, "approval_hash") and _g(doc, "approval_hash") == recomputed
		if not stamped and not any(p["code"] in ("changed_after_approval", "not_approved") for p in out):
			out.append(problem("changed_after_approval", words.line("pub.changed")))
		return out
	except Exception:
		try:
			frappe.log_error(title="jarz_social: send to TikTok now check failed", message=frappe.get_traceback())
		except Exception:
			pass
		return [problem(checks.CHECK_FAILED, "The pre-post check could not run, so nothing was sent.")]


def _set(name, **fields):
	frappe.db.set_value(POST, name, fields, update_modified=True)
	frappe.db.commit()


def _audit(name, kind, step) -> None:
	"""One Publish Log row saying who sent what, committed before the request (the pending mark for a video)."""
	resume.write_log(
		name, "TikTok", step, step != PENDING_STEP,
		response={"action": words.plain(words.line("cal.send_tiktok_now")), "kind": kind, "by": frappe.session.user}, strict=True,
	)


def send_tiktok_now(post_id) -> dict:
	"""Send the TikTok part of one Published post. Returns the updated post (the wire). Raises a Studio error with a plain
	reason when it may not or could not be sent; what TikTok said is stored on the post first."""
	if not post_id or not frappe.db.exists(POST, post_id):
		raise errors.StudioNotFoundError()
	frappe.db.get_value(POST, post_id, ["status", "tiktok_status", "tiktok_publish_id"], for_update=True)  # a second click waits here
	doc = frappe.get_doc(POST, post_id)
	if not (_g(doc, "studio_channel") or _g(doc, "studio_piece")):
		raise errors.StudioNotFoundError()
	no = refusal(doc)
	if no:
		code, why = no
		if code == "already":
			raise errors.StudioAlreadyDoneError(current=calendar_api.post_get(post_id), message=why)
		raise errors.StudioValidationError(why, field="post_id")
	checks.guard_publish_action("tiktok_send_now", social_post=post_id)  # kill switch, posting host, Shadow mode
	s = frappe.get_single("Social Account Settings")
	if not cint(s.get("tiktok_enabled")):
		raise errors.StudioValidationError("TikTok is switched off in settings.", field="post_id")
	if not tiktok.is_connected(s):
		raise errors.StudioValidationError("TikTok is not connected. Connect it in the settings first.", field="post_id")
	stops = approval_problems(doc)
	if stops:
		raise errors.StudioGateError(stops, message=stops[0]["message"])
	piece = _g(doc, "studio_piece")
	if piece and frappe.db.exists(POST, {"studio_piece": piece, "name": ["!=", post_id], "status": ["!=", "Cancelled"], "tiktok_publish_id": ["is", "set"]}):
		raise errors.StudioValidationError("Another post of this piece already went to TikTok.", field="post_id")
	if pending_sends(post_id) > 0:
		raise errors.StudioValidationError("An earlier send started and TikTok never confirmed it. Check TikTok before sending again.", field="post_id")
	(_send_video if kind_of(doc) == "video" else _send_photo)(doc)
	return calendar_api.post_get(post_id)


def _unconfirmed(name):
	"""The request may have gone out and we do not know: the pending mark stays, so nothing is sent a second time."""
	_set(name, tiktok_status="By hand", tiktok_error=words.plain(words.line("tiktok.why.unconfirmed"))[:900])
	raise errors.StudioValidationError("A send started and TikTok never confirmed it. Check TikTok before sending again.", field="post_id")


def _send_video(doc) -> None:
	name = doc.name
	seconds = float(_g(tiktok._video_asset(doc), "duration_s") or 0)
	if seconds and not (tiktok.MIN_SECONDS <= seconds <= tiktok.MAX_SECONDS):
		raise errors.StudioValidationError(f"The video is {seconds:.0f}s; TikTok takes {tiktok.MIN_SECONDS} to {tiktok.MAX_SECONDS}s.", field="post_id")
	_audit(name, "video", PENDING_STEP)  # committed before the request
	try:
		tiktok.publish(doc)
	except tiktok.TikTokError as exc:
		if exc.code is None and exc.http_status is None:  # no answer we can read: it may have gone out
			_unconfirmed(name)
		resume.write_log(name, "TikTok", CLEARED_STEP, True)  # TikTok (or our own guard) answered: nothing was made
		_set(name, tiktok_status="Failed", tiktok_error=cstr(exc)[:900])
		raise errors.StudioValidationError(f"TikTok did not take it: {exc}", field="post_id") from None
	except (errors.StudioGateError, errors.StudioValidationError):
		resume.write_log(name, "TikTok", CLEARED_STEP, True)  # refused by the lock before any request
		raise
	except Exception:
		frappe.log_error(title="jarz_social: send to TikTok now failed", message=frappe.get_traceback())
		_unconfirmed(name)
	resume.write_log(name, "TikTok", CLEARED_STEP, True)
	_set(name, tiktok_status="Sent", tiktok_error="")


def _send_photo(doc) -> None:
	name = doc.name
	_rows, urls = tiktok_photo._asset_urls(doc)
	_audit(name, "photo", AUDIT_STEP)
	try:
		tiktok_photo._send(doc, urls)  # its own pending mark is written and committed before the request
	except tiktok_photo.ByHand as exc:
		why = words.plain(words.line("tiktok.why." + exc.code, detail=exc.detail))
		_set(name, tiktok_status="By hand", tiktok_error=why[:900])
		raise errors.StudioValidationError(f"The photo draft was not sent: {why}.", field="post_id") from None
	except tiktok.TikTokError as exc:
		if exc.code == "unconfirmed":
			_unconfirmed(name)
		_set(name, tiktok_status="By hand", tiktok_error=cstr(exc)[:900])
		raise errors.StudioValidationError(f"TikTok did not take it: {exc}", field="post_id") from None
	except (errors.StudioGateError, errors.StudioValidationError):
		raise
	except Exception:
		frappe.log_error(title="jarz_social: send to TikTok now (photo) failed", message=frappe.get_traceback())
		if tiktok.pending_photo_sends(name) > 0:
			_unconfirmed(name)
		raise errors.StudioValidationError("The pictures could not be prepared for TikTok.", field="post_id") from None
	_set(name, tiktok_status="Draft sent", tiktok_error="")
	tell.tiktok_draft_sent(name, _g(doc, "assignee"))
