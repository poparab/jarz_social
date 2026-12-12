"""Derived fields of the content group (DATA_MODEL section 10) as pure functions.

No ``frappe`` import and no database: callers pass plain rows (dicts) and get plain answers, so every rule
is unit-tested without a site (tests/studio/test_derived.py). The old rules these replace are in
``scripts/team-review/app/src/sections/library/lib.ts`` (``isReadyForAds``, ``shelfOf``, ``currentVersions``,
``voteStats``, ``waitingForRating``): the rule is ported, the id-prefix tricks are replaced by the real fields
the data model introduced (``kind``, ``piece``, ``tags``, ``legacy_group``, ``ad_route``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from jarz_social.services.studio import words
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.ratings import SCORE_MAX, SCORE_MIN, rating_stats
from jarz_social.services.studio.versions import NOT_CURRENT_TAG_PREFIXES, compute_is_current

# ------------------------------------------------------------------ week

WEEK_STARTS_ON = 5  # Saturday (``date.weekday()``: Monday is 0): the week of "This week" starts on a Saturday


def week_start(day: date | datetime | str | None) -> date:
	"""The Saturday that starts the week ``day`` is in."""
	d = to_date(day)
	if d is None:
		raise ValueError("a day is needed")
	return d - timedelta(days=(d.weekday() - WEEK_STARTS_ON) % 7)


def week_end(day) -> date:
	return week_start(day) + timedelta(days=6)


# ------------------------------------------------------------------ shelf (lib.ts shelfOf)

SHELVES = (
	"Mango", "Customer reviews", "Founder", "Kitchen footage", "Stories", "Aesthetics shoot", "Paid rounds",
	"Carousels", "Fixes and new versions", "Statics", "Other",
)  # fmt: skip

_SHELF_WORDS = (
	("Mango", ("mango",)),
	("Customer reviews", ("review", "ugc review", "testimonial")),
	("Founder", ("founder",)),
	("Kitchen footage", ("kitchen", "savoiardi")),
	("Stories", ("story", "stories")),
	("Aesthetics shoot", ("aesthetics",)),
	("Paid rounds", ("round 2", "round 2b", "test round", "paid")),
	("Carousels", ("carousel",)),
	(
		"Fixes and new versions",
		(
			"fix",
			"re-cut",
			"recut",
			"re-cuts",
			"new version",
			"captions",
			"type standard",
			"variation",
			"swap",
			"remake",
			"real-photo",
			"lotus swap",
		),
	),  # fmt: skip
	("Statics", ("static", "still", "favourites", "best 50", "winner", "jar-shaped")),
)


def shelf_of(batch_name: str | None, batch: str | None) -> str:
	"""The first shelf whose words appear (lower-case) in ``batch_name + " " + batch``; else Other."""
	text = f"{batch_name or ''} {batch or ''}".lower()
	for shelf, shelf_words in _SHELF_WORDS:
		if any(w in text for w in shelf_words):
			return shelf
	return "Other"


# ------------------------------------------------------------------ current version


def tags_of(value: Any) -> list[str]:
	"""One tag per line (Small Text) as a list; a list passes through."""
	if isinstance(value, (list, tuple)):
		return [str(t).strip() for t in value if str(t).strip()]
	return [ln.strip() for ln in str(value or "").splitlines() if ln.strip()]


def is_retired_by_tag(tags: Any) -> bool:
	"""``tags`` start with Withdrawn, Retired or Old version (the old ``currentVersions`` regex)."""
	return any(t.lower().startswith(NOT_CURRENT_TAG_PREFIXES) for t in tags_of(tags))


def current_version_of(rows: Iterable[Mapping[str, Any]]) -> str | None:
	"""Name of the current version of one piece (``versions.compute_is_current``)."""
	return compute_is_current(rows)


def group_key(version: Mapping[str, Any]) -> str:
	"""The group a version's usage is judged by: its piece; a migrated old creative: its ``legacy_group``
	with a trailing ``-916`` ignored."""
	group = version.get("legacy_group")
	if not blank(group):
		g = str(group)
		return g[:-4] if g.endswith("-916") else g
	return str(version.get("piece") or version.get("name") or "")


# ------------------------------------------------------------------ ready for ads (lib.ts isReadyForAds)

NOT_AD_ID_PREFIXES = ("sr-", "sty-", "tpl-", "cal-", "reel-ft-")
NOT_AD_ROUTES = ("feed only", "hold", "off")


def is_used(group: str, used_groups: Iterable[str]) -> bool:
	"""A group is used when a non-cancelled post or a non-archived ad points at any version of it; its
	9:16 sibling (``-916``) counts."""
	used = set(used_groups)
	return group in used or group.removesuffix("-916") in used


def is_ready_for_ads(
	version: Mapping[str, Any], final_verdict: Mapping[str, Any] | None, used_groups: Iterable[str]
) -> bool:
	"""True only when all hold: kind static; the newest final verdict is RUN; open to rate; not hidden; its group
	is not used; ``ad_route`` is not feed only, hold or off; the legacy id is not a story, template, calendar or
	founder item; the tags do not hold ``review-screenshot``; the shelf is not Customer reviews."""
	if version.get("kind") != "static":
		return False
	if not final_verdict or final_verdict.get("verdict") != "RUN":
		return False
	if not version.get("rating_open") or version.get("hidden"):
		return False
	if is_used(group_key(version), used_groups):
		return False
	if (version.get("ad_route") or "") in NOT_AD_ROUTES:
		return False
	if str(version.get("legacy_id") or "").lower().startswith(NOT_AD_ID_PREFIXES):
		return False
	if "review-screenshot" in tags_of(version.get("tags")):
		return False
	return (
		shelf_of(version.get("batch_name") or version.get("batch"), version.get("batch"))
		!= "Customer reviews"
	)


# ------------------------------------------------------------------ rating stats (lib.ts voteStats)


def _score_ok(value) -> bool:
	try:
		return SCORE_MIN <= int(value) <= SCORE_MAX
	except (TypeError, ValueError):
		return False


def rating_stats_wire(ratings: Sequence[Mapping[str, Any]], must_rate: Iterable[str]) -> dict:
	"""``RatingStats`` data: n, avg and sd (2 decimals), the distribution of 1..5, how many ratings carry a
	comment, and ``waiting``: the keys (in the order given) of the people with ``must_rate`` who have not rated.

	``ratings``: rows with ``score``, ``comment`` and ``person`` (the person key).
	"""
	good = [r for r in ratings if _score_ok(r.get("score"))]
	stats = rating_stats([r.get("score") for r in good])
	rated = {r.get("person") for r in good}
	return {
		"n": stats["n"],
		"avg": round(stats["avg"], 2),
		"sd": round(stats["sd"], 2),
		"distribution": stats["dist"],
		"with_comment": sum(1 for r in good if not blank(r.get("comment"))),
		"waiting": [k for k in must_rate if k not in rated],
	}


# ------------------------------------------------------------------ Rate queue (lib.ts openToRate, waitingForRating)

NOT_RATEABLE_STAGES = ("Idea", "Script")
ASSET_KINDS_OUT_OF_ALL = ("Kitchen shot", "Template")


def is_rateable_version(version: Mapping[str, Any], piece_stage: str | None) -> bool:
	"""Current, not hidden, open to rate, and the piece is past Script."""
	return bool(
		version.get("is_current")
		and version.get("rating_open")
		and not version.get("hidden")
		and piece_stage not in NOT_RATEABLE_STAGES
	)


def is_rateable_asset(asset: Mapping[str, Any], kind_filter: str = "all") -> bool:
	"""Open to rate and not hidden; with the list set to all, not a Kitchen shot or Template."""
	if not asset.get("rating_open") or asset.get("hidden") or asset.get("archived"):
		return False
	return not (kind_filter == "all" and asset.get("kind") in ASSET_KINDS_OUT_OF_ALL)


def waiting_for_rating(rateable: Iterable[str], rated_by_me: Iterable[str]) -> list[str]:
	"""The names (in order) that the person has not rated."""
	mine = set(rated_by_me)
	return [n for n in rateable if n not in mine]


def library_kind(kind: str | None, n_files: int = 0) -> str:
	"""Library kind of a Version or Asset (``lib.ts kindOf``): Template to template, Story frame / Story photo to
	story, Kitchen shot to kitchen, video to reel, carousel or more than one file to carousel, else static."""
	if kind == "Template":
		return "template"
	if kind in ("Story frame", "Story photo", "story"):
		return "story"
	if kind == "Kitchen shot":
		return "kitchen"
	if kind in ("video", "Clip"):
		return "reel"
	if kind == "carousel" or n_files > 1:
		return "carousel"
	return "static"


# ------------------------------------------------------------------ picture of a piece


def picture_media(
	current_version_files: Sequence[str] | None, references: Sequence[Mapping[str, Any]] = ()
) -> str | None:
	"""Media name for a piece's picture: the first file of its current version; else the best real reference
	linked to the piece or its shots (grade strong first, then weak, then oldest link). ``references``: rows with
	``media``, ``grade`` and ``creation``."""
	if current_version_files:
		return current_version_files[0]
	rank = {"strong": 0, "weak": 1}
	usable = [r for r in references if r.get("media") and r.get("grade") in rank]
	if not usable:
		return None
	usable.sort(key=lambda r: (rank[r["grade"]], str(r.get("creation") or "")))
	return usable[0]["media"]


# ------------------------------------------------------------------ blocked: waits on whom (checks.py slot_lines)

DONE_STAGES = ("Approved", "Scheduled", "Posted", "Read")
SKIPPED_STATUSES = ("Cancelled", "Published")
TRIAL_CHANNELS = ("Trial reel", "Trial reel → feed")
REEL_CHANNELS = ("Feed reel", "Trial reel", "Trial reel → feed", "TikTok")
DEFAULT_LOOKAHEAD_H = 48
URGENT_HOURS = 24

ALI, FOUNDER_KEY, CLAUDE = "ali", "abdelrahman", "claude"


def _hours_until(slot_time, now) -> float | None:
	if slot_time in (None, ""):
		return None
	slot = slot_time if isinstance(slot_time, datetime) else datetime.fromisoformat(str(slot_time))
	return (slot - now).total_seconds() / 3600.0


def first_check_problem(report: str | None) -> str | None:
	"""The first ``Must fix`` line of a stored pre-post report, as a plain sentence (markdown marks removed)."""
	inside = False
	for line in (report or "").splitlines():
		if line.startswith("###"):
			inside = line.lower().startswith("### must fix")
		elif inside and line.startswith("- "):
			return line[2:].replace("**", "").replace("*", "").strip() or None
	return None


def post_blocker(
	post: Mapping[str, Any],
	piece: Mapping[str, Any] | None,
	now: datetime,
	has_video_file: bool = True,
	final_run_ok: bool = True,
	lookahead_h: float = DEFAULT_LOOKAHEAD_H,
) -> dict | None:
	"""Why a planned post will not go out and who holds it back, or None when it is fine or not due yet.

	Only a non-cancelled, unpublished post whose slot is within ``lookahead_h`` hours is looked at. Returns
	``{"waits_on", "reason", "level"}``: ``level`` is ``stop`` inside 24 hours, else ``warn``. A Draft system post of an
	approved piece waits on Claude for its pre-post check (the piece stays Approved until it is Scheduled); the
	reason carries the first problem of the stored report. ``post`` may carry ``posting_mode``, ``preflight_ok`` and
	``preflight_report``. A Failed post has
	nobody to wait on, so ``waits_on`` is None there and the level is ``stop``.
	"""
	if post.get("status") in SKIPPED_STATUSES:
		return None
	hours = _hours_until(post.get("slot_time"), now)
	if hours is None or hours > lookahead_h:
		return None
	level = "stop" if hours <= URGENT_HOURS else "warn"
	if post.get("status") == "Failed":
		return {"waits_on": None, "reason": words.line("blocker.failed"), "level": "stop"}

	def out(who, why):
		return {"waits_on": who, "reason": why, "level": level}

	if not piece:
		return out(ALI, words.line("blocker.no_piece"))
	stage = piece.get("stage")
	if stage not in DONE_STAGES:
		who = FOUNDER_KEY if stage in ("In review", "To shoot") else CLAUDE
		return out(who, words.line("blocker.not_approved", stage=words.term("stage", stage)))
	if post.get("status") == "Draft" and post.get("posting_mode") == "By system":
		# a dated system post that has not passed its pre-post check keeps the piece at Approved: say why
		problem = first_check_problem(post.get("preflight_report")) if not post.get("preflight_ok") else None
		return out(
			CLAUDE,
			words.line("blocker.check_failed", problem=problem.rstrip(".")) if problem else words.line("blocker.check_pending"),
		)
	channel = post.get("channel")
	if channel in REEL_CHANNELS and not has_video_file:
		return out(CLAUDE, words.line("blocker.no_video"))
	if channel in TRIAL_CHANNELS and not final_run_ok:
		return out(CLAUDE, words.line("blocker.needs_run"))
	return None


def piece_blocked(blocker: Mapping[str, Any] | None) -> dict | None:
	"""``Blocked`` from a post blocker; a blocker with nobody to wait on is not a piece block."""
	if not blocker or not blocker.get("waits_on"):
		return None
	return {"waits_on": blocker["waits_on"], "reason": blocker["reason"]}


# ------------------------------------------------------------------ next post


def next_post_of(posts: Iterable[Mapping[str, Any]]) -> str | None:
	"""The post of the piece with the earliest slot that is not Cancelled (Published included)."""
	live = [p for p in posts if p.get("status") != "Cancelled" and p.get("slot_time")]
	if not live:
		return None
	return min(live, key=lambda p: (str(p["slot_time"]), str(p.get("name") or "")))["name"]


# ------------------------------------------------------------------ caption problems (12.4: caption, arabic_first, jarzegypt, format)

import re

_HASHTAG = re.compile(r"#\w+", re.UNICODE)
_EMOJI = re.compile(
	"[\U0001f300-\U0001faff\U00002600-\U000027bf\U0001f000-\U0001f2ff\U0001f900-\U0001f9ff\U00002b00-\U00002bff]"
)
_ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def first_letter(caption: str) -> str | None:
	"""The first letter of a caption, skipping emoji, digits, punctuation and leading hashtags."""
	text = _HASHTAG.sub(" ", str(caption or ""))
	m = _LETTER.search(text)
	return m.group(0) if m else None


def caption_problems(caption: str | None) -> list[dict]:
	"""The caption checks of 12.4 as ``Problem`` dicts: has a caption, starts in Arabic, has #JarzEgypt, at most
	5 hashtags and 2 emoji. An empty list means the caption passes (``caption_ready``)."""
	text = str(caption or "").strip()
	if not text:
		return [{"code": "caption", "message": words.line("cap.none")}]
	out = []
	letter = first_letter(text)
	if not (letter and _ARABIC.match(letter)):
		out.append({"code": "arabic_first", "message": words.line("cap.arabic_first")})
	if "#jarzegypt" not in text.lower():
		out.append({"code": "jarzegypt", "message": words.line("cap.jarzegypt")})
	if len(_HASHTAG.findall(text)) > 5 or len(_EMOJI.findall(text)) > 2:
		out.append({"code": "format", "message": words.line("cap.format")})
	return out


# ------------------------------------------------------------------ restructure C (contract 1.14): lane, waiting for, usage

USE_LANES = {
	"Feed only": "organic", "Trial only": "organic", "Stories only": "organic",
	"Paid only": "paid", "Feed + paid": "both", "Trial + paid": "both",
}  # fmt: skip
WAITING_FOR = ("founder", "creator", "maker", "ali")  # ``ali`` is reserved: no table records his test-batch yes, so it is never set
AD_DECISIONS = ("taken", "refused", "edit_asked")  # contract 1.15: Ali's call on a creative that is ready for ads
OUT_OF_ADS = ("refused", "edit_asked")  # these leave For ads (a new approved version closes edit_asked)


def use_lane(use: str | None) -> str | None:
	"""The lane of a piece, from its use: ``organic``, ``paid`` or ``both``; None while the use is not set.

	Named ``use_lane`` on the wire: ``Piece.lane`` is the old free-text production lane and keeps its meaning."""
	return USE_LANES.get(str(use or "").strip())


def waiting_for(
	piece_stage: str | None, review_outcome: str | None, is_current: Any = True, ad_decision: str | None = None
) -> str | None:
	"""Who a piece (with its current version) or a version waits on, from the stage and the review state, never typed.

	``founder``: the current version of a piece In review with no review outcome (``versions.awaiting_review``).
	``creator``: the piece was sent back (stage To edit and the current version's outcome is Fix: the "sent back" line of
	Today). ``maker`` (contract 1.15): the same state, but Ali asked for the edit (``ad_decision`` is ``edit_asked``).
	Anything else: None. A version that is not the current one waits on nobody."""
	if not is_current:
		return None
	outcome = None if blank(review_outcome) else review_outcome
	if piece_stage == "In review" and outcome is None:
		return "founder"
	if piece_stage == "To edit" and outcome == "Fix":
		return "maker" if ad_decision == "edit_asked" else "creator"
	return None


def piece_is_mine(piece: Mapping[str, Any], key: str | None, creator: bool = False, story: bool = False) -> bool:
	"""A piece that is the person's (the rule of the Today lines): assigned to them; else, for a creator, assigned to the
	creators team; for the story lead, a story. Nobody else owns a piece by team."""
	assignee = piece.get("assignee")
	if assignee:
		return bool(key) and assignee == key
	if creator:
		return piece.get("assignee_team") == "creators"
	if story:
		return piece.get("format") == "story"
	return False


NOT_USED_DAYS = 14  # the Studio rule ``library_not_used_days`` overrides it where rules are read
UNUSED_STAGES = ("Approved",)  # the stage a creative sits in while it has neither a live post nor been posted
APPROVED_STAGES = ("Approved", "Scheduled", "Posted", "Read")  # a piece is approved by its stage, not only by the review stamp
USAGE_KEYS = ("posted", "scheduled", "in_ads", "ran_before", "ready", "not_used")
POSTED_STATUSES = ("Published",)
SCHEDULED_STATUSES = ("Scheduled", "Publishing")  # a Draft or Checked post does not count: it is not approved to go out
FIX_VERDICTS = ("FIX", "DROP", "BLOCKED")  # a final sell verdict that is not RUN: the piece needs a fix before ads


def uses_paid(use: str | None) -> bool:
	"""True when the piece's use says paid: Feed + paid, Trial + paid, Paid only."""
	return "paid" in (use or "").lower()


def is_ready_for_paid(
	*,
	stage: str | None,
	use: str | None,
	verdict: str | None,
	ever_spent: bool = False,
	parked: Any = None,
	ad_decision: str | None = None,
) -> bool:
	"""THE rule of "ready for ads, never used in ads" (``usage_flags.ready`` and ``pieces.paid_view``'s ``ready`` group):
	approved or later (Approved, Scheduled, Posted, Read), use includes paid, the newest final sell verdict is RUN, the piece
	is not parked, Ali did not refuse it or ask for an edit, and no ad of it ever spent (a Rejected piece is never ready:
	Rejected is not an approved stage)."""
	return bool(
		stage in APPROVED_STAGES
		and uses_paid(use)
		and verdict == "RUN"
		and not ever_spent
		and blank(parked)
		and ad_decision not in OUT_OF_ADS
	)


def usage_flags(
	*,
	stage: str | None,
	use: str | None,
	post_statuses: Iterable[str],
	week_spend: float = 0.0,
	period_spend: float = 0.0,
	approved_on: date | datetime | str | None = None,
	today: date | datetime | str | None = None,
	not_used_days: int = NOT_USED_DAYS,
	verdict: str | None = None,
	parked: Any = None,
	ad_decision: str | None = None,
) -> dict:
	"""``{"flags": {posted, scheduled, in_ads, ran_before, ready, not_used}, "unused_since": date | None}`` of one piece.

	* ``posted``: a post of the piece has status Published.
	* ``scheduled``: a post is Scheduled or Publishing (approved and going out). Draft, Checked, Failed and Cancelled do not count.
	* ``in_ads``: a linked ad spent in the last 7 days (the ``in_ads`` group of ``pieces.paid_view``).
	* ``ran_before``: a linked ad spent since 1 Nov and none in the last 7 days (the ``ran_before`` group).
	* ``ready``: ``is_ready_for_paid``: approved or later, paid use, verdict RUN, not parked, not refused, never in an ad.
	  A piece already on the feed is still ready: ready means "for ads and not yet used in ads".
	* ``not_used``: ready, still only Approved (not posted, not scheduled) and approved more than ``not_used_days`` days ago.
	* ``unused_since``: the day it was approved while it is ready and still only Approved; else None.

	A Rejected piece is never ready or not_used. ``approved_on``: the day the current version was approved."""
	statuses = {str(s) for s in post_statuses or ()}
	posted = bool(statuses & set(POSTED_STATUSES))
	scheduled = bool(statuses & set(SCHEDULED_STATUSES))
	in_ads = float(week_spend or 0) > 0
	ran_before = float(period_spend or 0) > 0 and not in_ads
	ready = is_ready_for_paid(
		stage=stage, use=use, verdict=verdict, ever_spent=in_ads or float(period_spend or 0) > 0,
		parked=parked, ad_decision=ad_decision,
	)
	free = ready and stage in UNUSED_STAGES and not (posted or scheduled)
	since = to_date(approved_on)
	now = to_date(today)
	not_used = bool(free and since is not None and now is not None and (now - since).days > int(not_used_days))
	return {
		"flags": {
			"posted": posted, "scheduled": scheduled, "in_ads": in_ads, "ran_before": ran_before,
			"ready": ready, "not_used": not_used,
		},  # fmt: skip
		"unused_since": since if free else None,
	}


RATE_PARK_DAYS = 60  # the Studio rule ``rate_park_days`` overrides it where rules are read


def is_parked_for_rating(created: date | datetime | str | None, today: date | datetime | str | None, days: int = RATE_PARK_DAYS) -> bool:
	"""A rate candidate older than ``days`` days is parked behind the ``parked`` filter (nothing is deleted)."""
	made, now = to_date(created), to_date(today)
	return bool(made and now and (now - made).days > int(days))
