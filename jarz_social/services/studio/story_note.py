"""Read the typed lines of a story post out of its note (Abdelrahman, 12 Dec 2026).

A story post's ``note`` lists its frames, one numbered line each, in the posting instructions the team used to follow
by hand::

    Raw frames. Download each one, type the line in Instagram's own text (casual, any colour), add the sticker, post in this order.
    1. Type: «the main line»
    2. Type: «the main line», smaller line: «the small line»  ·  Sticker: poll: yes / no · Missed 2026-12-05; re-slotted 8 Dec.
    3. Customer review screenshot (as it is)

The Instagram API cannot type text or add a sticker, so the system renders the typed line into the clip itself
(``publish/story_bake.py``). A frame line that says ``Type: «...»`` gives ``overlay_text`` (and ``smaller line: «...»``
gives ``overlay_small``); a line that is a screenshot "as it is" has no text; a ``Sticker: ...`` part is dropped (the API
cannot add one) and is only recorded. Lines that are not numbered frame lines (a shot-list remark, a missed-slot trail)
are ignored. Pure: no database.
"""

from __future__ import annotations

import re

LINE = re.compile(r"^\s*(\d{1,2})\.\s+(.*\S)\s*$")
TYPE = re.compile(r"\bType:\s*«([^»]*)»")
SMALL = re.compile(r"smaller line:\s*«([^»]*)»", re.IGNORECASE)
STICKER = re.compile(r"\bSticker:\s*(.*?)(?=\s+·\s|\s*$)")
SCREENSHOT_STICKER = re.compile(r"\bAdd the WhatsApp link sticker on it:\s*(.*?)(?=\s+·\s|\s*$)")


def _clean(text) -> str:
	return " ".join(str(text or "").split())


def parse(note) -> list[dict]:
	"""``[{position, overlay_text, overlay_small, sticker}]`` for every numbered frame line of ``note``, in the order
	written. ``overlay_text`` / ``overlay_small`` are "" when the frame carries no typed line; ``sticker`` is the dropped
	sticker's text ("" when none). The position is the number written on the line (1-based)."""
	out = []
	for raw in str(note or "").replace("\r\n", "\n").split("\n"):
		m = LINE.match(raw)
		if not m:
			continue
		pos, body = int(m.group(1)), m.group(2)
		typed = TYPE.search(body)
		small = SMALL.search(body)
		sticker = STICKER.search(body) or SCREENSHOT_STICKER.search(body)
		out.append(
			{
				"position": pos,
				"overlay_text": _clean(typed.group(1)) if typed else "",
				"overlay_small": _clean(small.group(1)) if typed and small else "",
				"sticker": _clean(sticker.group(1)) if sticker else "",
			}
		)
	return out
