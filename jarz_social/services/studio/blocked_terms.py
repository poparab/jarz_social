"""Names that must never sit in a piece or version title: Lotus (a name Jarz lost the right to use) and the delayed
launches (Carrot Cheesecake, Apple Pie Crumble, Hot chocolate cups, Cookie Jar). One place, used by the restore job and by
the piece and version writes, so a title cannot be created or edited into one of them.

Pure: no ``frappe`` import.
"""

from __future__ import annotations

import re

BLOCKED_TITLE = re.compile(
	r"lotus|لوتس|carrot|كاروت|apple\s*pie|hot\s*chocolate\s*cups?|cookie\s*jar", re.IGNORECASE
)
BLOCKED_WHY = "The title shows Lotus or a delayed launch (Carrot Cheesecake, Apple Pie Crumble, Hot chocolate cups, Cookie Jar)."


def found(text) -> str | None:
	"""The blocked term the text shows (as written in the text), or None."""
	m = BLOCKED_TITLE.search(str(text or ""))
	return m.group(0) if m else None
