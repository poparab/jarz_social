"""Pure rules for Social Post: content hash, approval gate, state-entry checks.

Nothing in this module imports ``frappe``. The controller feeds it plain values and acts on
the answers, so every rule here is unit-tested without a site (see tests/test_social_post.py).
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime

APPROVER_ROLE = "Social Approver"

# States in which the content must still match what the approver signed off on.
APPROVED_STATES = ("Scheduled",)
# States that need persona, situation and valid media.
CHECKED_PLUS = ("Checked", "Scheduled")
# Entering one of these is an approval: approver-only, stamps approved_by/at/hash.
APPROVAL_STATES = ("Scheduled",)
# States where stale approval info is wiped.
CLEAR_APPROVAL_STATES = ("Draft", "Checked")

MAX_ASSETS = 20

# Order matters: it is part of the hash definition (SPEC: content_hash).
HASH_FIELDS = (
	"post_type",
	"caption",
	"first_comment",
	"slot_time",
	"trial_reel",
	"post_to_facebook",
	"post_to_instagram",
	"cover_url",
	"collaborators",
	"user_tags",
	"alt_text",
	"location_id",
	"studio_version",  # DATA_MODEL 5.1: changing the version after approval sends the post back to Draft
	"story_lines",  # not a field: a digest of the typed lines of a story's frames (story_bake.lines_digest)
)
# Hashed only when set, so the hash of every post without a Studio version is byte-for-byte what it
# was before this field existed (approved posts stay approved across the migrate).
OPTIONAL_HASH_FIELDS = frozenset({"studio_version", "story_lines"})
CHECK_FIELDS = frozenset({"trial_reel", "post_to_facebook", "post_to_instagram"})


def _norm(fieldname: str, value) -> str:
	if fieldname in CHECK_FIELDS:
		return "1" if value else "0"
	if value is None:
		return ""
	if isinstance(value, datetime):
		return value.strftime("%Y-%m-%d %H:%M:%S")
	if isinstance(value, date):
		return value.strftime("%Y-%m-%d")
	text = str(value).replace("\r\n", "\n").replace("\r", "\n")
	if fieldname == "slot_time":
		# "2026-10-21 20:00:00.000000" and "2026-10-21 20:00:00" are the same moment.
		text = text.strip()[:19]
	return text


def compute_content_hash(values: dict, asset_urls) -> str:
	"""sha256 over the fields in HASH_FIELDS plus the ordered asset urls.

	``values`` is a dict (or anything with ``.get``); ``asset_urls`` is the list of asset
	urls already in display order.
	"""
	payload = []
	for name in HASH_FIELDS:
		value = _norm(name, values.get(name))
		if name in OPTIONAL_HASH_FIELDS and not value:
			continue
		payload.append([name, value])
	payload.append(["assets", [str(u or "").strip() for u in (asset_urls or [])]])
	raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
	return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_approver(roles, user: str | None = None) -> bool:
	return APPROVER_ROLE in (roles or ()) or user == "Administrator"


def is_approval_entry(old_state: str | None, new_state: str | None) -> bool:
	"""True when this save moves the post INTO an approved state (Schedule / Retry / Approve)."""
	return new_state in APPROVAL_STATES and old_state != new_state


def should_run_preflight(old_state: str | None, new_state: str | None) -> bool:
	return new_state == "Checked" and old_state != "Checked"


def needs_revert(state: str | None, content_hash: str | None, approval_hash: str | None, importing: bool = False) -> bool:
	"""Changed after approval -> back to Draft. Fails closed when no approval hash exists.

	Never while importing: the importer owns the approval of what it loads (it stamps it afterwards, see
	``approval.stamp_imported_posts``), so a re-run that changes a post's content does not send it back to Draft."""
	if importing or state not in APPROVED_STATES:
		return False
	return (not approval_hash) or content_hash != approval_hash


def checked_edit_reverts(
	old_state: str | None, new_state: str | None, old_hash: str | None, new_hash: str | None, from_preflight: bool
) -> bool:
	"""A Checked post whose content changed has stale pre-flight results: back to Draft.

	The pre-flight run itself may rewrite urls (JPEG conversion), so it passes ``from_preflight``.
	"""
	if from_preflight or new_state != "Checked" or old_state != "Checked":
		return False
	return bool(old_hash) and old_hash != new_hash


def over_cap_kept(media_count: int, old_media_count: int | None) -> bool:
	"""The one rule for an old post already over the 20-file cap (the import brought it in): it may be saved, moved or
	closed while the save gives it no more media. A new post, or a save that adds media past the cap, is still refused."""
	return old_media_count is not None and old_media_count > MAX_ASSETS and media_count <= old_media_count


def cap_error(media_count: int, old_media_count: int | None, importing: bool = False) -> str | None:
	"""The 20-file cap, with the import and the over-cap allowance: every cap check calls this."""
	if importing or media_count <= MAX_ASSETS or over_cap_kept(media_count, old_media_count):
		return None
	return f"A post can have at most {MAX_ASSETS} media files (this one has {media_count})."


def asset_count_error(post_type: str | None, media_types, cap: bool = True) -> str | None:
	"""Basic media rules. Full probing (size, codec, ratio) is pre-flight's job. ``cap=False``: the 20-file cap is not
	applied (an old post already over it, saved with no more media)."""
	types = [str(t or "").upper() for t in (media_types or [])]
	n = len(types)
	if cap and n > MAX_ASSETS:
		return f"A post can have at most {MAX_ASSETS} media files (this one has {n})."
	if post_type == "Reel":
		if n != 1 or types[0] != "VIDEO":
			return "A Reel needs exactly 1 video."
	elif post_type == "Image":
		if n != 1 or types[0] != "IMAGE":
			return "An Image post needs exactly 1 image."
	elif post_type == "Carousel":
		if n < 2:
			return "A Carousel needs between 2 and 20 media files."
	elif post_type == "Story":
		if n < 1:
			return "A Story needs 1 to 20 media files."
	return None


def transition_errors(
	*,
	old_state: str | None,
	new_state: str | None,
	roles,
	user: str | None,
	persona: str | None,
	situation: str | None,
	post_type: str | None,
	media_types,
	preflight_ok,
	studio_approved_by: str | None = None,
	importing: bool = False,
	old_media_count: int | None = None,
	media_changed: bool = True,
) -> list[str]:
	"""Everything that must hold for this save to be allowed. Empty list = fine.

	``importing``: history is imported as it happened, so the media rules for new posts (the cap, and the count each post type needs) are not applied.
	"""
	errors: list[str] = []
	media_types = list(media_types or [])

	# Basic media sanity applies in every state once media exists. A post that was already over the cap (an old post
	# the import brought in) can still be moved, edited or closed, as long as the save gives it no more media.
	grandfathered = over_cap_kept(len(media_types), old_media_count)
	too_many = cap_error(len(media_types), old_media_count, importing)
	if too_many:
		errors.append(too_many)
		return errors

	# The Studio service sets studio_approved_by from the version's review outcome (12.3): the
	# Founder's Approve on the version stands in for the Social Approver check.
	if is_approval_entry(old_state, new_state) and not is_approver(roles, user) and not studio_approved_by:
		errors.append("Only a Social Approver can approve or schedule a post.")

	entering = new_state in CHECKED_PLUS and old_state != new_state
	# Persona and situation are asked for when a post ENTERS Checked or Scheduled. A post already there is not stopped
	# by them on every later save (old posts the import brought in have none; a move or edit sends them back to Draft,
	# and the next Approve asks again).
	# A story is never stopped for them (the pre-flight only warns): on 20 Dec 2026 the 124 loaded stories had neither and
	# all stayed Draft, behind this rule and the pre-flight's twin of it (PC-01214).
	if entering and post_type != "Story":
		if not (persona or "").strip():
			errors.append("Persona is required before a post can be Checked.")
		if not (situation or "").strip():
			errors.append("Situation is required before a post can be Checked.")
	# The media-count rule for the post type runs when the post enters Checked or Scheduled, or when a save changes its
	# media or its type; a post already Scheduled is not stopped on a save that touches neither (an old post as the
	# import brought it). Closing a post (Cancelled) is never stopped by it.
	if entering or (new_state in APPROVED_STATES and media_changed):
		media_error = None if importing else asset_count_error(post_type, media_types, cap=not grandfathered)
		if media_error:
			errors.append(media_error)

	if is_approval_entry(old_state, new_state) and not preflight_ok:
		errors.append("Run the pre-flight checks first: a post can only be approved after they pass.")

	return [e for e in errors if e]
