"""Pure rules for the Studio side of Social Post (DATA_MODEL 5.1, 5.2, 12.3).

No ``frappe`` import: the Social Post controller feeds plain values and acts on the answers, so
every rule is unit-tested without a site (tests/studio/test_post_rules.py). Every rule here is
inert for a post that has no Studio piece, version or channel, so rows that existed before the
Studio module behave exactly as before.
"""

from __future__ import annotations

POST_STATUSES = ("Draft", "Checked", "Scheduled", "Publishing", "Published", "Failed", "Cancelled")
# A post in one of these is "still planned": an account match may mark it Published.
PLANNED_STATES = ("Draft", "Checked", "Scheduled", "Failed")

# The channels a person posts by hand (statics and carousels by the founder, stories by the story lead). The one list.
HAND_CHANNELS = ("Feed static", "Feed carousel", "Story")

STORY_MIN_FRAMES = 1
STORY_MAX_FRAMES = 20


def _row(post_type, trial_reel, share_to_feed, post_to_instagram, post_to_tiktok, graduation_flag=""):
	"""One channel's fields. ``post_to_facebook`` is 0 on every Studio channel: the old system never posted to Facebook."""
	return {
		"post_to_facebook": 0,
		"post_type": post_type,
		"trial_reel": trial_reel,
		"share_to_feed": share_to_feed,
		"post_to_instagram": post_to_instagram,
		"post_to_tiktok": post_to_tiktok,
		"graduation_flag": graduation_flag,
	}


# studio_channel -> the Social Post fields it sets (5.1 channel mapping).
CHANNEL_MAP = {
	"Feed reel": _row("Reel", 0, 1, 1, 0),
	"Trial reel": _row("Reel", 1, 0, 1, 0),
	"Trial reel → feed": _row("Reel", 1, 0, 1, 0, "Graduate"),
	"Feed static": _row("Image", 0, 0, 1, 0),
	"Feed carousel": _row("Carousel", 0, 0, 1, 0),
	"TikTok": _row("Reel", 0, 0, 0, 1),
	"Story": _row("Story", 0, 0, 1, 0),
}
TRIAL_CHANNELS = ("Trial reel", "Trial reel → feed")
REEL_CHANNELS = ("Feed reel", "Trial reel", "Trial reel → feed", "TikTok")
FEED_CHANNELS = ("Feed reel", "Feed static", "Feed carousel")

# Which Studio Piece formats a channel accepts.
CHANNEL_FORMATS = {
	"Feed reel": ("reel", "trial"),
	"Trial reel": ("reel", "trial"),
	"Trial reel → feed": ("reel", "trial"),
	"TikTok": ("reel",),  # the feed reel only; a trial piece is refused (5.1)
	"Feed static": ("static",),
	"Feed carousel": ("carousel",),
	"Story": ("story",),
}
TRIAL_USES = ("Trial only", "Trial + paid")
TRIAL_CHANNEL_USES = ("Trial only", "Trial + paid", "Feed + paid")


def channel_fields(channel: str | None) -> dict | None:
	"""Fields a ``studio_channel`` sets on the post, or None for a blank / unknown channel."""
	row = CHANNEL_MAP.get(channel or "")
	return dict(row) if row else None


def is_studio_post(studio_piece=None, studio_version=None, studio_channel=None) -> bool:
	return bool(studio_piece or studio_version or studio_channel)


def channel_required_error(studio_piece, studio_version, studio_channel) -> str | None:
	if (studio_piece or studio_version) and not studio_channel:
		return "Pick a channel for a post that belongs to a Studio piece."
	return None


def version_link_error(studio_piece, studio_version, version_piece) -> str | None:
	"""The version that goes out must belong to the piece of the post."""
	if studio_version and studio_piece and version_piece and version_piece != studio_piece:
		return "The version belongs to another piece."
	return None


def channel_format_error(channel, piece_format, piece_use) -> str | None:
	"""Channel against the piece's format and use (5.1). A blank format or use is skipped."""
	if not channel or channel not in CHANNEL_FORMATS:
		return None
	if piece_format:
		if channel == "TikTok" and piece_format == "trial":
			return "TikTok takes the feed reel only: a trial reel piece cannot go to TikTok."
		if piece_format not in CHANNEL_FORMATS[channel]:
			return f"The channel {channel} does not fit a piece of format {piece_format}."
	if piece_use:
		if channel in TRIAL_CHANNELS and piece_use not in TRIAL_CHANNEL_USES:
			return f"A piece used as {piece_use} cannot take a trial channel."
		if channel in REEL_CHANNELS and channel not in TRIAL_CHANNELS and piece_use in TRIAL_USES:
			return f"A piece used as {piece_use} only goes out as a trial reel."
	return None


def review_required(posting_mode, studio_channel) -> bool:
	"""A hand-posted story needs no review outcome (its piece is created Approved)."""
	return not (studio_channel == "Story" and posting_mode == "By hand")


def hand_post_ready(*, status, posting_mode, studio_channel, review_outcome=None) -> bool:
	"""THE definition of "this planned hand post is ready for its poster". The lists (``calendar.ready_to_post``, the Today
	line), the ``ready_to_post`` notification and the reminders of ``hand_check`` all ask this and nothing else.

	A post the person posts by hand (a static, a carousel or a story) that the plan has let through: ``Scheduled`` (what
	``scheduling.advance`` leaves a hand post at, stamped by the controller), or ``Checked`` with an Approved version (the
	state between the pre-flight and the schedule step; a hand-posted story needs no review outcome). A ``Draft`` or a
	``Failed`` post is planned but not ready. Time is not part of it: the lists add the one-hour lead, the reminders the
	slot. (``hand_check`` MATCHES a hand post against the account over the wider net ``PLANNED_STATES``, so a post that
	was posted without being scheduled is still found.)"""
	if posting_mode != "By hand" or studio_channel not in HAND_CHANNELS:
		return False
	if status == "Scheduled":
		return True
	if status != "Checked":
		return False
	return (not review_required(posting_mode, studio_channel)) or review_outcome == "Approved"


def hand_post_due(*, studio_channel, slot_time, now, lead_min=0) -> bool:
	"""THE time rule of a ready hand post, next to ``hand_post_ready`` and asked by the same four callers (the list, the
	Today line, the reminders and so the notification). ``slot_time`` and ``now`` are naive Cairo datetimes.

	From ``lead_min`` minutes before its slot a hand post is due; a static or a carousel stays due until it is posted,
	moved or closed, however late, but a hand STORY is due only on its slot's own calendar day: after that day it is no
	longer "ready to post" (it is a "didn't go out" item in the drift list, where it is posted, moved or closed)."""
	from datetime import timedelta

	if slot_time is None or now < slot_time - timedelta(minutes=lead_min):
		return False
	return studio_channel != "Story" or now.date() <= slot_time.date()


def imported_hand_ready_wanted(
	*, status, posting_mode, studio_channel, studio_version, version_name, review_outcome, is_current, piece_stage, parked=False, archived=False
) -> bool:
	"""The old Studio had this hand post planned on a piece it had scheduled: the importer left it ``Scheduled`` (the state
	``scheduling.advance`` would give it) and it needs the stamp the controller would have written, or its next save would
	send it back to Draft. A story needs no review outcome; a static or carousel needs its current version Approved."""
	return bool(
		status == "Scheduled"
		and posting_mode == "By hand"
		and studio_channel in HAND_CHANNELS
		and studio_version
		and studio_version == version_name
		and is_current
		and ((not review_required(posting_mode, studio_channel)) or review_outcome == "Approved")
		and piece_stage == "Scheduled"
		and not parked
		and not archived
	)


def imported_approval_wanted(
	*, status, posting_mode, studio_channel, studio_version, version_name, review_outcome, is_current, piece_stage, parked=False, archived=False
) -> bool:
	"""The old Studio had approved and planned this post: its piece was Scheduled, the post carries the piece's current
	version, that version's review outcome is Approved, and the post is Scheduled and posted by the system. Anything
	else (a hand post, a Draft, a version that was not approved, a piece the old Studio had not scheduled) is not."""
	return bool(
		status == "Scheduled"
		and posting_mode == "By system"
		and studio_channel
		and review_required(posting_mode, studio_channel)
		and studio_version
		and studio_version == version_name
		and is_current
		and review_outcome == "Approved"
		and piece_stage == "Scheduled"
		and not parked
		and not archived
	)


def approval_errors(
	*,
	old_state,
	new_state,
	posting_mode,
	studio_channel,
	studio_piece,
	studio_version,
	review_outcome,
	posted_how=None,
) -> list[str]:
	"""The approved-version rule (5.1, 12.3). Empty list = fine.

	* Checked or Scheduled needs the version's review_outcome = Approved (not for a hand-posted story).
	* Published by a person ("Mark posted") needs it too, except a post matched from the account.
	Posts with no Studio piece or version are never affected.
	"""
	if not (studio_piece or studio_version) or old_state == new_state:
		return []
	if not review_required(posting_mode, studio_channel):
		return []
	approved = review_outcome == "Approved" and bool(studio_version)
	if new_state in ("Checked", "Scheduled") and not approved:
		return ["This piece is not approved yet, so the post cannot be scheduled."]
	if new_state == "Published" and not approved and posted_how != "matched":
		return ["This piece is not approved yet, so it cannot be posted."]
	return []


def hand_posting_errors(assignee_team, posting_mode) -> list[str]:
	if assignee_team == "claude" and posting_mode == "By hand":
		return ["This post is posted by hand, and Claude does not post by hand. Choose the person who posts it."]
	return []


def cancel_error(old_state, new_state, skip_reason, studio_linked: bool) -> str | None:
	if studio_linked and new_state == "Cancelled" and old_state != "Cancelled" and not (skip_reason or "").strip():
		return "Say why the post will not go out (Won't post because)."
	return None


def story_asset_error(n: int) -> str | None:
	"""A story post carries 1 to 20 frames (one story slot, several frames)."""
	if n < STORY_MIN_FRAMES or n > STORY_MAX_FRAMES:
		return f"A Story needs {STORY_MIN_FRAMES} to {STORY_MAX_FRAMES} media files (this one has {n})."
	return None


def story_post_state(frames) -> tuple[str, str]:
	"""Post state from story frame statuses (12.3, old ``frame_status_set``).

	``frames``: iterable of dicts with ``status`` (``posted``, ``skipped`` or blank) and ``reason``.
	Returns (state, skip_reason): ``Open`` while any frame is undecided (a reopened frame reopens
	the post), ``Published`` when all are decided and at least one posted, ``Cancelled`` when all
	were skipped (the reasons joined into skip_reason).
	"""
	frames = list(frames or [])
	if not frames or any((f.get("status") or "") not in ("posted", "skipped") for f in frames):
		return "Open", ""
	if any(f.get("status") == "posted" for f in frames):
		return "Published", ""
	reasons = []
	for f in frames:
		r = (f.get("reason") or "").strip()
		if r and r not in reasons:
			reasons.append(r)
	return "Cancelled", "; ".join(reasons)


def map_legacy_status(old_status, archived) -> str | None:
	"""Old ``st_post.status`` to the new Social Post status (5.1 mapping). None = not imported.

	A planned post is always imported as Draft: ``scheduling.advance`` moves an approved one on
	to Checked and Scheduled later, so the import itself never schedules or publishes.
	"""
	if archived:
		return None
	return {"posted": "Published", "skipped": "Cancelled", "planned": "Draft"}.get(old_status)


def legacy_posted_how(posted_by) -> str:
	"""posted_how for a migrated posted row: matched / system / hand (5.1 mapping)."""
	who = (posted_by or "").strip().lower()
	if who == "instagram":
		return "matched"
	if who in ("claude", "server"):
		return "system"
	return "hand"


def asset_rows_from_media(medias) -> list[dict]:
	"""Post Asset rows from Studio Media dicts, in order (5.2).

	url = feed_url or cdn_url; media_type from kind; width, height, duration_s and size_bytes
	copied from the media row. A media row with no url is skipped.
	"""
	rows = []
	for m in medias or []:
		url = (m.get("feed_url") or m.get("cdn_url") or "").strip()
		if not url:
			continue
		rows.append(
			{
				"studio_media": m.get("name"),
				"url": url,
				"media_type": "VIDEO" if (m.get("kind") or "").lower() == "video" else "IMAGE",
				"width": m.get("width") or 0,
				"height": m.get("height") or 0,
				"duration_s": m.get("duration_s") or 0,
				"size_bytes": m.get("bytes") or 0,
			}
		)
	return rows


# ------------------------------------------------------------------ story preflight (the old ig_story.py checks)

STORY_RATIO = 9 / 16
STORY_RATIO_TOL = 0.02
STORY_MAX_SECONDS = 60.0


def story_auto_problems(assets, already_posted: bool = False) -> list[str]:
	"""Why a story may not be posted by the system (empty = it may). The old story poster refused anything that was not
	one 9:16 video of 60 s or less, and never posted the same file twice. ``assets``: dicts with ``media_type``, ``width``,
	``height``, ``duration_s``. The system posts ONE frame; a multi-frame story is refused (posting frame 1 and marking
	the post Published would drop the rest), so it goes by hand. A missing size or length cannot be confirmed and refuses."""
	assets = list(assets or [])
	out = []
	if len(assets) != 1:
		out.append(f"A story posted by the system must be one frame; this one has {len(assets)}.")
	if assets:
		a = assets[0]
		is_video = str(a.get("media_type") or "").upper() == "VIDEO"
		if not is_video:
			out.append("The system posts story videos only; a photo story is posted by hand.")
		w, h = float(a.get("width") or 0), float(a.get("height") or 0)
		if not (w and h):
			out.append("The story file's size is unknown, so 9:16 cannot be confirmed.")
		elif abs(w / h - STORY_RATIO) > STORY_RATIO_TOL:
			out.append(f"The story is {int(w)}x{int(h)}, not 9:16.")
		d = float(a.get("duration_s") or 0)
		if is_video:
			if not d:
				out.append("The story's length is unknown, so 60 s or less cannot be confirmed.")
			elif d > STORY_MAX_SECONDS:
				out.append(f"The story is {d:.0f} s; the limit is {STORY_MAX_SECONDS:.0f} s.")
	if already_posted:
		out.append("This file was already posted as a story; the same file is never posted twice.")
	return out
