"""Language (AR / EN) rules of the Studio restructure, drop 3 (RESTRUCTURE_C_SPEC 4.1, 4.4).

Pure functions, no database:

* ``langs_of``: the derived ``Studio Version.langs`` from the language of its media rows.
* ``split_caption`` / ``join_caption`` / ``reconcile_caption``: the stacked caption (Arabic, a blank line, English)
  against ``Social Post.caption_ar`` and ``caption_en``. ``caption`` stays what the publisher and the caption gate
  read; it is rebuilt from the two parts when they are set.
* ``caption_language_problems``: the per-language caption checks (banned words on English, Arabic flag on Arabic).
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

POST_LANGS = ("ar", "en", "both")
VERSION_LANGS = ("ar", "en")
JOINER = "\n\n"

# A paragraph is Arabic when at least AR_MIN of its letters are Arabic, English when at most EN_MAX are, else mixed.
AR_MIN = 0.4
EN_MAX = 0.1

_ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_LATIN = re.compile(r"[A-Za-zÀ-ɏ]")
_NOISE = re.compile(r"https?://\S+|www\.\S+|[#@]\w+", re.UNICODE)  # hashtags, mentions and links carry no language
_BLANK_LINE = re.compile(r"(\n[ \t]*\n+)")


# ------------------------------------------------------------------ version level


def langs_of(media_langs: Iterable[Any]) -> str:
	"""``Studio Version.langs``: ``ar``, ``en``, ``ar+en`` or blank, from the language of each media row."""
	have = {str(x or "").strip().lower() for x in media_langs or ()}
	ar, en = "ar" in have, "en" in have
	return "ar+en" if ar and en else "ar" if ar else "en" if en else ""


# ------------------------------------------------------------------ captions


def _counts(text: str) -> tuple[int, int]:
	clean = _NOISE.sub(" ", text or "")
	return len(_ARABIC.findall(clean)), len(_LATIN.findall(clean))


def _kind_of_line(line: str) -> str:
	ar, lat = _counts(line)
	if not ar and not lat:
		return "neutral"
	share = ar / (ar + lat)
	return "ar" if share >= AR_MIN else "en" if share <= EN_MAX else "mixed"


def paragraph_kind(text: str) -> str:
	"""``ar``, ``en``, ``mixed`` or ``neutral`` (no letters: hashtags, emoji, links only). A paragraph whose lines
	are in both languages is ``mixed``: a human decides where it splits."""
	kinds = {_kind_of_line(line) for line in (text or "").split("\n")} - {"neutral"}
	if not kinds:
		return "neutral"
	if kinds == {"ar"}:
		return "ar"
	if kinds == {"en"}:
		return "en"
	return "mixed"


def join_caption(caption_ar: str | None, caption_en: str | None) -> str:
	"""What the publisher reads: Arabic, a blank line, English (a missing part leaves no gap)."""
	return JOINER.join(p for p in ((caption_ar or "").strip(), (caption_en or "").strip()) if p)


def _result(status: str, ar: str = "", en: str = "", lang: str | None = None, reason: str = "") -> dict:
	return {"status": status, "ar": ar, "en": en, "lang": lang, "reason": reason}


def split_caption(caption: str | None) -> dict:
	"""Split a stacked caption. Returns ``{status, ar, en, lang, reason}``; ``status`` is

	``empty``; ``single_ar`` / ``single_en`` (one language, the whole text in its field); ``split`` (an Arabic block
	and an English block in either order, divided at the one blank line between them); or ``needs_human`` (with a
	``reason``). A split is accepted only when re-joining it (``join_caption``) gives back the original text exactly,
	so rebuilding ``caption`` from the parts never changes what was approved.
	"""
	text = caption if isinstance(caption, str) else ("" if caption is None else str(caption))
	if not text.strip():
		return _result("empty")
	parts = _BLANK_LINE.split(text)  # paragraph, separator, paragraph, ...
	paras = parts[0::2]
	seps = parts[1::2]
	kinds = [paragraph_kind(p) if p.strip() else "neutral" for p in paras]
	if "mixed" in kinds:
		return _result("needs_human", reason="a paragraph mixes Arabic and English")
	# Hashtag-only paragraphs follow the block before them (the one after, when they come first).
	firsts = [k for k in kinds if k != "neutral"]
	if not firsts:
		return _result("needs_human", reason="no Arabic or English letters")
	resolved, last = [], firsts[0]
	for k in kinds:
		last = k if k != "neutral" else last
		resolved.append(last)
	switches = [i for i in range(1, len(resolved)) if resolved[i] != resolved[i - 1]]
	if len(switches) > 1:
		return _result("needs_human", reason="more than two language blocks")
	if not switches:
		kind = resolved[0]
		out = _result("single_" + kind, text if kind == "ar" else "", text if kind == "en" else "", kind)
		return out if join_caption(out["ar"], out["en"]) == text else _result(
			"needs_human", reason="re-joining does not give the original text back (spaces or line ends)"
		)
	cut = switches[0]
	if seps[cut - 1] != JOINER:
		return _result("needs_human", reason="the two blocks are not divided by exactly one blank line")
	head = "".join(p + (seps[i] if i < cut - 1 else "") for i, p in enumerate(paras[:cut]))
	tail = "".join(p + (seps[i] if i < len(paras) - 1 else "") for i, p in enumerate(paras[cut:], start=cut))
	ar, en = (head, tail) if resolved[0] == "ar" else (tail, head)
	if join_caption(ar, en) != text:
		why = "English comes first: rebuilding as Arabic then English would change the text" if resolved[0] == "en" else "re-joining does not give the original text back (spaces or line ends)"
		return _result("needs_human", reason=why)
	return _result("split", ar, en, "both")


def reconcile_caption(before: Mapping[str, Any] | None, after: Mapping[str, Any], keep_lang: bool = False) -> dict:
	"""The caption fields to set so ``caption``, ``caption_ar``, ``caption_en`` and ``lang`` agree after a save.

	``before`` is the stored post (None for a new one), ``after`` what is about to be saved. Rules:

	1. The two parts changed: ``caption`` is rebuilt from them (Arabic, blank line, English). If both are now empty
	   the caption is left alone.
	2. Only ``caption`` changed (an old client): it is split with ``split_caption``; a clean split fills the parts and
	   (unless ``keep_lang``) ``lang``; ``needs_human`` clears the parts and leaves ``lang``, ``caption`` stays as sent.
	"""
	b = before or {}

	def norm(m, k):
		return (m.get(k) or "").strip()

	parts_changed = norm(after, "caption_ar") != norm(b, "caption_ar") or norm(after, "caption_en") != norm(b, "caption_en")
	if parts_changed:
		joined = join_caption(after.get("caption_ar"), after.get("caption_en"))
		if not joined or joined == (after.get("caption") or ""):
			return {}
		return {"caption": joined}
	if (after.get("caption") or "") == (b.get("caption") or ""):
		return {}
	s = split_caption(after.get("caption"))
	if s["status"] == "needs_human":
		return {"caption_ar": "", "caption_en": ""} if norm(after, "caption_ar") or norm(after, "caption_en") else {}
	out = {"caption_ar": s["ar"], "caption_en": s["en"]}
	if s["lang"] and not keep_lang:
		out["lang"] = s["lang"]
	return {k: v for k, v in out.items() if (after.get(k) or "") != v}


def lang_errors(lang: str | None, caption_ar: str | None, caption_en: str | None) -> list[str]:
	"""``lang`` is ar, en or both; ``ar`` carries no English caption and ``en`` no Arabic one."""
	if lang in (None, ""):
		return []
	if lang not in POST_LANGS:
		return ["lang is ar, en or both."]
	if lang == "ar" and (caption_en or "").strip():
		return ["This post is Arabic only, so it has no English caption. Set the language to both or clear the English caption."]
	if lang == "en" and (caption_ar or "").strip():
		return ["This post is English only, so it has no Arabic caption. Set the language to both or clear the Arabic caption."]
	return []


# ------------------------------------------------------------------ per-language checks


def caption_language_problems(caption_ar: str | None, caption_en: str | None, banned_hits_fn=None, banned_rows=()) -> list[dict]:
	"""Problems per language: the Arabic caption must be Arabic (its first letter is Arabic), the English caption must
	pass the banned words (``banned_hits_fn(text, rows)`` is ``gate.banned_hits``). ``Problem``-shaped dicts
	``{code, message}``; an empty list passes. Not wired into a read yet (see the drop 3 notes)."""
	out: list[dict] = []
	ar = (caption_ar or "").strip()
	if ar:
		clean = _NOISE.sub(" ", ar)
		letter = re.search(r"[^\W\d_]", clean, re.UNICODE)
		if not (letter and _ARABIC.match(letter.group(0))):
			out.append({"code": "caption_ar_not_arabic", "message": "The Arabic caption does not start in Arabic."})
	en = (caption_en or "").strip()
	if en and banned_hits_fn:
		hits = banned_hits_fn(en, banned_rows)
		if hits:
			out.append({"code": "caption_en_banned", "message": "The English caption uses: " + ", ".join(sorted(set(hits))[:12]) + "."})
	return out
