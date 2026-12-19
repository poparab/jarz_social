"""The engine behind ``words``: lines, plurals, isolates, the person's language.

A server-worded sentence is a ``Line``: a ``str`` whose value is the English sentence (so everything that compares,
stores or serves it as text keeps working unchanged) that also remembers its ``key`` and ``params``. At the edge (an
endpoint answer, a notification written for one recipient) ``render`` words it again in the reader's language.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

LANGS = ("en", "ar")
DEFAULT_LANG = "en"  # a person with no language set, the bot and any unknown value read English (the one place)

FSI, PDI = "⁨", "⁩"  # first-strong isolate, pop directional isolate

_RTL = re.compile(r"[֐-ࣿיִ-﷿ﹰ-﻿]")
_LTR = re.compile(r"[A-Za-zÀ-ÖØ-öø-ɏ]")  # Latin letters, not × or ÷

# Families of keys built at run time (``term("stage", x)``, ``dow(d)``): the unused-key test skips them.
DYNAMIC_PREFIXES = ("stage.", "fmt.", "adstate.", "pstatus.", "sstatus.", "scstatus.", "wd.", "wdf.", "mon.", "work.", "hlabel.", "team.", "metric.", "n.", "fam.", "fstatus.", "gate.auto.", "pstate.", "chk.label_", "tiktok.why.", "job.", "reqfield.")

_TABLES: dict[str, dict] = {}


def table(lang: str) -> dict:
	if lang not in _TABLES:
		if lang == "ar":
			from jarz_social.services.studio.words import ar as mod
		else:
			from jarz_social.services.studio.words import en as mod
		_TABLES[lang] = mod.TEXT
	return _TABLES[lang]


def norm_lang(value) -> str:
	value = str(value or "").strip().lower()
	return value if value in LANGS else DEFAULT_LANG


# ---- plurals ------------------------------------------------------------------------------------


def plural_category(n, lang: str) -> str:
	"""``one``/``other`` in English; ``one``, ``two``, ``few`` (3 to 10) and ``many`` (0 and 11 up) in Arabic."""
	n = abs(int(n))
	if lang == "ar":
		if n == 1:
			return "one"
		if n == 2:
			return "two"
		if 3 <= n <= 10:
			return "few"
		return "many"
	return "one" if n == 1 else "other"


# ---- direction ----------------------------------------------------------------------------------


_ISOLATED = re.compile(f"{FSI}.*?{PDI}", re.S)


def isolate(text: str, lang: str, whole_only: bool = False) -> str:
	"""Wrap text whose letters run the other way than the sentence it goes into, so its punctuation cannot jump.
	What is already inside isolates (text a person wrote, put in by an inner line) is not looked at again.
	``whole_only``: wrap only text with no letter of the sentence's own direction (our own composed lines, which
	already isolate what they insert), so an Arabic line with one English word in it is left alone."""
	if not text:
		return text
	bare = _ISOLATED.sub("", text)
	other, own = (_LTR, _RTL) if lang == "ar" else (_RTL, _LTR)
	need = other.search(bare) and not (whole_only and own.search(bare))
	return f"{FSI}{text}{PDI}" if need else text


# ---- the Line -----------------------------------------------------------------------------------


class Line(str):
	"""English text that carries its key and parameters (see the module docstring)."""

	key: str
	params: dict
	trim: bool

	def __new__(cls, key: str, params: dict | None = None, trim: bool = False):
		params = dict(params or {})
		obj = str.__new__(cls, _say(key, "en", params, trim))
		obj.key, obj.params, obj.trim = key, params, trim
		return obj

	def __reduce__(self):
		return (Line, (self.key, self.params, self.trim))

	def trimmed(self) -> Line:
		"""The same line without its closing full stop (a line that is one part of a longer one)."""
		return Line(self.key, self.params, True)


def line(key: str, **params) -> Line:
	return Line(key, params)


def _param(value, lang: str) -> str:
	if isinstance(value, Line):
		return isolate(render(value, lang), lang, whole_only=True)
	if isinstance(value, bool):
		return str(value)
	if isinstance(value, (int, float)):
		return value  # type: ignore[return-value]
	if isinstance(value, (list, tuple)):
		return "\n".join(f"- {_param(v, lang)}" for v in value)
	if value is None:
		return ""
	return isolate(str(value), lang)


def _say(key: str, lang: str, params: dict, trim: bool = False) -> str:
	if key == "#join":
		sep = params.get("sep", " · ")
		if isinstance(sep, Line):
			sep = render(sep, lang)  # a separator that is a word of the language (", " or "، ")
		out = sep.join(_param(p, lang) for p in params.get("parts") or () if p not in (None, ""))
		return out.rstrip(".") if trim else out
	entry = table(lang).get(key)
	if entry is None:
		entry = table("en").get(key)
	if entry is None:
		if "." in key and key.split(".", 1)[0] + "." in DYNAMIC_PREFIXES:
			return key.split(".", 1)[1]  # a term the tables do not list: its own value
		raise KeyError(f"No words for the line {key!r}.")
	args = {k: _param(v, lang) for k, v in params.items()}
	if isinstance(entry, dict):
		category = plural_category(params.get("n", 0), lang)
		entry = entry.get(category) or entry.get("other") or entry["many"]
	text = entry.format(**args)
	return text.rstrip(".") if trim else text


def say(key: str, lang: str | None = None, **params) -> str:
	"""One line in one language (the sentence, a plain ``str``)."""
	return _say(key, norm_lang(lang), params)


def render(value: Any, lang: str) -> Any:
	"""A ``Line`` in ``lang`` (a plain ``str``); anything else comes back as it is."""
	if isinstance(value, Line):
		return _say(value.key, norm_lang(lang), value.params, value.trim)
	return value


def localize(value: Any, lang: str) -> Any:
	"""Every ``Line`` inside an answer (dicts, lists, tuples) worded in ``lang``; the rest is untouched."""
	if isinstance(value, Line):
		return render(value, lang)
	if isinstance(value, dict):
		return value.__class__((k, localize(v, lang)) for k, v in value.items())
	if isinstance(value, list):
		return [localize(v, lang) for v in value]
	if isinstance(value, tuple) and not hasattr(value, "_fields"):
		return tuple(localize(v, lang) for v in value)
	return value


def plain(value: Any) -> Any:
	"""English, plain ``str`` (what the app gets for a person in English)."""
	return localize(value, "en")


# ---- joined, counted, dated -----------------------------------------------------------------------


def joined(parts, sep: str = " · ") -> Line:
	"""Parts (``Line`` or text) joined by ``sep`` (empty parts left out), each part worded on its own."""
	return Line("#join", {"parts": list(parts), "sep": sep})


def count(noun: str, n) -> Line:
	"""``3 days`` / ``يوم`` / ``يومين`` / ``3 أيام`` / ``12 يوم``: one generic plural over the ``n.<noun>`` tables."""
	return Line(f"n.{noun}", {"n": int(n)})


def count_days(n) -> Line:
	return count("day", n)


def count_hours(n) -> Line:
	return count("hour", n)


def count_minutes(n) -> Line:
	return count("minute", n)


def count_tries(n) -> Line:
	return count("try", n)


def count_pieces(n) -> Line:
	return count("piece", n)


def count_versions(n) -> Line:
	return count("version", n)


def count_tasks(n) -> Line:
	return count("task", n)


def count_purchases(n) -> Line:
	return count("purchase", n)


def count_frames(n) -> Line:
	return count("frame", n)


def count_ads(n) -> Line:
	return count("ad", n)


def count_items(n) -> Line:
	return count("item", n)


def term(kind: str, value) -> Line:
	"""A word from a closed list (stage, format, ad state ...): its translation, or its own value when unlisted."""
	return Line(f"{kind}.{value}")


def dow(day) -> Line:
	"""``Wed 25 Nov`` / ``الأربع 25 نوفمبر`` (Cairo calendar day; weekday and month names by language)."""
	if isinstance(day, datetime):
		day = day.date()
	return Line("date.dow", {"wd": Line(f"wd.{day.weekday()}"), "day": day.day, "mon": Line(f"mon.{day.month}")})


def clock(dt) -> str:
	"""``14:05``: the same digits and colon in both languages."""
	return f"{dt:%H:%M}"


def when(dt: datetime, now: datetime) -> Line:
	"""The time on its own for today, else the day and the time."""
	if dt.date() == now.date():
		return Line("date.at", {"t": clock(dt)})
	return Line("date.day_at", {"d": dow(dt.date()), "t": clock(dt)})


def dm(day) -> Line:
	"""``05 Nov`` / ``05 نوفمبر``: the day (two digits, as ``%d`` writes it) and the month name."""
	if isinstance(day, datetime):
		day = day.date()
	return Line("date.dm", {"day": f"{day:%d}", "mon": Line(f"mon.{day.month}")})


def dm_at(dt: datetime) -> Line:
	"""``05 Nov 14:05`` / ``05 نوفمبر، 14:05``."""
	return Line("date.dm_at", {"d": dm(dt), "t": clock(dt)})


def egp(value) -> str:
	"""A whole amount with thousands separators, Western digits in both languages (the unit goes in the sentence)."""
	return f"{int(round(value)):,}"


def day_iso(d: date) -> str:
	return d.isoformat()
