"""Every sentence the Studio server composes for a person, in that person's language (English or Arabic).

    from jarz_social.services.studio import words

    words.line("today.waiting", days=words.count_days(3))   # a Line: English as text, key + params kept
    words.say("today.waiting", "ar", days=words.count_days(3))  # one line in one language

* The tables are ``en.py`` and ``ar.py``: one entry per line key, the same keys and the same ``{parameters}`` in both.
* A line shown to the caller is worded at the edge (``api/studio/_endpoint.py`` calls ``localize``); a notification is
  worded for each RECIPIENT when it is written (``notify.notify``); a digest for its recipient.
* Text a person wrote (titles, captions, notes, questions, names) is never translated: it goes in as a parameter, and
  is wrapped in direction isolates when it runs the other way than the sentence.
* Validation and gate messages (``Problem.message``) are not here: they stay English, the app words them by code.
"""

from __future__ import annotations

from jarz_social.services.studio.words.core import (  # noqa: F401
	DEFAULT_LANG,
	FSI,
	LANGS,
	PDI,
	Line,
	clock,
	count,
	count_ads,
	count_days,
	count_frames,
	count_hours,
	count_items,
	count_minutes,
	count_pieces,
	count_purchases,
	count_tasks,
	count_tries,
	count_versions,
	dm,
	dm_at,
	dow,
	egp,
	isolate,
	joined,
	line,
	localize,
	norm_lang,
	plain,
	plural_category,
	render,
	say,
	term,
	when,
)
from jarz_social.services.studio.words.lang import caller_lang, lang_of_person_key, lang_of_user  # noqa: F401
