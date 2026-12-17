"""Pure rules for the Studio side of Social Post (DATA_MODEL 5.1, 5.2, 12.3).

No ``frappe`` import: the Social Post controller feeds plain values and acts on the answers, so
every rule is unit-tested without a site (tests/studio/test_post_rules.py). Every rule here is
inert for a post that has no Studio piece, version or channel, so rows that existed before the
Studio module behave exactly as before.
"""

from __future__ import annotations

import re

from jarz_social.services.studio import words

POST_STATUSES = ("Draft", "Checked", "Scheduled", "Publishing", "Published", "Failed", "Cancelled")
# A post in one of these is "still planned": an account match may mark it Published.
PLANNED_STATES = ("Draft", "Checked", "Scheduled", "Failed")

# The channels a person posts by hand (statics and carousels by the founder, stories by the story lead). The one list.
HAND_CHANNELS = ("Feed static", "Feed carousel", "Story")

# Who posts what (Abdelrahman, 11 Dec 2026: videos by the Studio, statics and carousels by hand so a person adds the music).
VIDEO_CHANNELS = ("Feed reel", "Trial reel", "Trial reel → feed", "TikTok")  # always By system
HAND_FEED_CHANNELS = ("Feed static", "Feed carousel")  # always By hand, by a named person
# A Feed reel slot that shares a trial reel to followers is a tap in the Instagram app (the Graph API cannot do it, and a
# re-upload would be a duplicate post), so it stays By hand. There is no structured field for the trial link, so the post
# instructions (``post_how``) or the note say it in words. Matched case-insensitively.
SHARE_TO_FOLLOWERS_MARKERS = ("share to followers", "share the trial reel to followers")
HAND_FEED_LEAD_MIN = 30  # the poster is told this long before the slot
HAND_FEED_LATE_MIN = 45  # not posted this long after the slot: the lead and the poster are told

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


# Instagram posts that also carry the TikTok part (one post, two platforms). A story does not: TikTok has no story API.
IG_TIKTOK_CHANNELS = ("Feed reel", "Trial reel", "Trial reel → feed", "Feed static", "Feed carousel")
TIKTOK_PHOTO_CHANNELS = ("Feed static", "Feed carousel")  # the TikTok part starts By hand; ``tiktok_photo`` sends the draft ahead of the slot

# studio_channel -> the Social Post fields it sets (5.1 channel mapping). The Instagram channels set the TikTok part
# to 1; ``tiktok_part_wanted`` clears it on a later post of the same piece (a piece goes to TikTok once).
CHANNEL_MAP = {
	"Feed reel": _row("Reel", 0, 1, 1, 1),
	"Trial reel": _row("Reel", 1, 0, 1, 1),
	"Trial reel → feed": _row("Reel", 1, 0, 1, 1, "Graduate"),
	"Feed static": _row("Image", 0, 0, 1, 1),
	"Feed carousel": _row("Carousel", 0, 0, 1, 1),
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
	"""A story needs no review outcome, posted by hand or by the system: a hand story's piece is created Approved, and a
	system story (every frame a video) has no caption or sell verdict to approve. Everything else does."""
	return studio_channel != "Story"


def hand_post_ready(*, status, posting_mode, studio_channel, review_outcome=None, post_how=None, note=None) -> bool:
	"""THE definition of "this planned hand post is ready for its poster". The lists (``calendar.ready_to_post``, the Today
	line), the ``ready_to_post`` notification and the reminders of ``hand_check`` all ask this and nothing else.

	A post the person posts by hand (a static, a carousel or a story) that the plan has let through: ``Scheduled`` (what
	``scheduling.advance`` leaves a hand post at, stamped by the controller), or ``Checked`` with an Approved version (the
	state between the pre-flight and the schedule step; a story needs no review outcome). A ``Draft`` or a
	``Failed`` post is planned but not ready. Time is not part of it: the lists add the one-hour lead, the reminders the
	slot. (``hand_check`` MATCHES a hand post against the account over the wider net ``PLANNED_STATES``, so a post that
	was posted without being scheduled is still found.)"""
	if posting_mode != "By hand" or not (studio_channel in HAND_CHANNELS or is_trial_share(studio_channel, post_how, note)):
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

	* Checked or Scheduled needs the version's review_outcome = Approved (not for a story).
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


def is_trial_share(studio_channel, post_how=None, note=None) -> bool:
	"""A Feed reel slot that shares a trial reel to followers (by hand, in the app)."""
	if studio_channel != "Feed reel":
		return False
	text = f"{post_how or ''} {note or ''}".lower()
	return any(m in text for m in SHARE_TO_FOLLOWERS_MARKERS)


def hand_feed_kind(studio_channel, post_how=None, note=None) -> bool:
	"""A feed post a named person posts by hand: a static, a carousel or a trial-share Feed reel."""
	return studio_channel in HAND_FEED_CHANNELS or is_trial_share(studio_channel, post_how, note)


def default_posting_mode(channel, current=None, post_how=None, note=None, story_all_video=None) -> str:
	"""The way a post goes out for a channel: videos By system, statics and carousels By hand. A story with no mode yet is
	By system only when every frame is a video (``story_all_video`` True) and By hand otherwise (any photo frame, or
	frames not known). A story never keeps By system when it has a photo frame (``story_all_video`` False): that is By
	hand; with ``story_all_video`` None (not known) it keeps ``current``. A blank channel keeps ``current`` or By system."""
	if is_trial_share(channel, post_how, note):
		return "By hand"
	if channel in VIDEO_CHANNELS:
		return "By system"
	if channel in HAND_FEED_CHANNELS:
		return "By hand"
	if channel == "Story":
		if story_all_video is False:
			return "By hand"
		return current or ("By system" if story_all_video else "By hand")
	return current or "By system"


def video_by_hand_errors(studio_channel, posting_mode, post_how=None, note=None) -> list[str]:
	"""A video channel (feed reel, trial reel, TikTok) cannot be set to By hand: the Studio posts videos. There is no
	override flag (``post_how`` is the poster's instructions, not a flag)."""
	if studio_channel in VIDEO_CHANNELS and posting_mode == "By hand" and not is_trial_share(studio_channel, post_how, note):
		return [words.line("post.video_by_hand")]
	return []


def needs_named_poster(studio_channel, posting_mode, assignee, post_how=None, note=None) -> bool:
	"""A By hand feed post (static or carousel) with no named person as owner. A team alone is not a person."""
	return hand_feed_kind(studio_channel, post_how, note) and posting_mode == "By hand" and not assignee


def named_poster_errors(old_state, new_state, studio_channel, posting_mode, assignee, post_how=None, note=None) -> list[str]:
	"""A By hand static or carousel cannot become Checked or Scheduled without a named person as owner."""
	if new_state in ("Checked", "Scheduled") and old_state != new_state and needs_named_poster(studio_channel, posting_mode, assignee, post_how, note):
		return [words.line("post.needs_person")]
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


POST_LANGS = ("ar", "en")
DEFAULT_POST_LANG = "ar"  # a bilingual feed post goes out in Arabic unless the post names English


def media_for_lang(rows, lang: str | None = None) -> list[str]:
	"""The media of a version that a post sends, in version order.

	``rows``: dicts with ``media`` and ``lang`` (``en``, ``ar`` or blank), one per Studio Version Media row. A version
	can hold the same static (or carousel) in English and in Arabic (``versions.add`` ``langs``); the post sends one
	language: its own ``studio_lang``, Arabic when it names none. Rows with no language are kept (a slide both
	languages share). A version with files in one language only, or none marked, is sent whole, as it is.
	"""
	rows = [r for r in rows or [] if r.get("media")]
	have = {(r.get("lang") or "").strip().lower() for r in rows} & set(POST_LANGS)
	if len(have) < 2:
		return [r["media"] for r in rows]
	want = (lang or "").strip().lower()
	if want not in POST_LANGS:
		want = DEFAULT_POST_LANG
	return [r["media"] for r in rows if (r.get("lang") or "").strip().lower() in ("", want)]


LABEL_FIELDS = ("persona", "situation")


def labels_from_piece(post, piece) -> dict:
	"""Persona and situation a post takes from its piece: only the ones the post has empty and the piece has set.
	A post's own value is never overwritten (DATA_MODEL 5.1: the post copies them from the piece)."""
	out = {}
	for f in LABEL_FIELDS:
		mine = str((post or {}).get(f) or "").strip()
		theirs = str((piece or {}).get(f) or "").strip()
		if not mine and theirs:
			out[f] = theirs
	return out


# ------------------------------------------------------------------ story preflight (the old ig_story.py checks)

STORY_RATIO = 9 / 16
STORY_RATIO_TOL = 0.02
STORY_MAX_SECONDS = 60.0
# Most clips one story post may carry when the system posts it (each clip is its own container, a poll and a publish, a
# few minutes at worst, inside the 30 minute job). A post of 11 to 20 frames is still a valid story: a person posts it.
STORY_AUTO_MAX_FRAMES = 10


BAKE_WAIT = "Waiting for the bake"  # a reason that starts with this is not a refusal: the clip is being rendered


def frame_needs_bake(media_type, overlay_text=None) -> bool:
	"""A story frame is rendered into its own clip before the system posts it when it is a photo (a still of 5 s) or a
	video that carries a typed line (the line is burned into the clip). A video with no text is posted as it is."""
	return str(media_type or "").upper() != "VIDEO" or bool(str(overlay_text or "").strip())


def is_bake_wait(reason) -> bool:
	"""True for the "Waiting for the bake" reasons (with or without the ``Frame N: `` tag)."""
	text = str(reason or "")
	return text.startswith(BAKE_WAIT) or bool(re.match(r"Frame \d+: " + BAKE_WAIT, text))


def story_mode_for(media_types) -> str:
	"""The way a story goes out (owner's rule, 17 Dec 2026): By system only when it has at least one frame and every frame
	is a video; any photo frame (or no frames yet) means By hand."""
	kinds = [str(t or "").upper() for t in media_types or ()]
	return "By system" if kinds and all(k == "VIDEO" for k in kinds) else "By hand"


def story_mode_guard(studio_channel, posting_mode, media_types) -> str | None:
	"""The mode a story must be forced to, or None to leave it. A story with a photo frame is never By system (the owner's
	rule: the system posts story videos only): By system with any non-video asset gives "By hand". A story with no
	assets yet, a hand story and every other channel are left alone."""
	kinds = [str(t or "").upper() for t in media_types or ()]
	if studio_channel == "Story" and posting_mode == "By system" and kinds and any(k != "VIDEO" for k in kinds):
		return "By hand"
	return None


def story_auto_problems(assets, already_posted=False) -> list[str]:
	"""Why a story may not be posted by the system (empty = it may). The system posts a story when it has at least one
	video frame, 1 to ``STORY_AUTO_MAX_FRAMES`` frames, every frame is a video that is a postable clip, and none of its files was posted
	as a story before. ``assets``: dicts with ``media_type``, ``width``, ``height``, ``duration_s`` in frame order, and
	optionally ``overlay_text``, ``baked`` (the rendered clip: ``width``, ``height``, ``duration_s``) and
	``bake_current`` (the clip was rendered from this file and this text). A frame is postable when it is a 9:16 video of
	60 s or less with no typed text, or when its rendered clip is current. A video with typed text and no
	current clip is "Waiting for the bake" (not a refusal: the renderer makes it). A story with any photo frame goes by
	hand (a refusal that routes it there).
	A missing size or length cannot be confirmed and refuses. ``already_posted``: True (one file) or the 1-based frame
	numbers whose file was posted before. A single-frame story keeps the plain wording; a longer one names the frame."""
	assets = list(assets or [])
	n = len(assets)
	out = []
	if n == 0:
		return ["A story posted by the system needs at least one video frame; this one has none."]
	if n > STORY_AUTO_MAX_FRAMES:
		out.append(f"A story posted by the system carries at most {STORY_AUTO_MAX_FRAMES} frames; this one has {n}.")
	all_video = all(str(a.get("media_type") or "").upper() == "VIDEO" for a in assets)
	for i, a in enumerate(assets, 1):
		tag = f"Frame {i}: " if n > 1 else ""
		is_video = str(a.get("media_type") or "").upper() == "VIDEO"
		if not all_video:
			if not is_video:
				out.append(f"{tag}The system posts stories of videos only; a story with a photo is posted by hand.")
			continue
		if frame_needs_bake(a.get("media_type"), a.get("overlay_text")):
			if a.get("bake_current") and a.get("baked"):
				out += _clip_problems(a["baked"], tag, True)
			else:
				what = "a photo" if not is_video else "a typed line"
				out.append(f"{tag}{BAKE_WAIT}: this frame has {what}, so it is rendered into a clip first.")
			if is_video and not a.get("bake_current"):
				out += _clip_problems(a, tag, False)
			continue
		out += _clip_problems(a, tag, True)
	if already_posted is True:
		out.append("This file was already posted as a story; the same file is never posted twice.")
	elif already_posted:
		for i in sorted(set(already_posted)):
			tag = f"Frame {i}: " if n > 1 else ""
			out.append(f"{tag}This file was already posted as a story; the same file is never posted twice.")
	return out


def _clip_problems(a, tag, check_shape) -> list[str]:
	out = []
	w, h = float(a.get("width") or 0), float(a.get("height") or 0)
	if check_shape:
		if not (w and h):
			out.append(f"{tag}The story file's size is unknown, so 9:16 cannot be confirmed.")
		elif abs(w / h - STORY_RATIO) > STORY_RATIO_TOL:
			out.append(f"{tag}The story is {int(w)}x{int(h)}, not 9:16.")
	d = float(a.get("duration_s") or 0)
	if not d:
		out.append(f"{tag}The story's length is unknown, so 60 s or less cannot be confirmed.")
	elif d > STORY_MAX_SECONDS:
		out.append(f"{tag}The story is {d:.0f} s; the limit is {STORY_MAX_SECONDS:.0f} s.")
	return out


def tiktok_part_wanted(channel, claimed_by_other_post: bool) -> int:
	"""The TikTok part of an Instagram post: 1 on the first post of a piece, 0 when another live post of the same piece
	already carries it (a trial that graduates to the feed does not post to TikTok twice), 0 for a story."""
	if channel not in IG_TIKTOK_CHANNELS:
		return 0
	return 0 if claimed_by_other_post else 1


def tiktok_status_for(channel, wanted, current) -> str:
	"""``tiktok_status`` set at save: a static or carousel with the TikTok part starts By hand (``tiktok_photo`` sends the
	draft ahead of the slot and sets Draft sent, or leaves it By hand with the reason); nothing wanted clears a by-hand
	mark; Sent, Draft sent and Failed are the publisher's and stay."""
	if wanted and channel in TIKTOK_PHOTO_CHANNELS and not current:
		return "By hand"
	if not wanted and current == "By hand":
		return ""
	return current or ""


def platform_status(row) -> dict:
	"""``{platform: posted | by hand | failed | planned}`` for the platforms a post goes to (one item, both platforms).
	Instagram: from the post state; TikTok: from ``tiktok_status``, else from the post state."""
	out = {}
	status = row.get("status")
	if row.get("post_to_instagram"):
		out["Instagram"] = "posted" if status == "Published" else "failed" if status == "Failed" else "planned"
	if row.get("post_to_facebook") == 1:
		out["Facebook"] = "posted" if row.get("fb_post_id") else "planned"
	if row.get("post_to_tiktok"):
		t = row.get("tiktok_status") or ""
		if t == "Sent":
			out["TikTok"] = "posted"
		elif t == "Failed":
			out["TikTok"] = "failed"
		elif t == "Draft sent":
			out["TikTok"] = "by hand"  # in his TikTok drafts; he adds a sound and posts
		elif t == "By hand":
			out["TikTok"] = "posted" if row.get("tiktok_publish_id") else "by hand"
		elif row.get("tiktok_publish_id"):
			out["TikTok"] = "posted"
		else:
			out["TikTok"] = "failed" if status == "Failed" and not row.get("post_to_instagram") else "planned"
	return out


def platforms(row) -> list[str]:
	return list(platform_status(row))


TIKTOK_DONE = ("Sent", "Draft sent")


def tiktok_now_refusal(row) -> tuple[str, str] | None:
	"""``(code, plain reason)`` when the TikTok part of a post cannot be sent on its own now, else None. Open only for a post
	that is Published, goes to TikTok, has no ``tiktok_publish_id`` and whose ``tiktok_status`` is not Sent or Draft sent
	(planned, missed past the grace, Failed or By hand). The files are the sender's check (``tiktok_now``)."""
	if row.get("status") != "Published":
		return "not_published", "This post has not gone out on Instagram yet. Its TikTok part goes with it at its slot."
	if not row.get("post_to_tiktok"):
		return "not_tiktok", "This post does not go to TikTok."
	if row.get("tiktok_publish_id") or (row.get("tiktok_status") or "") in TIKTOK_DONE:
		return "already", "TikTok already has this post."
	return None


def platforms_line(platform_list, line) -> str:
	"""The after-approve sentence, "After you approve, it goes out on Instagram and TikTok." ``line`` is ``words.line``
	(a callable taking a key and keyword values), so the sentence follows the caller's language."""
	names = [p for p in platform_list or ()]
	if not names:
		return ""
	return line("approve.goes_to", platforms=line("approve.and").join(names))


# ------------------------------------------------------------------ folding the old TikTok twins

OPEN_TWIN_STATES = ("Draft", "Checked", "Scheduled", "Failed")  # a twin not yet published, running or closed
FOLD_TARGET_STATES = ("Draft", "Checked", "Scheduled", "Failed")  # an Instagram post that has not gone out yet


def plan_folds(posts) -> tuple[list[tuple[str, str]], list[str]]:
	"""Fold each separate TikTok post (Studio channel TikTok) that has not gone out into the Instagram post of the same
	piece (``studio_piece``) that has not gone out either: the earliest slot wins. ``posts``: dicts with ``name``,
	``studio_piece``, ``studio_channel``, ``status``, ``slot_time``. Returns ``([(twin, target)], [twins left as they are])``;
	a twin with no Instagram post to join (none, or only published or cancelled ones) stays."""
	targets: dict = {}
	for p in sorted((p for p in posts or () if p.get("studio_channel") in IG_TIKTOK_CHANNELS), key=lambda p: str(p.get("slot_time"))):
		if p.get("studio_piece") and p.get("status") in FOLD_TARGET_STATES:
			targets.setdefault(p["studio_piece"], p["name"])
	folds, left = [], []
	for p in posts or ():
		if p.get("studio_channel") != "TikTok" or p.get("status") not in OPEN_TWIN_STATES:
			continue
		target = targets.get(p.get("studio_piece"))
		if target:
			folds.append((p["name"], target))
		else:
			left.append(p["name"])
	return folds, left


def _slot_key(value) -> str:
	"""A slot as ``YYYY-MM-DD HH:MM:SS`` text, whether it is a datetime or a string, so slots compare in order."""
	return str(value or "")[:19].replace("T", " ")


def _tiktok_done(p) -> bool:
	"""This post went to TikTok already (sent, a publish id, or a Published TikTok post: the old ledger sets the id)."""
	return bool(p.get("tiktok_publish_id") or p.get("tiktok_status") == "Sent" or (p.get("status") == "Published" and p.get("post_to_tiktok")))


def _gone_out(p) -> bool:
	return bool(p.get("status") in ("Published", "Publishing", "Cancelled") or p.get("ig_media_id") or p.get("posted_how"))


def plan_tiktok_backfill(posts, now) -> list[tuple[str, str]]:
	"""The TikTok part for posts that exist already (the old Studio import, which set ``post_to_tiktok`` 0 on every
	Instagram channel): the same rule as ``tiktok_part_wanted`` (Instagram channel except a story; once per piece).

	``posts``: dicts with ``name``, ``studio_piece``, ``studio_channel``, ``status``, ``slot_time``, ``post_to_tiktok``,
	``tiktok_status``, ``tiktok_publish_id``, ``ig_media_id``, ``posted_how``. ``now``: naive Cairo time. Returns
	``[(post name, tiktok_status)]`` for each post that gets the part: the FIRST Instagram post (earliest slot) of a piece,
	when it has not gone out, its slot is in the future, and no post of the piece carries or did the TikTok part. A static
	or carousel takes the by-hand mark of ``tiktok_status_for``. Idempotent: a post that has the part is not returned."""
	now_key = _slot_key(now)
	by_piece: dict = {}
	for p in posts or ():
		if p.get("studio_piece") and p.get("status") != "Cancelled" and p.get("studio_channel") in IG_TIKTOK_CHANNELS:
			by_piece.setdefault(p["studio_piece"], []).append(p)
	taken = {p.get("studio_piece") for p in posts or () if p.get("studio_piece") and p.get("status") != "Cancelled" and (p.get("post_to_tiktok") or _tiktok_done(p))}
	out = []
	for piece, group in by_piece.items():
		if piece in taken or any(_tiktok_done(p) for p in group):
			continue
		first = min(group, key=lambda p: (_slot_key(p.get("slot_time")), str(p.get("name"))))
		if _gone_out(first) or not first.get("slot_time") or _slot_key(first["slot_time"]) <= now_key:
			continue
		wanted = tiktok_part_wanted(first["studio_channel"], False)
		if wanted:
			out.append((first["name"], tiktok_status_for(first["studio_channel"], wanted, first.get("tiktok_status"))))
	return out


def plan_feed_tiktok(posts) -> list[tuple[str, str]]:
	"""Every feed post goes everywhere (API_CONTRACT 1.12): the posts of a feed channel (``FEED_CHANNELS``) that have not
	gone out and are not cancelled get the TikTok part, once per piece. Unlike ``plan_tiktok_backfill`` the slot may be in
	the past (a missed post is still planned) and the post need not be the piece's first Instagram post.

	``posts``: dicts with ``name``, ``studio_piece``, ``studio_channel``, ``status``, ``slot_time``, ``post_to_tiktok``,
	``tiktok_status``, ``tiktok_publish_id``. A piece whose other live post already carries the part, or whose TikTok part went
	out, is left alone (one TikTok per piece). A post with no piece has nothing to share the part with. Returns
	``[(post name, tiktok_status)]``; idempotent: a post that has the part is not returned. ``post_to_tiktok`` is not in the
	content hash, so no approval changes."""
	taken = {
		p.get("studio_piece")
		for p in posts or ()
		if p.get("studio_piece") and p.get("status") != "Cancelled" and (p.get("post_to_tiktok") or _tiktok_done(p))
	}
	todo: dict = {}
	out = []
	for p in sorted(posts or (), key=lambda p: (_slot_key(p.get("slot_time")), str(p.get("name")))):
		if p.get("studio_channel") not in FEED_CHANNELS or p.get("status") in ("Published", "Publishing", "Cancelled") or p.get("post_to_tiktok"):
			continue
		piece = p.get("studio_piece")
		if piece and (piece in taken or piece in todo):
			continue
		if piece:
			todo[piece] = p["name"]
		out.append((p["name"], tiktok_status_for(p["studio_channel"], 1, p.get("tiktok_status"))))
	return out
