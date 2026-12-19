"""Names that must not sit in a piece or version title. ``TRADEMARK_TERMS`` (Lotus, a name Jarz lost the right to use) is
refused on every live write (piece create and update, version add). ``RESTORE_BLOCKED`` is the full list (Lotus and the delayed
launches) and only the restore job uses it; the delayed launches are in production work, so live writes never refuse them.

Pure: no ``frappe`` import.
"""

from __future__ import annotations

import re

TRADEMARK_TERMS = re.compile(r"lotus|لوتس", re.IGNORECASE)  # a name Jarz lost the right to use: refused on every live write
DELAYED_TERMS = re.compile(r"carrot|كاروت|apple\s*pie|hot\s*chocolate\s*cups?|cookie\s*jar", re.IGNORECASE)  # delayed launches: advice only
RESTORE_BLOCKED = re.compile(
	r"lotus|لوتس|carrot|كاروت|apple\s*pie|hot\s*chocolate\s*cups?|cookie\s*jar", re.IGNORECASE
)
BLOCKED_TITLE = RESTORE_BLOCKED  # the restore job's name for it
BLOCKED_WHY = "The title shows Lotus or a delayed launch (Carrot Cheesecake, Apple Pie Crumble, Hot chocolate cups, Cookie Jar)."


def found(text) -> str | None:
	"""The trademark term (Lotus) the text shows, as written, or None. This is what live writes refuse."""
	m = TRADEMARK_TERMS.search(str(text or ""))
	return m.group(0) if m else None


def delayed(text) -> str | None:
	"""The delayed-launch name the text shows, or None. Never refused: the daily check only advises."""
	m = DELAYED_TERMS.search(str(text or ""))
	return m.group(0) if m else None
