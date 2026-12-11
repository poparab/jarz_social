"""Today, TodayBlock, TodayLine (API_CONTRACT 2.12). Pure shapers: no database, no clock.

A ``TodayLine`` always carries every key; the nullable ones are ``None``. ``line`` also takes the private keys
the rules use to order a block (``_block``, ``_rank``); ``strip`` removes them before the line leaves the server.
"""

from __future__ import annotations

from jarz_social.services.studio import words
from jarz_social.services.studio.timefmt import iso_date, iso_dt

LEVELS = ("info", "warn", "stop")
LEVEL_RANK = {"info": 0, "warn": 1, "stop": 2}

# block key -> (title, "see all" route when the block is capped)
BLOCKS = {
	"sent_back": (words.line("block.sent_back"), "/pieces"),
	"to_approve": (words.line("block.to_approve"), "/inbox/approve"),
	"decisions": (words.line("block.decisions"), "/inbox"),
	"ideas": (words.line("block.ideas"), "/inbox/ideas"),
	"due_today": (words.line("block.due_today"), "/today"),
	"ready_to_post": (words.line("block.ready_to_post"), "/calendar"),
	"stories": (words.line("block.stories"), "/calendar"),
	"reads_missing": (words.line("block.reads_missing"), "/results"),
	"ads_due": (words.line("block.ads_due"), "/paid"),
	"didnt_go_out": (words.line("block.didnt_go_out"), "/calendar"),
	"unplanned": (words.line("block.unplanned"), "/calendar"),
	"unconfirmed": (words.line("block.unconfirmed"), "/calendar"),
	"blocked": (words.line("block.blocked"), "/pieces"),
	"shoot_tomorrow": (words.line("block.shoot_tomorrow"), "/shoots"),
	"advice": (words.line("block.advice"), "/today"),
	"warnings": (words.line("block.warnings"), "/today"),
	"rules_changed": (words.line("block.rules_changed"), "/settings?section=rules"),
	"day_posts": (words.line("block.day_posts"), "/calendar"),
	"day_tasks": (words.line("block.day_tasks"), "/today"),
	"day_shoots": (words.line("block.day_shoots"), "/shoots"),
}


NO_STATE = {"post_state": None, "post_reason": None, "post_stage": None, "where": None}  # a line that is not a post


def line(
	block,
	id,
	kind,
	title,
	route,
	*,
	subtitle=None,
	level="info",
	due=None,
	rank=2,
	thumb=None,
	ref=None,
	badge=None,
	actions=("open",),
	state=None,
) -> dict:
	"""One line. ``due`` is a naive Cairo datetime (or a date) or None; ``rank`` orders it inside the block:
	0 overdue, 1 due today, 2 waiting."""
	return {
		"id": str(id),
		"kind": kind,
		"title": title,
		"subtitle": subtitle or None,
		"level": level if level in LEVELS else "info",
		"due": iso_dt(due),
		"route": route,
		"thumb": thumb,
		"ref": ref,
		"badge": badge or None,
		"actions": list(actions),
		"_block": block,
		"_rank": rank,
		"_due": due,
		**(state or NO_STATE),
	}


def ref(doctype, name) -> dict:
	return {"doctype": doctype, "name": name}


def strip(l: dict) -> dict:
	return {k: v for k, v in l.items() if not k.startswith("_")}


def block(key, lines, count, cap) -> dict:
	"""A block with at most ``cap`` lines. ``count`` is the total the person has, however many are shown."""
	title, more = BLOCKS[key]
	shown = lines[:cap]
	level = max((l["level"] for l in lines), key=LEVEL_RANK.get, default="info")
	return {
		"key": key,
		"title": title,
		"count": int(count),
		"level": level,
		"more_route": more if count > len(shown) else None,
		"lines": [strip(l) for l in shown],
	}


ZERO_LIBRARY = {"all": 0, "posted": 0, "scheduled": 0, "in_ads": 0, "ran_before": 0, "ready": 0, "not_used": 0}


def today(day, role, generated_at, counts, blocks, viewing_as=None, library_snapshot=None, pipeline_counts=None) -> dict:
	return {
		"date": iso_date(day),
		"role": role,
		"generated_at": iso_dt(generated_at),
		"counts": counts,
		"blocks": blocks,
		"viewing_as": viewing_as,
		"library_snapshot": library_snapshot or ZERO_LIBRARY,
		"pipeline_counts": pipeline_counts or {},
	}
