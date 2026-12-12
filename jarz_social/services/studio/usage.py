"""Usage of a piece, derived from its posts, its ads and its stage (API_CONTRACT 1.14, restructure C 3.5, 4.2).

Computed on every read, never stored: a post is published, an ad starts or stops spending and a Meta sync writes
``Social Ad`` without going through the Studio, so a stored copy would be wrong until something recomputed it. The
reads are flat (one read each of the posts, the current versions and the ads, whatever the number of pieces).

The rule itself is ``derived.usage_flags`` (pure, tested without a site); this module only gathers the facts.
"""

from __future__ import annotations

from jarz_social.services.studio import derived, paid_view
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.common import to_date
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.rules import today_cairo
from jarz_social.services.studio.timefmt import iso_dt, parse_dt

NOT_USED_RULE = "library_not_used_days"
VERSION_FIELDS = ["review_outcome", "reviewed_at", "modified"]


def not_used_days() -> int:
	return int(rule_service.get_rule(NOT_USED_RULE))


def approved_on(version: dict | None, stage: str | None = None):
	"""The day the current version was approved: the review stamp, else (a creative with no stamp whose stage says it is
	approved) the day it last changed. None when there is no approved current version."""
	if not version:
		return None
	if version.get("review_outcome") != "Approved" and stage not in derived.APPROVED_STAGES:
		return None
	return to_date(version.get("reviewed_at")) or to_date(version.get("modified"))


def load(piece_rows, loader: Loader, ads: dict | None = None) -> dict[str, dict]:
	"""``{piece: {"flags", "unused_since", "posted_at"}}`` for light Studio Piece rows (``name``, ``stage``, ``use``,
	``current_version``). ``flags`` has the six keys of ``derived.USAGE_KEYS``; ``unused_since`` is a date or None;
	``posted_at`` is when the newest published post went out (iso datetime) or None. ``ads`` is ``paid_view.ad_activity``'s
	per-piece answer when the caller already has it."""
	if not piece_rows:
		return {}
	rule_service.preload()
	today = today_cairo()
	days = not_used_days()
	if ads is None:
		ads, _since, _week = paid_view.ad_activity(loader, today)
	wanted = {r["name"] for r in piece_rows}
	posts: dict[str, list[dict]] = {}
	for p in get_all(
		"Social Post",
		filters={"studio_piece": ["is", "set"], "status": ["!=", "Cancelled"]},
		fields=["studio_piece", "status", "slot_time", "published_at"],
	):
		if p["studio_piece"] in wanted:
			posts.setdefault(p["studio_piece"], []).append(p)
	versions = loader.bulk("Studio Version", [r.get("current_version") for r in piece_rows], VERSION_FIELDS)
	verdicts = paid_view.final_verdicts(piece_rows)
	out = {}
	for r in piece_rows:
		mine = posts.get(r["name"], [])
		acc = ads.get(r["name"]) or {}
		since = approved_on(versions.get(r.get("current_version")), r.get("stage"))
		got = derived.usage_flags(
			stage=r.get("stage"),
			use=r.get("use"),
			post_statuses=[p.get("status") for p in mine],
			week_spend=(acc.get("week") or {}).get("spend", 0.0),
			period_spend=(acc.get("period") or {}).get("spend", 0.0),
			approved_on=since,
			today=today,
			not_used_days=days,
			verdict=verdicts.get(r["name"]),
			parked=r.get("parked"),
			ad_decision=r.get("ad_decision"),
		)
		published = [parse_dt(p.get("published_at") or p.get("slot_time")) for p in mine if p.get("status") == "Published"]
		published = [d for d in published if d is not None]
		got["posted_at"] = iso_dt(max(published)) if published else None
		decision = r.get("ad_decision")
		got["flags"]["refused"] = decision == "refused"  # contract 1.15
		out[r["name"]] = got
	return out
