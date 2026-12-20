"""Loads the facts ``today_rules.today_lines`` needs, with bulk queries (never one per line).

``load(loader, person, now)`` returns the plain dict the rules read. Queries a Founder makes (Shadow or Live), and
which role skips which, are listed next to each loader. Typical totals: Founder 26-30, Marketing Lead 22-26,
Creator 15-18, Story Lead 10-12 (the first four, person and rules, are common; ``rate_candidates`` is 5 of them and
is the same code ``inbox.counts`` runs, so the number on Today is the number in the Inbox).
"""

from __future__ import annotations

from datetime import timedelta

import frappe

from jarz_social.services.studio import campaigns, loose_assets, rule_changes, today_rules, today_thumbs
from jarz_social.services.studio import actor, derived, inbox_api, results
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio import versions as version_rules
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.lookups import bulk
from jarz_social.services.studio.timefmt import parse_dt
from jarz_social.services.studio.today_rules import (
	CREATOR,
	FOUNDER,
	LEAD,
	READ_CHANNELS,
	RULE_KEYS,
	STORY,
)
from jarz_social.services.studio.wire import post as post_wire

ACTIVE_STAGES = ("Idea", "Script", "To shoot", "To edit", "In review", "Approved", "Scheduled")
PIECE_FIELDS = [
	"name", "title", "format", "stage", "parked", "parked_at", "assignee", "assignee_team", "due_date",
	"current_version", "verdict_label", "verdict_stale", "score", "modified", "ad_decision",
]  # fmt: skip
VERSION_FIELDS = [
	"name", "piece", "title", "kind", "is_current", "review_outcome", "review_reason", "reviewed_by",
	"legacy_reviewed_by", "modified",
]  # fmt: skip
TASK_FIELDS = [
	"name",
	"kind",
	"text",
	"assignee",
	"assignee_team",
	"due",
	"due_time",
	"done",
	"skipped",
	"shoot",
	"piece",
	"post",
]
SHOOT_FIELDS = ["name", "title", "shoot_date", "shoot_time", "status"]


def role_of(roles) -> str | None:
	"""The Today role of a login: the highest Studio role it holds (System Manager counts as the Founder)."""
	have = set(roles or ())
	if actor.is_founder(have):
		return FOUNDER
	for name, label in ((actor.LEAD, LEAD), (actor.CREATOR, CREATOR), (actor.STORY_LEAD, STORY)):
		if name in have:
			return label
	return None


class _Names:
	"""``people.get(key or login)`` -> ``{"full_name"}`` for the rules, over the loader's People (no query)."""

	def __init__(self, people):
		self._p = people

	def get(self, who):
		if not who:
			return None
		return self._p.user(who) if "@" in str(who) else self._p.key(who)


def rules_table(today) -> dict:
	"""The values of every rule Today reads, on ``today``: 2 queries. A rule not in the table is left out and the
	caller then fails loudly."""
	heads = {
		r["name"]: r
		for r in get_all(
			"Studio Rule", filters={"name": ["in", list(RULE_KEYS)]}, fields=["name", "default_value", "unit"]
		)
	}
	if not heads:
		return {}
	values = get_all(
		"Studio Rule Value",
		filters={"parent": ["in", list(heads)], "parenttype": "Studio Rule", "archived": 0},
		fields=["parent", "valid_from", "value", "archived"],
		parent_doctype="Studio Rule",
	)
	out = {}
	for key, head in heads.items():
		mine = [v for v in values if v["parent"] == key]
		value = rule_service.resolve_value(head.get("default_value"), mine, today)
		if value not in (None, ""):
			out[key] = int(rule_service.coerce_number(value))  # every rule Today reads is a whole number
	return out


def counts(loader: Loader, founder: bool, to_approve: int, decisions: int, ideas: int, sent_back: int | None = None) -> dict:
	"""``InboxCounts``. The same shape and the same rules as ``inbox_api.counts``: ``to_rate`` is that module's
	``rate_candidates`` and ``unread_notifications`` its Notification Log count; the three founder numbers come from
	the rows Today loads anyway (same filters), so the two never disagree."""
	unread = frappe.db.count(
		"Notification Log", {"for_user": loader.user, "read": 0, "studio_event": ["is", "set"]}
	)
	n = (to_approve, decisions, ideas) if founder else (0, 0, 0)
	rate = inbox_api.rate_counts(loader)
	return {
		"to_approve": int(n[0]),
		"decisions": int(n[1]),
		"ideas": int(n[2]),
		"to_rate": rate["all"],
		"unread_notifications": int(unread or 0),
		"total": int(sum(n)),
		"waiting_for_me": inbox_api.waiting_for_me(loader, founder, n[0], n[1], n[2], sent_back),
		"rate_open": rate["open"],
	}


def _in(values):
	return ["in", sorted({v for v in values if v})]


def load(loader: Loader, person: dict, now) -> dict:
	role, today = person["role"], now.date()
	founder, manager = role == FOUNDER, role in (FOUNDER, LEAD)
	facts: dict = {"people": _Names(loader.people)}
	rules = facts["rules"] = rules_table(today)
	rule = lambda k: today_rules.rule_value(rules, k)  # noqa: E731

	# pieces and their current versions
	pieces = {
		p["name"]: p
		for p in get_all(
			"Studio Piece",
			filters={"archived": ["!=", 1], "stage": _in(ACTIVE_STAGES)},
			fields=PIECE_FIELDS,
			order_by="name asc",
		)
	}
	facts["pieces"] = pieces
	facts["my_pieces"] = [
		p for p in pieces.values() if p.get("stage") in ("Script", "To shoot", "To edit") or p.get("parked")
	]

	# posts: planned, and published reels waiting for their 72-hour read
	oldest = now - timedelta(days=max(rule("drift_days"), rule("today_reads_days")))
	slot_filters = [
		["studio_piece", "is", "set"],
		["status", "!=", "Cancelled"],
		["slot_time", ">=", oldest],
		["slot_time", "<=", now + timedelta(hours=rule("slot_lookahead_h") + 24)],
	]
	if role == STORY:
		slot_filters.append(["studio_channel", "=", "Story"])
	posts = get_all(
		"Social Post", filters=slot_filters, fields=[*post_wire.POST_FIELDS, "studio_fail_kind"], order_by="slot_time asc"
	)
	missing = [p["studio_piece"] for p in posts if p.get("studio_piece") and p["studio_piece"] not in pieces]
	if missing:  # a post of a piece that is Posted or Read: only its title and stage matter
		pieces.update(bulk("Studio Piece", missing, PIECE_FIELDS))
	posts = [p for p in posts if (pieces.get(p.get("studio_piece")) or {}).get("stage") != "Rejected"]  # Today never shows it
	facts["posts"] = [p for p in posts if p.get("status") != "Published"]
	facts["published"] = [
		p for p in posts if p.get("status") == "Published" and p.get("studio_channel") in READ_CHANNELS
	]

	vnames = [p.get("current_version") for p in pieces.values()] + [p.get("studio_version") for p in posts]
	versions = bulk("Studio Version", vnames, VERSION_FIELDS)
	facts["versions"] = versions

	# the founder's waiting list (``versions.awaiting_review``), oldest first
	awaiting = [
		v
		for v in versions.values()
		if version_rules.awaiting_review(
			(pieces.get(v["piece"]) or {}).get("stage"), v.get("is_current"), v.get("review_outcome")
		)
	]
	awaiting.sort(key=lambda v: (str((pieces[v["piece"]]).get("modified") or ""), v["name"]))
	facts["awaiting"] = awaiting if founder else []

	decisions = (
		get_all(
			"Studio Decision",
			filters={"status": "Open"},
			fields=["name", "question", "waiting_since", "creation"],
			order_by="creation asc",
		)
		if founder
		else []
	)
	ideas = (
		get_all(
			"Studio Idea",
			filters={"status": "Open"},
			fields=["name", "title", "creation"],
			order_by="creation desc",
		)
		if founder
		else []
	)
	facts["decisions"] = decisions
	facts["idea_newest"] = ideas[0].get("title") if ideas else None
	sent_back = sum(
		1
		for p in pieces.values()
		if p.get("stage") == "To edit"
		and not p.get("parked")
		and derived.piece_is_mine(p, loader.me, role == CREATOR, role == STORY)
		and derived.waiting_for(p.get("stage"), (versions.get(p.get("current_version")) or {}).get("review_outcome"), True, p.get("ad_decision")) in ("creator", "maker")
	)  # the same rule as the "sent back" lines, read from the pieces and versions already loaded
	facts["counts"] = counts(loader, founder, len(awaiting), len(decisions), len(ideas), sent_back)

	# reads already filed
	pub = [p["name"] for p in facts["published"]]
	facts["reads"] = set(results.read_rows(pub)) if pub and role != STORY else set()

	# the lead's "what does each post still need"
	ahead = now + timedelta(hours=rule("slot_lookahead_h"))
	soon = [p for p in facts["posts"] if p.get("slot_time") and now <= parse_dt(p["slot_time"]) <= ahead]
	soon_versions = sorted(
		{
			p.get("studio_version") or (pieces.get(p.get("studio_piece")) or {}).get("current_version")
			for p in soon
		}
		- {None}
	)
	if role == LEAD and soon_versions:
		facts["video_files"] = {n for n, rows in loader.version_media_rows(soon_versions).items() if rows}
		finals = loader.newest_by(
			[v for v in loader.verdict_rows(version_names=soon_versions) if v.get("phase") == "final"],
			"version",
		)
		facts["final_runs"] = {
			n: {"verdict": v.get("verdict"), "stale": v.get("stale")} for n, v in finals.items()
		}

	# the story lead's frames
	if role == STORY:
		story = sorted(
			{
				p.get("studio_version")
				for p in facts["posts"]
				if p.get("studio_channel") == "Story" and p.get("studio_version")
			}
		)
		facts["frames"] = {}
		if story:
			for n, rows in loader.version_frame_rows(story).items():
				facts["frames"][n] = rows

	# unplanned posts on the account
	facts["actuals"] = (
		get_all(
			"Studio Actual",
			filters=[
				["post", "is", "not set"],
				["match", "not in", ["ignored", "history"]],
				["platform", "!=", "facebook"],
				["posted_at", ">=", now - timedelta(days=rule("today_unplanned_days"))],
			],
			fields=["name", "platform", "kind", "posted_at", "post", "match", "thumb_url"],
			order_by="posted_at desc",
		)
		if founder
		else []
	)

	# paid: day-4 / day-7 reads, and the queue
	facts["rounds"], facts["ads"], facts["ad_totals"] = {}, [], {}
	if manager:
		since = today - timedelta(days=rule("today_ads_days"))
		rounds = {
			r["name"]: r
			for r in get_all(
				"Studio Round",
				filters={"archived": ["!=", 1], "launch_date": [">=", since]},
				fields=["name", "round_code", "launch_date"],
			)
		}
		facts["rounds"] = rounds
		ads = get_all(
			"Studio Ad",
			filters={"archived": ["!=", 1]},
			or_filters=[
				["round", "in", sorted(rounds)] if rounds else ["state", "=", "Queued"],
				["state", "=", "Queued"],
			],
			fields=["name", "ad_name", "round", "state", "state_set_at", "social_ad", "version", "piece"],
		)
		facts["ads"] = ads
		if rounds and ads:
			first = min(r["launch_date"] for r in rounds.values() if r.get("launch_date"))
			facts["ad_totals"] = results.ad_totals(first, today, [a.get("social_ad") for a in ads])

	# shoots, tasks, prep progress
	facts["shoots"], facts["prep"] = [], {}
	if role != STORY:
		far = max(rule("today_shoot_days"), rule("today_prep_days"))
		facts["shoots"] = get_all(
			"Studio Shoot",
			filters=[
				["archived", "!=", 1],
				["status", "in", ["Idea", "Prep", "Ready"]],
				["shoot_date", "between", [today - timedelta(days=30), today + timedelta(days=far)]],
			],
			fields=SHOOT_FIELDS,
			order_by="shoot_date asc",
		)
	# one-off tasks still open, plus every prep task (done ones too, for "prep 1 of 3")
	tasks = get_all(
		"Studio Task",
		filters={"archived": ["!=", 1], "skipped": 0},
		or_filters=[["done", "=", 0], ["kind", "=", "prep"]],
		fields=TASK_FIELDS,
		order_by="sort_order asc",
	)
	facts["tasks"] = tasks
	horizon = today + timedelta(days=rule("today_shoot_days"))
	near = {
		s["name"] for s in facts["shoots"] if s.get("shoot_date") and today <= _d(s["shoot_date"]) <= horizon
	}
	prep = {n: [0, 0] for n in near}
	for t in tasks:
		if t.get("kind") == "prep" and t.get("shoot") in prep:
			prep[t["shoot"]][0] += 1 if t.get("done") else 0
			prep[t["shoot"]][1] += 1
	facts["prep"] = {k: tuple(v) for k, v in prep.items()}

	# what the nightly routines stored for today
	facts["signals"] = (
		get_all(
			"Studio Signal",
			filters={"signal_date": today, "resolved": ["!=", 1]},
			fields=["name", "section", "src", "level", "text", "text_key", "text_params_json", "owner_name", "ids_json", "resolved"],
			order_by="creation asc",
		)
		if manager
		else []
	)
	facts["loose_assets"] = loose_assets.loose_assets() if role == LEAD else []  # "Not in a piece" (API_CONTRACT 1.13)
	facts["campaigns_quiet"] = campaigns.quiet_open(now, rule("campaign_quiet_days")) if manager else []  # CAMPAIGNS_SPEC
	facts["rule_changes"] = rule_changes.recent(now) if manager else []
	facts["scorecard"] = None
	if manager and today.weekday() == 6:
		rows = get_all(
			"Studio Scorecard",
			filters={"week_start": derived.week_start(today)},
			fields=["name", "status", "week_start"],
		)
		facts["scorecard"] = rows[0] if rows else None

	# the picture of every line about a creative, read in bulk once everything the lines point at is loaded
	today_thumbs.resolve(loader, facts)
	return facts


def _d(value):
	from jarz_social.services.studio.common import to_date

	return to_date(value)
