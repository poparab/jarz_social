"""Two facts the founder's approvals list shows on every card (``ApproveCard.needs_hard_yes`` / ``ran_as_trial``).

Pure: the caller passes in the rows it already read.

* ``hard_yes_reason``: a post that needs the founder's own hard yes. A launch piece (``Studio Piece.launch`` is set),
  or a price-or-box post: the caption or title names a price, a box or one of the six live bundles. It is a reading
  of the words, so it errs toward showing the badge; the founder decides.
* ``ran_as_trial``: the piece already has a published trial reel, and the post on this card is not that trial.
"""

from __future__ import annotations

import re

from jarz_social.services.studio import post_rules

LAUNCH = "launch"
PRICE_OR_BOX = "price_or_box"

# The six live bundles (CLAUDE.md catalog) and the plain words for a box.
_BUNDLES = ("signature trio", "gathering box", "indulgence five", "sweet six", "grand eight", "royal feast")
_PRICE = re.compile(
	r"(\d[\d,.]*\s*(egp|le|l\.e\.?|جنيه|ج\.م)\b)|(\b(egp|le)\s*\d)|(جنيه)|(ج\.م)",
	re.IGNORECASE,
)
_BOX = re.compile(r"(\bbox(es)?\b)|(بوكس)|(بوكسات)", re.IGNORECASE)


def hard_yes_reason(piece: dict, caption: str | None, *titles: str | None) -> str | None:
	"""``"launch"``, ``"price_or_box"`` or None. ``piece`` is a Studio Piece row; ``titles`` are the other words
	shown on the card (the piece title, its Arabic title)."""
	if piece.get("launch"):
		return LAUNCH
	text = " ".join(t for t in (caption, piece.get("title"), piece.get("title_ar"), *titles) if t)
	low = text.lower()
	if _PRICE.search(text) or _BOX.search(text) or any(b in low for b in _BUNDLES):
		return PRICE_OR_BOX
	return None


def ran_as_trial(piece_posts: list[dict], card_posts: list[dict]) -> bool:
	"""``piece_posts``: every Social Post row of the piece; ``card_posts``: the card's own dated posts."""
	if any(p.get("studio_channel") in post_rules.TRIAL_CHANNELS for p in card_posts):
		return False
	return any(
		p.get("studio_channel") in post_rules.TRIAL_CHANNELS and p.get("status") == "Published" for p in piece_posts
	)
