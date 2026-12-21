"""Studio Version rules (section 4.4, 4.6, 12.2): naming, immutability, review outcome, current version.

Pure functions plus two small DB helpers (``lock`` and ``refresh_current``) that the controllers and the
later services (comment hook, scheduling) call. The approve / fix endpoints (``approval.py``) are a
later package; they must go through the same ``review_change_errors`` check when they save.
The review outcome can be changed or cleared by the Founder until a Social Post of the version is published.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio.actor import CREATOR, FOUNDER, LEAD, SERVICE, STORY_LEAD, SYSTEM_MANAGER, can_approve, is_founder
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.current_version import (  # noqa: F401  (the rule lives there, pure; re-exported)
	NOT_CURRENT_TAG_PREFIXES,
	PIECE_NOT_CURRENT_TAG_PREFIXES,
	compute_is_current,
)

VERSION = "Studio Version"
KINDS = ("video", "static", "carousel", "story")
REVIEW_OUTCOMES = ("Approved", "Fix")
REVIEW_FIELDS = ("review_outcome", "review_reason", "reviewed_by", "reviewed_at")

# After the lock these may still change (4.4 validations).
LOCK_FREE_FIELDS = ("rating_open", "hidden", "ad_route", "theme", "tags", "team_note", "rate_prompt")

_KIND_OF_FORMAT = {"reel": "video", "trial": "video", "static": "static", "carousel": "carousel", "story": "story"}


# ------------------------------------------------------------------ naming


def version_name(piece: str, version_no: int) -> str:
	return f"{piece}-v{int(version_no)}"


def next_version_no(existing: Iterable[Any]) -> int:
	"""max + 1 over the piece's existing version numbers; 1 for the first."""
	nums = [int(n) for n in existing if n not in (None, "")]
	return (max(nums) if nums else 0) + 1


# ------------------------------------------------------------------ kind against the piece


def kind_errors(piece_format: str | None, kind: str | None, n_media: int, n_frames: int, importing: bool) -> list[str]:
	"""``kind`` must match the piece; carousel needs 2 or more files; story needs frames; only a story
	has frames. The importer is exempt from the counts (156 migrated items have no files)."""
	out: list[str] = []
	want = _KIND_OF_FORMAT.get(piece_format or "")
	if want and kind != want and not importing:  # a piece whose format changed after its versions were made keeps them
		out.append(f"A {piece_format} piece needs a {want} version, not {kind or 'a blank kind'}.")
	if kind != "story" and n_frames:
		out.append("Only a story version has story frames.")
	if kind == "story" and n_media:
		out.append("A story version holds frames, not files.")
	if importing:
		return out
	if kind == "carousel" and n_media < 2:
		out.append("A carousel needs 2 or more files.")
	if kind == "story" and n_frames < 1:
		out.append("A story version needs at least one frame.")
	return out


def file_count_errors(kind: str | None, n_media: int, langs=None) -> list[str]:
	"""A video is one file. A static is one file, or the same static twice: one English and one Arabic file
	(``langs`` exactly en + ar), the shape every bilingual static board has and that posting already reads
	(``post_rules.media_for_lang`` sends the post's own language)."""
	if kind == "video" and n_media != 1:
		return ["A video version is one file."]
	if kind == "static" and n_media != 1:
		marked = sorted((x or "").strip().lower() for x in (langs or ()))
		if not (n_media == 2 and marked == ["ar", "en"]):
			return ["A static version is one file, or two: the same static in English and in Arabic (langs en and ar)."]
	return []


def scope_errors(roles: Iterable[str], piece_format: str | None) -> list[str]:
	"""Story Lead may write versions of story pieces only (4.4 permissions). Holding any broader
	content role lifts the limit."""
	have = set(roles or ())
	if STORY_LEAD not in have:
		return []
	if have & {FOUNDER, LEAD, CREATOR, SERVICE, SYSTEM_MANAGER}:
		return []
	if piece_format != "story":
		return ["The Story Lead can only change versions of story pieces."]
	return []


# ------------------------------------------------------------------ immutability


def is_locked(locked: Any, review_outcome: str | None, rating_n: Any = 0, rating_rows: int = 0) -> bool:
	"""Locked once rated, commented, decided or posted. The flag is the record; a rating or a review
	outcome counts even if the flag was somehow missed."""
	return bool(locked) or not blank(review_outcome) or int(rating_n or 0) > 0 or int(rating_rows or 0) > 0


def _media_key(rows: Iterable[Mapping[str, Any]]) -> list[tuple]:
	return [(r.get("media"), r.get("lang") or "") for r in rows or []]


def _frame_key(rows: Iterable[Mapping[str, Any]]) -> list[Any]:
	return [r.get("asset") for r in rows or []]


def locked_change_errors(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
	"""Compare a locked version before and after a save. Only ``LOCK_FREE_FIELDS`` and the posting
	record of a frame (status, reason, set_by, set_at) may change. A change of files is a new version."""
	out: list[str] = []
	if before.get("piece") != after.get("piece"):
		out.append("A version cannot move to another piece.")
	if int(before.get("version_no") or 0) != int(after.get("version_no") or 0):
		out.append("The version number cannot change.")
	if before.get("kind") != after.get("kind"):
		out.append("The kind of a version cannot change once it is rated or decided. Make a new version.")
	if _media_key(before.get("media")) != _media_key(after.get("media")):
		out.append("The files of a rated or decided version cannot change. Make a new version.")
	if _frame_key(before.get("frames")) != _frame_key(after.get("frames")):
		out.append("The frames of a rated or decided version cannot change (order or members). Make a new version.")
	if before.get("locked") and not after.get("locked"):
		out.append("A locked version cannot be unlocked.")
	return out


def immutable_always_errors(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
	"""``piece`` and ``version_no`` never change, locked or not (4.4)."""
	out: list[str] = []
	if before.get("piece") != after.get("piece"):
		out.append("A version cannot move to another piece.")
	if int(before.get("version_no") or 0) != int(after.get("version_no") or 0):
		out.append("The version number cannot change.")
	return out


def delete_errors(locked: Any, review_outcome: str | None, rating_rows: int) -> list[str]:
	"""A rated version is never deleted; Founder deletes only when ``locked = 0`` (4.4)."""
	out: list[str] = []
	if int(rating_rows or 0) > 0:
		out.append("A version with ratings cannot be deleted.")
	if locked or not blank(review_outcome):
		out.append("A locked version cannot be deleted.")
	return out


# ------------------------------------------------------------------ review outcome (4.6, 12.2)


def review_change_errors(
	before: Mapping[str, Any] | None,
	after: Mapping[str, Any],
	roles: Iterable[str],
	published: bool = False,
	importing: bool = False,
	piece_format: str | None = None,
) -> list[str]:
	"""The permission check, in code, for the [L1] review fields. The Marketing Lead may change them on a static
	(``actor.can_approve``, 21 Dec 2026); ``piece_format`` None asks for the founder.

	Anyone may save a version without touching them. If ``review_outcome``, ``review_reason``,
	``reviewed_by`` or ``reviewed_at`` differ from what was stored, the caller must hold Studio Founder
	(or System Manager); Studio Service and Uploader never do by their own role. The Founder may set,
	change (Approved to Fix and back) or clear the outcome at any time until a Social Post of this version
	is published (``published``); after that it is locked for everyone. Fix needs a reason.
	"""
	b = before or {}
	changed = [f for f in REVIEW_FIELDS if _norm(b.get(f)) != _norm(after.get(f))]
	out: list[str] = []
	if importing:
		# who decided, the reason a version was sent back and the published lock are not asked of history;
		# only a value that is not an outcome is refused.
		outcome = after.get("review_outcome") or ""
		return [f"{outcome} is not a review outcome."] if outcome and outcome not in REVIEW_OUTCOMES else []
	if changed and not can_approve(roles, piece_format):
		out.append("Only the Founder can approve a version or send it back.")
		return out
	if changed and published:
		out.append("This version is already published, so its review outcome is locked.")
	outcome = after.get("review_outcome") or ""
	if outcome and outcome not in REVIEW_OUTCOMES:
		out.append(f"{outcome} is not a review outcome.")
	if outcome == "Fix" and blank(after.get("review_reason")):
		out.append("Say why the version is sent back.")
	if not outcome and (not blank(after.get("review_reason"))):
		out.append("A review reason needs a review outcome.")
	return out


def awaiting_review(piece_stage: str | None, is_current: Any, review_outcome: str | None) -> bool:
	"""Waiting for the Founder: the current version of a piece that is In review and has no outcome yet.

	Derived, never stored: there is no approval_state field (12.2).
	"""
	return piece_stage == "In review" and bool(is_current) and blank(review_outcome)


def review_normalise(outcome: str | None, reason: str | None) -> tuple[str, str]:
	"""Approved or blank carries no reason: it is cleared. Fix keeps the reason it was given."""
	outcome = "" if blank(outcome) else outcome
	return outcome, (reason or "") if outcome == "Fix" else ""


def review_changed(before: Mapping[str, Any] | None, outcome: str | None, reason: str | None) -> bool:
	b = before or {}
	return _norm(b.get("review_outcome")) != _norm(outcome) or _norm(b.get("review_reason")) != _norm(reason)


def review_stamp(outcome: str | None, user: str, when: Any) -> tuple[Any, Any]:
	"""(reviewed_by, reviewed_at) after a change: the caller and the moment; both empty when cleared."""
	return (None, None) if blank(outcome) else (user, when)


def _norm(v: Any) -> Any:
	return None if blank(v) else v


# ------------------------------------------------------------------ current version (section 10)


# ------------------------------------------------------------------ DB helpers


def is_published(version: str | None) -> bool:
	"""True once a Social Post of this version has been published (the review outcome locks then)."""
	if not version:
		return False
	return bool(frappe.db.exists("Social Post", {"studio_version": version, "status": "Published"}))


def lock(version: str) -> None:
	"""Set ``locked = 1`` (first rating, first comment, review outcome, scheduled post). Idempotent."""
	if frappe.db.get_value(VERSION, version, "locked"):
		return
	frappe.db.set_value(VERSION, version, "locked", 1, update_modified=False)


def refresh_current(piece: str) -> str | None:
	"""Recompute ``is_current`` on every version of ``piece`` and ``Studio Piece.current_version``.

	A new version n+1 makes the previous one superseded (is_current = 0). ``derive.py`` (later) may take
	this over; the rule is ``compute_is_current``.
	"""
	rows = frappe.get_all(
		VERSION, filters={"piece": piece}, fields=["name", "version_no", "hidden", "tags", "creation"]
	)
	current = compute_is_current(rows, piece_owned=True)
	for r in rows:
		frappe.db.set_value(VERSION, r["name"], "is_current", int(r["name"] == current), update_modified=False)
	frappe.db.set_value("Studio Piece", piece, "current_version", current, update_modified=False)
	return current
