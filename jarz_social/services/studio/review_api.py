"""Logic behind the ``review`` endpoint group (API_CONTRACT 1.14, restructure C 3.2 and 5): ``review.queue`` and ``review.item``.

One workspace for everything that waits on a person: To approve, Decisions, Ideas and Rate. The first three are the
founder's and make "waiting for you" (the rail badge); Rate is counted on its own and never in that badge (decision 2).

``queue`` returns one page of one queue plus the counts of all four, so the chips and the badge need no second read.
``item`` returns what the middle and right columns need for one version, with the ids before and after it in the queue.
Both are reads; nothing here changes a document. Approve, send back and clear stay ``versions.approve``, ``versions.fix``
and ``versions.clear_review``.
"""

from __future__ import annotations

from datetime import datetime

import frappe

from jarz_social.services.studio import (
	actor,
	approval,
	approval_flags,
	content,
	derived,
	hide,
	inbox_api,
	lifecycle_facts,
	paging,
	pieces_api,
)
from jarz_social.services.studio import gate as gate_rules
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.errors import (
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioValidationError,
)
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.lookups import bulk
from jarz_social.services.studio.timefmt import iso_dt, parse_dt
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import version as version_wire

QUEUES = ("approve", "decisions", "ideas", "rate")
FOUNDER_QUEUES = ("approve", "decisions", "ideas")
APPROVE_SORTS = ("slot", "wait")
FAR = "9999-12-31T00:00:00"  # sorts after every real slot: a version with no dated post goes last


def _queue_name(queue, founder: bool, lead_approver: bool = False) -> str:
	queue = (queue or ("approve" if founder else "rate")).strip().lower()
	if queue not in QUEUES:
		raise StudioValidationError("queue must be approve, decisions, ideas or rate.", field="queue")
	if queue == "approve" and lead_approver:  # the Marketing Lead approves statics (21 Dec 2026)
		return queue
	if queue in FOUNDER_QUEUES and not founder:
		raise StudioNotPermittedError("Only the founder reviews this queue.")
	return queue


def _lead_approver(roles) -> bool:
	"""Not the founder, but approves some formats (the Marketing Lead: statics)."""
	return bool(actor.approve_formats(roles))


def approve_hidden(roles, hidden=()) -> tuple:
	"""The formats left out of the caller's approve queue: what the screen hides, plus, for anyone but the founder,
	every format the caller does not approve."""
	allowed = actor.approve_formats(roles)
	if allowed is None:
		return tuple(hidden or ())
	return tuple(sorted(set(hidden or ()) | {f for f in content.FORMATS if f not in allowed}))


def _wait_hours(since, now) -> int | None:
	dt = parse_dt(since)
	return None if dt is None else max(0, int((now - dt).total_seconds() // 3600))


# ---- counts ----------------------------------------------------------------------------------


def counts(loader: Loader, hidden=(), founder=None, approve=None) -> dict:
	"""``ReviewCounts``: the size of each queue and the badge. ``rate`` is what the default Rate view lists (newer than the
	``rate_park_days`` rule), ``rate_parked`` what sits behind the parked filter. ``waiting_for_me`` is approve, decisions
	and ideas for the founder, the caller's own sent-back pieces for anyone else; Rate is never in it."""
	founder = actor.is_founder(loader.roles) if founder is None else founder
	if founder:
		n_approve = len(inbox_api.awaiting_versions(hidden=hidden)) if approve is None else approve
	elif _lead_approver(loader.roles):  # the statics waiting; not in the badge (that stays the founder's three queues)
		n_approve = len(inbox_api.awaiting_versions(hidden=approve_hidden(loader.roles, hidden))) if approve is None else approve
	else:
		n_approve = 0
	n_decisions = frappe.db.count("Studio Decision", {"status": "Open"}) if founder else 0
	n_ideas = frappe.db.count("Studio Idea", {"status": "Open"}) if founder else 0
	rate = inbox_api.rate_counts(loader, hidden)
	return {
		"approve": int(n_approve),
		"decisions": int(n_decisions or 0),
		"ideas": int(n_ideas or 0),
		"rate": rate["open"],
		"rate_parked": rate["parked"],
		"waiting_for_me": inbox_api.waiting_for_me(loader, founder, n_approve if founder else 0, n_decisions or 0, n_ideas or 0),
	}


# ---- the approve queue -----------------------------------------------------------------------


def _approve_entries(loader: Loader, hidden, batch=None, format=None, flavour_id=None, sort=None, campaign=None) -> list[dict]:
	"""The founder's waiting versions as ``{"version": row, "piece": row, "since", "slot", "key"}`` in order: next slot first
	(a version with no dated post last), then the longest wait. ``sort="wait"`` puts the longest wait first."""
	pieces: dict[str, dict] = {}
	queue = inbox_api.approve_queue(pieces, hidden)
	if batch:
		queue = [q for q in queue if q["version"].get("batch") == batch]
	if format:
		queue = [q for q in queue if pieces[q["version"]["piece"]].get("format") == format]
	if campaign:  # contract 1.22: the pieces of one campaign
		queue = [q for q in queue if pieces[q["version"]["piece"]].get("campaign") == campaign]
	if flavour_id:
		linked = {
			r["parent"]
			for r in get_all("Studio Piece Flavour", filters={"flavour": flavour_id}, fields=["parent"], parent_doctype=pieces_api.PIECE)
		}
		queue = [q for q in queue if q["version"]["piece"] in linked]
	versions = [q["version"]["name"] for q in queue]
	loader.load_posts([q["version"]["piece"] for q in queue], versions)
	slots: dict[str, datetime] = {}
	for r in loader.loaded_posts():
		slot = parse_dt(r.get("slot_time"))
		v = r.get("studio_version")
		if slot is not None and v in versions and r.get("status") in inbox_api.POST_OPEN and (v not in slots or slot < slots[v]):
			slots[v] = slot
	out = []
	for q in queue:
		v = q["version"]
		slot = slots.get(v["name"])
		slot_key = slot.isoformat() if slot else FAR
		key = f"{q['since']}|{v['name']}" if sort == "wait" else f"{slot_key}|{q['since']}|{v['name']}"
		out.append({"version": v, "piece": pieces[v["piece"]], "since": q["since"], "slot": slot, "key": key})
	out.sort(key=lambda e: e["key"])
	return out


def _page_after(entries, after, n):
	"""``(page, next cursor)`` over entries ordered by ``key`` ascending."""
	start = 0
	if after:
		_, last = paging.decode_cursor(after)
		start = next((i for i, e in enumerate(entries) if e["key"] > last), len(entries))
	page = entries[start : start + n]
	nxt = paging.encode_cursor("review", page[-1]["key"]) if start + n < len(entries) and page else None
	return page, nxt


# ---- rows ------------------------------------------------------------------------------------


def _version_row(piece_row, summary, version_id, *, queue, since=None, slot=None, now, approve=None) -> dict:
	cur = summary.get("current_version") or {}
	verdict = summary.get("verdict") or {}
	return {
		**(approve or {}),
		"queue": queue,
		"kind": "version",
		"id": version_id,
		"title": summary["title"],
		"piece": summary,
		"version": cur if cur.get("id") == version_id else None,
		"asset": None,
		"waiting_for": summary.get("waiting_for"),
		"sell": verdict.get("sell"),
		"verdict": verdict.get("label"),
		"next_slot": iso_dt(slot),
		"waiting_since": iso_dt(since) if since else None,
		"wait_hours": _wait_hours(since, now) if since else None,
		"for_ads": inbox_api.for_ads(piece_row),
	}


def _approve_rows(loader: Loader, page) -> list[dict]:
	if not page:
		return []
	pieces = {e["piece"]["name"]: e["piece"] for e in page}
	versions = [e["version"] for e in page]
	loader.seed_bulk("Studio Piece", piece_wire.PIECE_FIELDS, pieces.values())
	loader.seed_bulk("Studio Version", version_wire.VERSION_FIELDS, versions)
	loader.load_verdicts(list(pieces), [v["name"] for v in versions])
	loader.load_posts(list(pieces), [v["name"] for v in versions])
	summaries = {s["id"]: s for s in loader.piece_summaries(list(pieces.values()), with_paid=True)}
	facts = lifecycle_facts.load_facts_many(list(pieces), reader=loader)  # one read per kind; the same facts Approve reads
	return [
		_version_row(
			e["piece"], summaries[e["piece"]["name"]], e["version"]["name"], queue="approve", since=e["since"], slot=e["slot"], now=loader.now,
			approve=approval.approve_wire(facts[e["piece"]["name"]]["piece"], e["version"], facts[e["piece"]["name"]]),
		)
		for e in page
	]


def _decision_rows(loader: Loader, after, n) -> tuple[list[dict], str | None]:
	rows = get_all("Studio Decision", filters={"status": "Open"}, fields=["name", "question", "waiting_since", "creation"])
	entries = sorted(
		({"row": r, "key": f"{iso_dt(r.get('waiting_since') or r.get('creation')) or ''}|{r['name']}"} for r in rows),
		key=lambda e: e["key"],
	)
	page, nxt = _page_after(entries, after, n)
	return [
		{
			"queue": "decisions", "kind": "decision", "id": e["row"]["name"], "title": e["row"].get("question") or e["row"]["name"],
			"piece": None, "version": None, "asset": None, "waiting_for": "founder", "sell": None, "verdict": None,
			"next_slot": None, "waiting_since": iso_dt(e["row"].get("waiting_since") or e["row"].get("creation")),
			"wait_hours": _wait_hours(e["row"].get("waiting_since") or e["row"].get("creation"), loader.now), "for_ads": False,
		}  # fmt: skip
		for e in page
	], nxt


def _idea_rows(loader: Loader, after, n) -> tuple[list[dict], str | None]:
	rows = get_all("Studio Idea", filters={"status": "Open"}, fields=["name", "title", "creation"])
	# newest first: the cursor key is the creation time, compared ascending on the negated order
	entries = sorted(
		({"row": r, "key": f"{iso_dt(r.get('creation')) or ''}|{r['name']}"} for r in rows), key=lambda e: e["key"], reverse=True
	)
	start = 0
	if after:
		_, last = paging.decode_cursor(after)
		start = next((i for i, e in enumerate(entries) if e["key"] < last), len(entries))
	page = entries[start : start + n]
	nxt = paging.encode_cursor("review", page[-1]["key"]) if start + n < len(entries) and page else None
	return [
		{
			"queue": "ideas", "kind": "idea", "id": e["row"]["name"], "title": e["row"].get("title") or e["row"]["name"],
			"piece": None, "version": None, "asset": None, "waiting_for": "founder", "sell": None, "verdict": None,
			"next_slot": None, "waiting_since": iso_dt(e["row"].get("creation")),
			"wait_hours": _wait_hours(e["row"].get("creation"), loader.now), "for_ads": False,
		}  # fmt: skip
		for e in page
	], nxt


def _rate_rows(loader: Loader, page) -> list[dict]:
	versions = [c["name"] for c in page if c["target_type"] == "version"]
	version_rows = (
		{r["name"]: r for r in get_all("Studio Version", filters={"name": ["in", versions]}, fields=version_wire.VERSION_FIELDS)}
		if versions
		else {}
	)
	piece_rows = bulk("Studio Piece", [r["piece"] for r in version_rows.values()], piece_wire.PIECE_FIELDS)
	summaries = {s["id"]: s for s in loader.piece_summaries(list(piece_rows.values()), with_paid=True)}
	briefs = loader.version_briefs(list(version_rows.values()), {n: p.get("stage") for n, p in piece_rows.items()})
	assets = {
		r["name"]: r
		for r in bulk("Studio Asset", [c["name"] for c in page if c["target_type"] == "asset"], ["title", "kind", "media", "creation"]).values()
	}
	media = loader.media([a.get("media") for a in assets.values()])
	out = []
	for c in page:
		if c["target_type"] == "version":
			v = version_rows.get(c["name"])
			if v is None:
				continue
			row = _version_row(piece_rows[v["piece"]], summaries[v["piece"]], v["name"], queue="rate", now=loader.now)
			row["version"] = briefs.get(v["name"])
			out.append(row)
		else:
			a = assets.get(c["name"])
			if a is None:
				continue
			out.append(
				{
					"queue": "rate", "kind": "asset", "id": a["name"], "title": a.get("title") or a["name"], "piece": None,
					"version": None, "asset": {"id": a["name"], "title": a.get("title") or a["name"], "kind": a.get("kind"), "media": media.get(a.get("media"))},
					"waiting_for": None, "sell": None, "verdict": None, "next_slot": None, "waiting_since": None,
					"wait_hours": None, "for_ads": False,
				}  # fmt: skip
			)
	return out


# ---- review.queue ----------------------------------------------------------------------------


def queue(
	queue=None, after=None, limit=None, sort=None, batch=None, format=None, flavour_id=None, exclude_format=None,
	rated_by_me=False, parked=False, campaign=None,
) -> dict:
	"""``ReviewQueue``: ``queue`` (the one asked for), ``items``, ``next``, ``counts`` (all four queues). ``approve`` is
	ordered by the next slot (soonest first), then the longest wait (``sort=wait``: the longest wait first). ``decisions``
	by the longest wait, ``ideas`` newest first. ``rate`` is ``inbox.to_rate`` (``sort``, ``batch``, ``format``,
	``flavour_id``, ``rated_by_me``, ``parked``) as rows."""
	hidden = hide.parse(exclude_format)
	loader = Loader(memo=True)
	founder = actor.is_founder(loader.roles)
	name = _queue_name(queue, founder, _lead_approver(loader.roles))
	n = paging.clamp_limit(limit)
	if format not in (None, "") and format not in content.FORMATS:
		raise StudioValidationError("format must be one of: " + ", ".join(content.FORMATS) + ".", field="format")
	rule_service.preload()
	approve_total = None
	if name == "approve":
		sort = None if sort in (None, "") else str(sort).strip().lower()
		if sort is not None and sort not in APPROVE_SORTS:
			raise StudioValidationError("sort must be slot or wait.", field="sort")
		entries = _approve_entries(loader, approve_hidden(loader.roles, hidden), batch or None, format or None, flavour_id or None, sort, campaign or None)
		approve_total = len(entries) if not (batch or format or flavour_id or campaign) else None
		page, nxt = _page_after(entries, after, n)
		items = _approve_rows(loader, page)
	elif name == "decisions":
		items, nxt = _decision_rows(loader, after, n)
	elif name == "ideas":
		items, nxt = _idea_rows(loader, after, n)
	else:
		page, nxt, _total = inbox_api.rate_page(
			loader, "all", hidden, n, after, batch=batch or None, format=format or None, flavour_id=flavour_id or None, sort=sort,
			rated_by_me=bool(rated_by_me), parked=bool(parked),
		)  # fmt: skip
		items = _rate_rows(loader, page)
	return {"queue": name, "items": items, "next": nxt, "counts": counts(loader, hidden, founder, approve_total)}


# ---- review.item -----------------------------------------------------------------------------


def _neighbours(loader: Loader, queue_name, version_id, hidden, **asks):
	"""``(position, total, prev id, next id)`` of the version in the queue; position is None when it is not in it."""
	if queue_name == "approve":
		ids = [e["version"]["name"] for e in _approve_entries(loader, hidden, asks.get("batch"), asks.get("format"), asks.get("flavour_id"), asks.get("sort"), asks.get("campaign"))]
	else:
		cands = inbox_api.rate_candidates(
			loader, "version", hidden, batch=asks.get("batch"), format=asks.get("format"), flavour_id=asks.get("flavour_id"),
			sort=asks.get("sort"), rated_by_me=bool(asks.get("rated_by_me")), parked=bool(asks.get("parked")),
		)  # fmt: skip
		ids = [c["name"] for c in cands]
	if version_id not in ids:
		return None, len(ids), None, None
	i = ids.index(version_id)
	return i + 1, len(ids), ids[i - 1] if i > 0 else None, ids[i + 1] if i + 1 < len(ids) else None


def item(
	version_id=None, queue=None, sort=None, batch=None, format=None, flavour_id=None, exclude_format=None, rated_by_me=False, parked=False,
	campaign=None,
) -> dict:
	"""``ReviewItem``: one read for the Review middle and right columns (replaces ``versions.get``, ``pieces.get``,
	the gate and ``calendar.post_get``): the version, its piece summary, the dated posts it carries, the newest final
	verdict, the machine gate problems, the comments count and the ids before and after it in the queue."""
	if not version_id:
		raise StudioValidationError("version_id is needed.", field="version_id")
	hidden = hide.parse(exclude_format)
	loader = Loader(memo=True)
	founder = actor.is_founder(loader.roles)
	name = _queue_name(queue, founder, _lead_approver(loader.roles))
	if name == "approve":
		hidden = approve_hidden(loader.roles, hidden)
	if name not in ("approve", "rate"):
		raise StudioValidationError("A version belongs to the approve or the rate queue.", field="queue")
	rows = get_all("Studio Version", filters={"name": version_id}, fields=version_wire.VERSION_FIELDS)
	if not rows:
		raise StudioNotFoundError()
	row = rows[0]
	rule_service.preload()
	piece_rows = get_all("Studio Piece", filters={"name": row["piece"]}, fields=piece_wire.PIECE_FIELDS)
	if not piece_rows:
		raise StudioNotFoundError()
	piece = piece_rows[0]
	loader.seed_bulk("Studio Piece", piece_wire.PIECE_FIELDS, piece_rows)
	loader.seed_bulk("Studio Version", version_wire.VERSION_FIELDS, rows)
	loader.load_verdicts([piece["name"]], [row["name"]])
	loader.load_posts([piece["name"]], [row["name"]], [piece.get("next_post")])
	version = loader.versions([row], piece_rows={piece["name"]: piece})[0]
	summary = loader.piece_summaries([piece], with_paid=True)[0]
	carried = [
		r
		for r in loader.loaded_posts()
		if r.get("studio_version") == row["name"] and r.get("status") != "Cancelled"
	]
	posts = loader.post_summaries(carried)
	report = None
	facts = lifecycle_facts.load_facts_many([piece["name"]], reader=loader)[piece["name"]]
	if row.get("is_current"):
		report = pieces_api.gate_wire(gate_rules.gate_report(facts.get("version"), facts))
	approve = approval.approve_wire(facts["piece"], row, facts)
	reason = approval_flags.hard_yes_reason(piece, version["caption"])
	since = None
	if version["waiting_for"] == "founder":
		since = inbox_api._waiting_since([piece["name"]], {piece["name"]: row}).get(piece["name"]) or None
	slots = sorted(parse_dt(p["slot_time"]) for p in carried if p.get("slot_time") and p.get("status") in inbox_api.POST_OPEN)
	position, total, prev_id, next_id = _neighbours(
		loader, name, row["name"], hidden, batch=batch or None, format=format or None, flavour_id=flavour_id or None, sort=sort,
		rated_by_me=rated_by_me, parked=parked, campaign=campaign or None,
	)  # fmt: skip
	return {
		"queue": name,
		"version": version,
		"piece": summary,
		"posts": posts,
		"caption": version["caption"],
		"verdict": version["verdict"],
		"gate": report,
		**approve,
		"comments_count": version["comments_count"],
		"waiting_for": version["waiting_for"],
		"waiting_since": since,
		"wait_hours": _wait_hours(since, loader.now) if since else None,
		"next_slot": iso_dt(slots[0]) if slots else None,
		"needs_hard_yes": reason is not None,
		"hard_yes_reason": reason,
		"for_ads": inbox_api.for_ads(piece),
		"position": position,
		"total": total,
		"prev_id": prev_id,
		"next_id": next_id,
	}
