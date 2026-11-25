"""Studio Rating rules (section 4.5, 10): one per person per target, 1 to 5, re-rating updates the row."""

from __future__ import annotations

from math import sqrt
from typing import Any, Iterable

import frappe

from jarz_social.services.studio.common import blank, exactly_one

RATING = "Studio Rating"
SCORE_MIN, SCORE_MAX = 1, 5


def target_of(version: str | None, asset: str | None) -> tuple[str, str] | None:
	"""(fieldname, name) of the one target, or None when it is not exactly one."""
	if not exactly_one(version, asset):
		return None
	if not blank(version):
		return ("version", version)
	return ("asset", asset)


def target_errors(version: str | None, asset: str | None) -> list[str]:
	"""Exactly one of ``version`` and ``asset`` (Rating and Creative Reading)."""
	if target_of(version, asset) is None:
		return ["Choose exactly one target: a version or an asset."]
	return []


def rating_name(version: str | None, asset: str | None, person: str) -> str:
	"""``{version or asset}::{person_key}`` (1.3). ``person`` is the Studio Person name, i.e. the person_key."""
	t = target_of(version, asset)
	if t is None:
		raise ValueError("a rating has exactly one target")
	return f"{t[1]}::{person}"


def score_errors(score: Any) -> list[str]:
	try:
		n = int(score)
	except (TypeError, ValueError):
		return ["The score must be a whole number from 1 to 5."]
	if not SCORE_MIN <= n <= SCORE_MAX:
		return ["The score must be from 1 to 5 (1 Drop it, 2 Weak, 3 Okay, 4 Strong, 5 Run it)."]
	return []


def owner_errors(person: str | None, caller_person: str | None, importing: bool) -> list[str]:
	"""A person writes only their own rating; the Founder may not write another person's either.
	The importer (legacy votes) is exempt."""
	if importing:
		return []
	if blank(caller_person):
		return ["Your login is not linked to a Studio Person, so you cannot rate."]
	if person != caller_person:
		return ["You can only write your own rating."]
	return []


def open_errors(is_new: bool, rating_open: Any, importing: bool) -> list[str]:
	"""A new rating needs the target open to rate; an existing one can still be edited."""
	if is_new and not importing and not rating_open:
		return ["This one is not open to rate."]
	return []


def identity_change_errors(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
	"""The name is built from target and person, so neither can change on an existing rating."""
	out: list[str] = []
	for f, label in (("version", "version"), ("asset", "asset"), ("person", "person")):
		b, a = before.get(f), after.get(f)
		if (None if blank(b) else b) != (None if blank(a) else a):
			out.append(f"The {label} of a rating cannot change.")
	return out


def rating_stats(scores: Iterable[Any]) -> dict[str, Any]:
	"""n, avg and population sd over scores 1 to 5 (sd 0 when n < 2); also the 1..5 distribution."""
	good = []
	for s in scores:
		try:
			n = int(s)
		except (TypeError, ValueError):
			continue
		if SCORE_MIN <= n <= SCORE_MAX:
			good.append(n)
	n = len(good)
	if not n:
		return {"n": 0, "avg": 0.0, "sd": 0.0, "dist": [0] * 5}
	avg = sum(good) / n
	sd = sqrt(sum((x - avg) ** 2 for x in good) / n) if n >= 2 else 0.0
	return {"n": n, "avg": avg, "sd": sd, "dist": [good.count(i) for i in range(1, 6)]}


# ------------------------------------------------------------------ DB helpers


def caller_person(user: str | None = None) -> str | None:
	return frappe.db.get_value("Studio Person", {"user": user or frappe.session.user}, "name")


def refresh_stats(field: str, target: str) -> dict[str, Any]:
	"""Recompute rating_n / rating_avg / rating_sd on the target (a Version also has rating_sd; an Asset
	has n and avg only). ``derive.py`` may take this over later."""
	doctype = "Studio Version" if field == "version" else "Studio Asset"
	stats = rating_stats(frappe.get_all(RATING, filters={field: target}, pluck="score"))
	values = {"rating_n": stats["n"], "rating_avg": stats["avg"]}
	if field == "version":
		values["rating_sd"] = stats["sd"]
	frappe.db.set_value(doctype, target, values, update_modified=False)
	return stats


def rate(field: str, target: str, person: str, score: int, comment: str | None = None) -> str:
	"""Create the rating or update the same row (re-rating). Returns the rating name."""
	version, asset = (target, None) if field == "version" else (None, target)
	name = rating_name(version, asset, person)
	if frappe.db.exists(RATING, name):
		doc = frappe.get_doc(RATING, name)
		doc.score = score
		if comment is not None:
			doc.comment = comment
		doc.rated_at = frappe.utils.now_datetime()
		doc.save()
	else:
		doc = frappe.get_doc(
			{
				"doctype": RATING,
				field: target,
				"person": person,
				"score": score,
				"comment": comment,
				"rated_at": frappe.utils.now_datetime(),
			}
		)
		doc.insert()
	return doc.name
