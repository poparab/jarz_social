"""The per-object ``actions`` list (API_CONTRACT 1.5): what THIS person may do with it now.

    actions_for("Flavour", roles, row) -> ["edit"]

``kind`` is the object kind used in section 1.5 (``"Rule"``, ``"Flavour"``, ``"Moment"``, ``"Person"``, later
``"Piece"``, ``"Version"``, ...). A builder is ``(roles, obj) -> list[str]``: ``roles`` are the caller's Frappe
role names, ``obj`` the row or doc (for state such as stage or status). Each group registers its builders
with ``@register("Kind")`` in its own ``wire/<group>.py`` (or here); an unknown kind answers an empty list
(the button stays hidden, never shown disabled).
"""

from __future__ import annotations

from collections.abc import Callable

from jarz_social.services.studio import actor, post_rules

_BUILDERS: dict[str, Callable] = {}


def register(kind: str):
	def deco(fn):
		_BUILDERS[kind] = fn
		return fn

	return deco


def actions_for(kind: str, roles, obj=None) -> list[str]:
	builder = _BUILDERS.get(kind)
	return list(builder(set(roles or ()), obj if obj is not None else {})) if builder else []


@register("Rule")
def _rule(roles, obj):
	return ["set"] if actor.is_founder(roles) else []


@register("Flavour")
def _flavour(roles, obj):
	return ["edit"] if actor.is_founder(roles) else []


@register("Person")
def _person(roles, obj):
	return ["edit"] if actor.is_founder(roles) else []


@register("Moment")
def _moment(roles, obj):
	return ["edit", "move"] if actor.can_review(roles) else []


# ---- content group: Piece, Version, Post ---------------------------------------------------------------------
# ``obj`` is the stored row plus a few facts the builders cannot read themselves (set by the service that
# serializes; every key starts with an underscore):
#   Piece:   _mine (the caller owns the piece), _allowed (``lifecycle.allowed_moves`` for the caller)
#   Version: _piece_stage, _can_approve / _can_fix / _can_clear (the review state, from ``approval``), _mine
#   Post:    _piece_format, _piece_stage, _version_outcome (the version's review outcome)

_ADD_VERSION_STAGES = ("To shoot", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read")
MOVE_CALLERS = (actor.FOUNDER, actor.LEAD, actor.CREATOR, actor.SYSTEM_MANAGER)  # who may call ``pieces.move``
PLANNED = ("Draft", "Checked", "Scheduled", "Failed")


def _has(roles, *names) -> bool:
	return bool(set(roles) & set(names))


def _lead_up(roles) -> bool:
	return actor.can_review(roles)


@register("Piece")
def _piece(roles, obj):
	"""``edit``, ``assign`` and ``add_version`` follow the role and the stage here; ``move``, ``park`` and
	``unpark`` are what ``lifecycle.allowed_moves`` says for this caller (the service passes it as ``_allowed``)."""
	stage = obj.get("stage")
	if stage == "Rejected":  # terminal: only the founder can bring it back (API_CONTRACT 1.13)
		return ["unreject"] if actor.is_founder(roles) else []
	fmt = obj.get("format")
	mine = bool(obj.get("_mine"))
	lead = _lead_up(roles)
	creator = _has(roles, actor.CREATOR) and mine
	allowed = {a.get("action") for a in obj.get("_allowed") or ()}
	if not _has(roles, *MOVE_CALLERS):
		allowed.discard("move")  # ``pieces.move`` is F, L and C only: the Story Lead and the bot cannot call it
	out = []
	if lead or creator:
		out.append("edit")
	if lead:
		out.append("assign")
	if "move" in allowed:
		out.append("move")
	for action in ("unpark", "park"):
		if action in allowed:
			out.append(action)
	adder = lead or creator or (_has(roles, actor.STORY_LEAD) and fmt == "story")
	if adder and stage in _ADD_VERSION_STAGES:
		out.append("add_version")
	if lead and not obj.get("archived"):
		out.append("reject")
	return out


@register("Version")
def _version(roles, obj):
	"""``approve``, ``fix`` and ``clear_review`` are the review state the service worked out with the approval
	functions (``_can_approve``, ``_can_fix``, ``_can_clear``); the rest follows the role."""
	out = []
	if obj.get("_can_approve"):
		out.append("approve")
	if obj.get("_can_fix"):
		out.append("fix")
	if obj.get("_can_clear"):
		out.append("clear_review")
	stage = obj.get("_piece_stage")
	current = bool(obj.get("is_current"))
	people = _has(roles, actor.FOUNDER, actor.LEAD, actor.CREATOR, actor.STORY_LEAD, actor.SYSTEM_MANAGER)
	if people and current and obj.get("rating_open") and stage not in ("Idea", "Script"):
		out.append("rate")
	if people:
		out.append("comment")
	if _lead_up(roles):
		out.append("edit_meta")
	return out


@register("Post")
def _post(roles, obj):
	status = obj.get("status")
	channel = obj.get("studio_channel") or obj.get("channel")
	story = channel == "Story"
	lead = _lead_up(roles)
	story_lead = _has(roles, actor.STORY_LEAD) and story
	out = []
	if lead:
		out.append("edit")
	if lead and status in PLANNED:
		out.append("move")
	if (lead or story_lead) and status in PLANNED:
		out.append("wont_post")
	by_hand = (obj.get("posting_mode") or "") == "By hand"
	if (lead or story_lead) and by_hand and status in ("Checked", "Scheduled"):
		out.append("mark_posted")
	if lead and status == "Failed":
		out.append("retry")
	if actor.is_founder(roles) and status == "Cancelled":
		out.append("reopen")
	if actor.is_founder(roles) and post_rules.tiktok_now_refusal(obj) is None:  # Instagram is out, the TikTok part is not
		out.append("send_tiktok_now")
	if lead and status != "Published":
		out.append("set_caption")
	if (lead or story_lead) and story and by_hand and status not in ("Published", "Cancelled"):
		out.append("frame_set")
	return out


# ---- paid group: Round, Ad, QueueItem, Signal (the Lead runs paid; the Founder reads results, contract 1.8) -------

PAID_SRC = ("jobs-paid", "jobs-paid-budget", "jobs-ads-match")  # signals that ask for a paid action


def _runs_paid(roles) -> bool:
	return actor.LEAD in roles


@register("Round")
def _round(roles, obj):
	return ["edit"] if _runs_paid(roles) else []


@register("Ad")
def _ad(roles, obj):
	if not _runs_paid(roles):
		return []
	return ["set_state", "queue_remove"] if obj.get("state") == "Queued" else ["set_state"]


@register("QueueItem")
def _queue_item(roles, obj):
	return ["remove", "move"] if _runs_paid(roles) else []


@register("Signal")
def _signal(roles, obj):
	if obj.get("resolved"):
		return []
	if obj.get("src") in PAID_SRC:
		return ["resolve"] if _runs_paid(roles) else []
	return ["resolve"] if actor.can_review(roles) else []
