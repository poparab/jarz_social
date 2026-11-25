"""Whose language: the ``studio_lang`` of the Studio Person behind a login (set through ``settings.set_my_notifications``).

A person with no language set, a login with no Studio Person (the bot, a System Manager) and any unreadable value get
``DEFAULT_LANG`` (English). Read once per login per request, then from the site cache for ``CACHE_SECONDS``, so a
request costs no extra database query; ``set_my_notifications`` refreshes the entry the moment a person changes it.
"""

from __future__ import annotations

try:  # the pure modules (the gate, the calendar checks) import ``words``; without a site every reader is English
	import frappe
except ImportError:  # pragma: no cover - only the offline parity scripts run without frappe
	frappe = None

from jarz_social.services.studio.words.core import DEFAULT_LANG, norm_lang

PERSON = "Studio Person"
CACHE_SECONDS = 60 * 60
_CACHE_ATTR = "studio_words_langs"


def _key(user: str) -> str:
	return f"studio_lang|{user}"


def _memo() -> dict:
	local = getattr(frappe, "local", None)
	if local is None:
		return {}
	memo = getattr(local, _CACHE_ATTR, None)
	if memo is None:
		memo = {}
		try:
			setattr(local, _CACHE_ATTR, memo)
		except Exception:
			pass
	return memo


def remember(user: str, lang: str | None) -> None:
	"""Keep ``lang`` as this login's language (after a person changed it)."""
	lang = norm_lang(lang)
	_memo()[user] = lang
	try:
		frappe.cache().set_value(_key(user), lang, expires_in_sec=CACHE_SECONDS)
	except Exception:
		pass


def forget(user: str | None = None) -> None:
	"""Drop what is remembered (``None``: this request's memo only)."""
	memo = _memo()
	if user is None:
		memo.clear()
		return
	memo.pop(user, None)
	try:
		frappe.cache().delete_value(_key(user))
	except Exception:
		pass


def lang_of_user(user: str | None) -> str:
	if not user or user == "Guest":
		return DEFAULT_LANG
	memo = _memo()
	if user in memo:
		return memo[user]
	try:
		cached = frappe.cache().get_value(_key(user))
	except Exception:
		cached = None
	if cached in ("en", "ar"):
		memo[user] = cached
		return cached
	try:
		value = frappe.db.get_value(PERSON, {"user": user}, "studio_lang")
	except Exception:
		return DEFAULT_LANG  # not remembered: a failed lookup must not stick
	remember(user, value)
	return memo[user]


def lang_of_person_key(person_key: str | None) -> str:
	if not person_key:
		return DEFAULT_LANG
	try:
		return norm_lang(frappe.db.get_value(PERSON, person_key, "studio_lang"))
	except Exception:
		return DEFAULT_LANG


def caller_lang() -> str:
	try:
		return lang_of_user(frappe.session.user)
	except Exception:
		return DEFAULT_LANG
