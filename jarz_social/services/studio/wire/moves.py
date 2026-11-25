"""``Move`` (API_CONTRACT 2.2): one manual stage move of a piece, with why it is not allowed now.

Pure. The service asks the lifecycle (``allowed_moves`` for what this caller may do, ``move_problems`` for what
stops it now) and hands both here; the app never works out a stage rule.
"""

from __future__ import annotations

from jarz_social.services.studio import lifecycle, words
from jarz_social.services.studio.content import STAGES

SEND_TO_REVIEW = ("To edit", "In review")


def kind_of(frm: str, to: str) -> str:
	return "back" if STAGES.index(to) < STAGES.index(frm) else "forward"


def label_of(frm: str, to: str):
	if (frm, to) == SEND_TO_REVIEW:
		return words.line("move.send")
	return words.line("move.back" if kind_of(frm, to) == "back" else "move.forward", to=words.term("stage", to))


def needs_of(frm: str, to: str, reason_required: bool) -> str:
	"""``MoveNeeds``: the Script to To edit move takes the reason the piece needs no shoot; a move back takes a
	reason. The rule lives in ``lifecycle.move_needs``, which ``lifecycle.move`` enforces."""
	return lifecycle.move_needs(frm, to, reason_required)


def move(frm: str, allowed: dict, problems) -> dict:
	"""``allowed``: one ``lifecycle.allowed_moves`` entry with ``action`` move; ``problems``: ``move_problems``."""
	to = allowed["to"]
	problems = [{"code": p["code"], "message": p["message"]} for p in problems or ()]
	return {
		"to": to,
		"kind": kind_of(frm, to),
		"label": label_of(frm, to),
		"enabled": not problems,
		"problems": problems,
		"needs": needs_of(frm, to, bool(allowed.get("reason_required"))),
	}
