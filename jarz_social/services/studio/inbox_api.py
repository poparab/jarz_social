"""Logic behind the ``inbox`` endpoint group (API_CONTRACT 3.3): ``counts``, ``to_approve`` and ``to_rate``.

``counts.to_approve`` and the ``to_approve`` list read the same query (``awaiting_versions``), so the badge and
the swipe feed can never disagree.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import frappe

from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio import words
from jarz_social.services.studio import actor, approval, approval_flags, assets_api, content, derived, hide, lifecycle_facts, paging, pieces_api
from jarz_social.services.studio import gate as gate_rules
from jarz_social.services.studio.wire import assets as asset_wire
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.rules import today_cairo
from jarz_social.services.studio.lookups import bulk
from jarz_social.services.studio.timefmt import iso_dt, parse_dt
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.services.studio.wire import version as version_wire

KINDS = ("version", "asset", "all")
POST_OPEN = ("Draft", "Checked", "Scheduled", "Failed")  # a dated post that has not gone out and was not dropped
SCOPES = ("waiting", "approved")
APPROVED_STAGES = ("Approved", "Scheduled")
APPROVED_DAYS = 7  # the approved list: slots in the next 7 days
APPROVED_GRACE = timedelta(hours=24)  # ... and a slot that passed in the last day without going out


def _rated_by(person) -> dict[str, set[str]]:
	"""``{"version": names, "asset": names}`` the person has rated: one read of their ratings for both."""
	out: dict[str, set[str]] = {"version": set(), "asset": set()}
	if not person:
		return out
	for r in get_all("Studio Rating", filters={"person": person}, fields=["version", "asset"]):
		for field in out:
			if r.get(field):
				out[field].add(r[field])
	return out


def awaiting_versions(pieces_out: dict | None = None, hidden=()) -> list[dict]:
	"""Current versions of pieces In review with no review outcome yet (``versions.awaiting_review``), as Studio
	Version rows (``version_wire.VERSION_FIELDS``). The one query behind ``counts.to_approve`` and
	``inbox.to_approve``. With ``pieces_out`` the piece rows are read whole (``piece_wire.PIECE_FIELDS``) and put there
	by name, so a caller that shows them needs no second read. ``hidden``: piece formats to leave out."""
	pieces = get_all(
		"Studio Piece",
		filters={"stage": "In review", "archived": ["!=", 1], **_not_in(hidden)},
		fields=piece_wire.PIECE_FIELDS if pieces_out is not None else ["name", "current_version"],
	)
	if pieces_out is not None:
		pieces_out.update({p["name"]: p for p in pieces})
	names = [p["current_version"] for p in pieces if p.get("current_version")]
	return [
		v for v in bulk("Studio Version", names, version_wire.VERSION_FIELDS).values()
		if v.get("is_current") and not v.get("review_outcome")
	]  # fmt: skip


def for_ads(piece: dict) -> bool:
	"""A Paid only piece has no organic post, so its card has no posting day: the app groups it under ``group_label``."""
	return piece.get("use") == "Paid only"


def _not_in(hidden) -> dict:
	return {"format": ["not in", list(hidden)]} if hidden else {}


def _waiting_since(pieces: list[str], versions: dict[str, dict]) -> dict[str, object]:
	"""When each piece went In review (its newest stage change to it), else when the version was made."""
	rows = get_all(
		"Version",
		filters={"ref_doctype": "Studio Piece", "docname": ["in", pieces]},
		fields=["docname", "name", "owner", "creation", "data"],
	)
	out: dict[str, object] = {}
	for piece in pieces:
		items = piece_wire.history_items([r for r in rows if r.get("docname") == piece], _NoPeople())
		moved = [i["at"] for i in items if i["field"] == "stage" and i["new"] == "In review"]
		out[piece] = max(moved) if moved else iso_dt((versions.get(piece) or {}).get("creation")) or ""
	return out


class _NoPeople:
	"""``history_items`` asks who did it; the queue only needs when."""

	def user(self, _):
		return None

	def key(self, _):
		return None


def approve_queue(pieces_out: dict | None = None, hidden=()) -> list[dict]:
	"""``[{"version": row, "since": iso datetime}]``: what waits for the founder, the longest wait first."""
	rows = awaiting_versions(pieces_out, hidden)
	by_piece = {r["piece"]: r for r in rows}
	since = _waiting_since(list(by_piece), by_piece) if rows else {}
	queue = [{"version": r, "since": since[r["piece"]]} for r in rows]
	queue.sort(key=lambda q: (q["since"], q["version"]["name"]))
	return queue


def _now() -> datetime:
	"""Cairo wall time now, naive: the site time zone is Africa/Cairo, so ``now_datetime`` is what slot times are stored in. A function so a test can pin it."""
	return parse_dt(frappe.utils.now_datetime())


def approved_queue(pieces_out: dict | None = None, now: datetime | None = None, hidden=()) -> list[dict]:
	"""``[{"version": row, "since": iso datetime, "slot": naive datetime}]``: current versions the founder approved
	that still have a dated open post from the last 24 hours to 7 days ahead, the earliest slot first. ``since`` is when
	he approved it."""
	now = now or _now()
	lo, hi = now - APPROVED_GRACE, now + timedelta(days=APPROVED_DAYS)
	pieces = get_all(
		"Studio Piece",
		filters={"stage": ["in", list(APPROVED_STAGES)], "archived": ["!=", 1], **_not_in(hidden)},
		fields=piece_wire.PIECE_FIELDS,
	)
	by_piece = {p["name"]: p for p in pieces}
	if not by_piece:
		return []
	posts = get_all(
		"Social Post",
		filters={"studio_piece": ["in", sorted(by_piece)], "status": ["in", list(POST_OPEN)]},
		fields=["name", "studio_piece", "studio_version", "slot_time"],
	)
	names = [p["current_version"] for p in pieces if p.get("current_version")]
	current = {
		n: v
		for n, v in bulk("Studio Version", names, version_wire.VERSION_FIELDS).items()
		if v.get("is_current") and v.get("review_outcome") == "Approved"
	}
	slots: dict[str, datetime] = {}
	for r in posts:
		slot = parse_dt(r.get("slot_time"))
		version = r.get("studio_version")
		if slot is None or version not in current or not lo <= slot <= hi:
			continue
		if version not in slots or slot < slots[version]:
			slots[version] = slot
	if pieces_out is not None:
		pieces_out.update({current[v]["piece"]: by_piece[current[v]["piece"]] for v in slots})
	queue = [
		{"version": current[v], "since": iso_dt(current[v].get("reviewed_at")) or "", "slot": slot}
		for v, slot in slots.items()
	]
	queue.sort(key=lambda q: (q["slot"], q["version"]["name"]))
	return queue


def _cursor_key(scope: str, q: dict) -> tuple:
	return (q["slot"].isoformat() if scope == "approved" else q["since"], q["version"]["name"])


# Inbox order: ready-for-ads and posted versions first, then the other current versions, then new uploads, then imported
# old creatives (restructure C, decision 3). The import keeps each creative's own creation time, so "older than 60 days"
# parks the old backlog; nothing is deleted, the ``parked`` filter lists it.
_RATE_RANK_FIRST, _RATE_RANK_VERSION, _RATE_RANK_ASSET, _RATE_RANK_OLD = "3", "2", "1", "0"
RATE_SORTS = ("newest", "oldest", "lowest_rated_first")
POSTED_STAGES = ("Posted", "Read")


def rate_descending(sort) -> bool:
	"""True when the candidates of this sort are ordered by their key from high to low (the default and ``newest``)."""
	return sort in (None, "", "newest")


def _check_sort(sort):
	sort = None if sort in (None, "") else str(sort).strip().lower()
	if sort is not None and sort not in RATE_SORTS:
		raise StudioValidationError("sort must be newest, oldest or lowest_rated_first.", field="sort")
	return sort


def _deferred_by(person) -> set[str]:
	"""Versions the person parked with ``versions.rate_defer``."""
	if not person:
		return set()
	return {r["version"] for r in get_all("Studio Rate Defer", filters={"person": person}, fields=["version"])}


def _rate_pool(loader: Loader, kind="all", hidden=(), rated_by_me=False, deferred=False) -> list[dict]:
	"""Everything in the person's Rate queue, unfiltered: rows ``{target_type, name, creation, rank, batch, format, piece,
	avg, n}``. ``rated_by_me`` lists what they already rated instead of what they have not; ``deferred`` lists the versions
	they parked (not rated yet). Normal mode leaves the parked-by-me versions out."""
	out: list[dict] = []
	rated = _rated_by(loader.me)
	mine_deferred = _deferred_by(loader.me)
	if kind in ("all", "version"):
		versions = get_all(
			"Studio Version",
			filters={"is_current": 1, "rating_open": 1, "hidden": ["!=", 1]},
			fields=["name", "piece", "is_current", "rating_open", "hidden", "creation", "ready_for_ads", "batch", "rating_avg", "rating_n"],
		)
		pieces = {
			p["name"]: p
			for p in bulk("Studio Piece", [v["piece"] for v in versions], ["stage", "archived", "format"]).values()
			if not p.get("archived") and p.get("format") not in hidden
		}
		rateable = [
			v for v in versions if v["piece"] in pieces and derived.is_rateable_version(v, pieces[v["piece"]].get("stage"))
		]
		mine = rated["version"]
		if rated_by_me:
			names = [v["name"] for v in rateable if v["name"] in mine]
		elif deferred:
			names = [v["name"] for v in rateable if v["name"] in mine_deferred and v["name"] not in mine]
		else:
			names = [n for n in derived.waiting_for_rating([v["name"] for v in rateable], mine) if n not in mine_deferred]
		by_name = {v["name"]: v for v in rateable}
		for name in names:
			v = by_name[name]
			piece = pieces[v["piece"]]
			first = bool(v.get("ready_for_ads")) or piece.get("stage") in POSTED_STAGES
			out.append(
				{
					"target_type": "version", "name": name, "creation": str(v.get("creation")),
					"rank": _RATE_RANK_FIRST if first else _RATE_RANK_VERSION, "batch": v.get("batch"),
					"format": piece.get("format"), "piece": v["piece"],
					"avg": float(v.get("rating_avg") or 0) if v.get("rating_n") else None, "n": int(v.get("rating_n") or 0),
				}
			)  # fmt: skip
	if kind in ("all", "asset") and not deferred:
		assets = get_all(
			"Studio Asset",
			filters={"rating_open": 1, "hidden": ["!=", 1], "archived": ["!=", 1]},
			fields=["name", "kind", "media", "rating_open", "hidden", "archived", "creation", "rating_avg", "rating_n"],
		)
		skip = hide.asset_kinds(hidden)
		rateable = [a for a in assets if a.get("media") and a.get("kind") not in skip and derived.is_rateable_asset(a, "all")]
		mine = rated["asset"]
		names = [a["name"] for a in rateable if a["name"] in mine] if rated_by_me else derived.waiting_for_rating([a["name"] for a in rateable], mine)
		by_name = {a["name"]: a for a in rateable}
		for name in names:
			a = by_name[name]
			rank = _RATE_RANK_OLD if a.get("kind") == "Old creative" else _RATE_RANK_ASSET
			out.append(
				{
					"target_type": "asset", "name": name, "creation": str(a.get("creation")), "rank": rank, "batch": None,
					"format": None, "piece": None,
					"avg": float(a.get("rating_avg") or 0) if a.get("rating_n") else None, "n": int(a.get("rating_n") or 0),
				}
			)  # fmt: skip
	return out


def _rate_key(c: dict, sort) -> str:
	if sort in ("newest", "oldest"):
		return f"{c['creation']}|{c['name']}"
	if sort == "lowest_rated_first":
		avg = c["avg"] if c["avg"] is not None else 9.0  # nobody rated it yet: last
		return f"{avg:06.3f}|{c['creation']}|{c['name']}"
	return f"{c['rank']}|{c['creation']}|{c['name']}"


def _parked(c: dict, today, days) -> bool:
	return derived.is_parked_for_rating(c["creation"], today, days)


def rate_candidates(
	loader: Loader, kind="all", hidden=(), *, batch=None, format=None, flavour_id=None, sort=None,
	rated_by_me=False, deferred=False, parked=None, pool=None,
) -> list[dict]:
	"""Rows the caller has not rated yet, in the order of ``sort``: ``{"target_type", "name", "key", "parked"}``; ``key``
	sorts and is the cursor. The default order: ready-for-ads and posted versions first, then the other versions, then
	assets, old creatives last, newest first within each. ``newest`` / ``oldest`` order by age alone, ``lowest_rated_first``
	by the average of the others' ratings (unrated last). ``parked``: None keeps everything (the old callers), False leaves
	out what is older than the ``rate_park_days`` rule, True lists only that. ``batch``, ``format`` and ``flavour_id`` keep
	versions only (an asset has none of the three). An asset with no file has nothing to look at and is left out."""
	sort = _check_sort(sort)
	pool = pool if pool is not None else _rate_pool(loader, kind, hidden, rated_by_me, deferred)
	today, days = today_cairo(), int(rule_service.get_rule("rate_park_days"))
	if batch or format or flavour_id:
		pool = [c for c in pool if c["target_type"] == "version"]
	if batch:
		pool = [c for c in pool if c.get("batch") == batch]
	if format:
		pool = [c for c in pool if c.get("format") == format]
	if flavour_id:
		linked = {r["parent"] for r in get_all("Studio Piece Flavour", filters={"flavour": flavour_id}, fields=["parent"], parent_doctype="Studio Piece")}
		pool = [c for c in pool if c.get("piece") in linked]
	out = []
	for c in pool:
		is_parked = _parked(c, today, days)
		if parked is not None and bool(parked) != is_parked:
			continue
		out.append({"target_type": c["target_type"], "name": c["name"], "key": _rate_key(c, sort), "parked": is_parked})
	out.sort(key=lambda c: c["key"], reverse=rate_descending(sort))
	return out


def rate_counts(loader: Loader, hidden=()) -> dict:
	"""``{"all", "open", "parked"}`` of the person's Rate queue: everything, what the default view lists (newer than the
	``rate_park_days`` rule), and what sits behind the ``parked`` filter."""
	pool = _rate_pool(loader, "all", hidden)
	today, days = today_cairo(), int(rule_service.get_rule("rate_park_days"))
	parked = sum(1 for c in pool if _parked(c, today, days))
	return {"all": len(pool), "open": len(pool) - parked, "parked": parked}


def sent_back_mine(loader: Loader) -> int:
	"""How many of the caller's pieces were sent back: stage To edit, not parked, and the current version's outcome is Fix
	(``derived.waiting_for`` says ``creator``; the "sent back" line of Today)."""
	rows = get_all(
		"Studio Piece",
		filters={"stage": "To edit", "archived": ["!=", 1]},
		fields=["name", "format", "assignee", "assignee_team", "current_version", "stage", "parked", "ad_decision"],
	)
	rows = [r for r in rows if not r.get("parked")]
	have = set(loader.roles)  # the Today role is the highest one held: lead, then creator, then story lead
	creator = actor.CREATOR in have and actor.LEAD not in have
	story = actor.STORY_LEAD in have and actor.CREATOR not in have and actor.LEAD not in have
	rows = [r for r in rows if derived.piece_is_mine(r, loader.me, creator, story)]
	versions = bulk("Studio Version", [r.get("current_version") for r in rows], ["review_outcome", "is_current"])
	return sum(
		1
		for r in rows
		if derived.waiting_for(r.get("stage"), (versions.get(r.get("current_version")) or {}).get("review_outcome"), True, r.get("ad_decision")) in ("creator", "maker")
	)


def waiting_for_me(loader: Loader, founder: bool, to_approve=0, decisions=0, ideas=0, sent_back=None) -> int:
	"""What waits on the caller, for the badge of the Review tab: the founder's three queues (approve, decisions, ideas), a
	person's own pieces that were sent back. Rate is never in it (restructure C, decision 2). Nobody else (the script user)
	has anything waiting."""
	if founder:
		return int(to_approve) + int(decisions) + int(ideas)
	if not set(loader.roles).intersection((actor.LEAD, actor.CREATOR, actor.STORY_LEAD)):
		return 0
	return int(sent_back_mine(loader) if sent_back is None else sent_back)


def counts(exclude_format=None) -> dict:
	hidden = hide.parse(exclude_format)
	loader = Loader()
	founder = actor.is_founder(loader.roles)
	to_approve = len(awaiting_versions(hidden=hidden)) if founder else 0  # the same query as the to_approve list
	decisions = frappe.db.count("Studio Decision", {"status": "Open"}) if founder else 0
	ideas = frappe.db.count("Studio Idea", {"status": "Open"}) if founder else 0
	unread = frappe.db.count(
		"Notification Log", {"for_user": loader.user, "read": 0, "studio_event": ["is", "set"]}
	)
	rule_service.preload()
	rate = rate_counts(loader, hidden)
	return {
		"to_approve": int(to_approve),
		"decisions": int(decisions or 0),
		"ideas": int(ideas or 0),
		"to_rate": rate["all"],
		"unread_notifications": int(unread or 0),
		"total": int(to_approve) + int(decisions or 0) + int(ideas or 0),
		"waiting_for_me": waiting_for_me(loader, founder, int(to_approve), int(decisions or 0), int(ideas or 0)),
		"rate_open": rate["open"],
	}


def rate_page(loader: Loader, kind, hidden, n, after=None, **asks) -> tuple[list[dict], str | None, int]:
	"""``(page, next cursor, total)`` of the Rate queue: ``rate_candidates(**asks)`` paged by ``n`` after the cursor."""
	cands = rate_candidates(loader, kind, hidden, **asks)
	total = len(cands)
	if after:
		_, last = paging.decode_cursor(after)
		desc = rate_descending(asks.get("sort"))
		cands = [c for c in cands if (c["key"] < last if desc else c["key"] > last)]
	page = cands[:n]
	nxt = paging.encode_cursor("rate", page[-1]["key"]) if len(cands) > n and page else None
	return page, nxt, total


def rate_cards(loader: Loader, page) -> list[dict]:
	"""``[RateCard]`` for rate candidates (one read of each kind of row, whatever the page holds)."""
	versions = [c["name"] for c in page if c["target_type"] == "version"]
	version_rows = (
		{
			r["name"]: r
			for r in get_all(
				"Studio Version", filters={"name": ["in", versions]}, fields=version_wire.VERSION_FIELDS
			)
		}
		if versions
		else {}
	)
	piece_rows = bulk("Studio Piece", [r["piece"] for r in version_rows.values()], piece_wire.PIECE_FIELDS)
	version_wires = {w["id"]: w for w in loader.versions(list(version_rows.values()), piece_rows=piece_rows)}
	summaries = {w["id"]: w for w in loader.piece_summaries(list(piece_rows.values()))}
	asset_names = [c["name"] for c in page if c["target_type"] == "asset"]
	asset_rows = (
		get_all("Studio Asset", filters={"name": ["in", asset_names]}, fields=asset_wire.FIELDS)
		if asset_names
		else []
	)
	asset_wires = {w["id"]: w for w in assets_api.hydrate(asset_rows)}
	items = []
	for c in page:
		if c["target_type"] == "version":
			v = version_wires.get(c["name"])
			if v is None:
				continue
			items.append(
				{
					"target_type": "version",
					"version": v,
					"asset": None,
					"piece": summaries.get(v["piece"]["id"]),
				}
			)
		else:
			a = asset_wires.get(c["name"])
			if a is not None:
				items.append({"target_type": "asset", "version": None, "asset": a, "piece": None})
	return items


def to_rate(
	limit=None, after=None, kind=None, exclude_format=None, batch=None, format=None, sort=None,
	rated_by_me=False, parked=False, deferred=False,
) -> dict:
	"""``Page<RateCard>``: what the caller has not rated. Restructure C: ``batch``, ``format`` and ``sort`` narrow and order
	it; ``rated_by_me`` lists what they already rated; ``deferred`` what they parked with ``versions.rate_defer``; creatives
	older than the ``rate_park_days`` rule are left out of the default view and listed by ``parked`` (nothing is deleted)."""
	hidden = hide.parse(exclude_format)
	kind = kind or "all"
	if kind not in KINDS:
		raise StudioValidationError("kind must be version, asset or all.", field="kind")
	if format not in (None, "") and format not in content.FORMATS:
		raise StudioValidationError("format must be one of: " + ", ".join(content.FORMATS) + ".", field="format")
	loader = Loader()
	n = paging.clamp_limit(limit)
	rule_service.preload()
	page, nxt, _total = rate_page(
		loader, kind, hidden, n, after,
		batch=batch or None, format=format or None, sort=sort, rated_by_me=bool(rated_by_me),
		deferred=bool(deferred), parked=bool(parked) if not deferred else None,
	)  # fmt: skip
	return {"items": rate_cards(loader, page), "next": nxt}


def to_approve(limit=None, after=None, scope=None, exclude_format=None, campaign=None) -> dict:
	"""``Page<ApproveCard>``: one card per version. ``scope`` ``waiting`` (the default): versions waiting for the
	founder's yes, oldest wait first. ``approved``: versions he approved that go out in the next 7 days, earliest slot
	first. The cursor is the last card's sort key plus its version id."""
	hidden = hide.parse(exclude_format)
	scope = (scope or "waiting").strip().lower()
	if scope not in SCOPES:
		raise StudioValidationError("scope must be waiting or approved.", field="scope")
	n = paging.clamp_limit(limit)
	rule_service.preload()
	loader = Loader(memo=True)
	pieces_in_scope: dict[str, dict] = {}
	queue = approve_queue(pieces_in_scope, hidden) if scope == "waiting" else approved_queue(pieces_in_scope, hidden=hidden)
	if campaign:  # contract 1.22: the pieces of one campaign
		queue = [q for q in queue if (pieces_in_scope.get(q["version"]["piece"]) or {}).get("campaign") == campaign]
	total = len(queue)
	start = 0
	if after:
		at, name = paging.decode_cursor(after)
		start = next((i for i, q in enumerate(queue) if _cursor_key(scope, q) > (at, name)), total)
	page = queue[start : start + n]
	nxt = paging.encode_cursor(*_cursor_key(scope, page[-1])) if start + n < total and page else None
	version_rows = [q["version"] for q in page]
	piece_rows = {v["piece"]: pieces_in_scope[v["piece"]] for v in version_rows}
	loader.seed_bulk("Studio Piece", piece_wire.PIECE_FIELDS, piece_rows.values())
	loader.seed_bulk("Studio Version", version_wire.VERSION_FIELDS, version_rows)  # the pieces' current versions
	loader.load_verdicts(list(piece_rows), [v["name"] for v in version_rows])
	loader.load_posts(list(piece_rows), [v["name"] for v in version_rows], [p.get("next_post") for p in piece_rows.values()])
	versions = {w["id"]: w for w in loader.versions(version_rows, piece_rows=piece_rows)}
	summaries = {w["id"]: w for w in loader.piece_summaries(list(piece_rows.values()), with_paid=True)}
	listed = {v["name"] for v in version_rows}
	post_rows = [  # the dated, still open posts of the listed versions, earliest slot first
		r
		for r in loader.loaded_posts()
		if r.get("studio_version") in listed and r.get("status") in POST_OPEN and r.get("slot_time")
	]
	posts: dict[str, list] = {}
	rows_of: dict[str, list] = {}
	for row, wire in zip(post_rows, loader.post_summaries(post_rows), strict=False):
		posts.setdefault(row["studio_version"], []).append(wire)
		rows_of.setdefault(row["studio_version"], []).append(row)
	by_piece_posts: dict[str, list] = {}
	for r in loader.loaded_posts():
		by_piece_posts.setdefault(r.get("studio_piece"), []).append(r)
	all_facts = lifecycle_facts.load_facts_many([q["version"]["piece"] for q in page], reader=loader)  # one read per kind, not per card
	items = []
	for i, q in enumerate(page):
		v = q["version"]
		version = versions[v["name"]]
		facts = all_facts[v["piece"]]
		report = pieces_api.gate_wire(gate_rules.gate_report(facts.get("version"), facts))
		approve = approval.approve_wire(facts["piece"], v, facts)
		reason = approval_flags.hard_yes_reason(piece_rows[v["piece"]], version["caption"])
		items.append(
			{
				"version": version,
				"piece": summaries[v["piece"]],
				"posts": posts.get(v["name"], []),
				"caption": version["caption"],
				"gate": report or {"ok": False, "version_id": v["name"], "caption_hash": None, "checks": [], "fails": []},
				**approve,
				"waiting_since": q["since"],
				"position": start + i + 1,
				"total": total,
				"needs_hard_yes": reason is not None,
				"hard_yes_reason": reason,
				"ran_as_trial": approval_flags.ran_as_trial(by_piece_posts.get(v["piece"], []), rows_of.get(v["name"], [])),
				"for_ads": for_ads(piece_rows[v["piece"]]),
				"group_label": words.line("inbox.group_ads") if for_ads(piece_rows[v["piece"]]) else None,
			}
		)
	return {"items": items, "next": nxt}
