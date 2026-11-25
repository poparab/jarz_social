"""Logic behind the ``inbox`` endpoint group (API_CONTRACT 3.3): ``counts``, ``to_approve`` and ``to_rate``.

``counts.to_approve`` and the ``to_approve`` list read the same query (``awaiting_versions``), so the badge and
the swipe feed can never disagree.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio import actor, assets_api, derived, lifecycle_facts, paging, pieces_api
from jarz_social.services.studio import gate as gate_rules
from jarz_social.services.studio.wire import assets as asset_wire
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.lookups import bulk
from jarz_social.services.studio.timefmt import iso_dt
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.services.studio.wire import version as version_wire

KINDS = ("version", "asset", "all")
POST_OPEN = ("Draft", "Checked", "Scheduled", "Failed")  # a dated post that has not gone out and was not dropped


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


def awaiting_versions(pieces_out: dict | None = None) -> list[dict]:
	"""Current versions of pieces In review with no review outcome yet (``versions.awaiting_review``), as Studio
	Version rows (``version_wire.VERSION_FIELDS``). The one query behind ``counts.to_approve`` and
	``inbox.to_approve``. With ``pieces_out`` the piece rows are read whole (``piece_wire.PIECE_FIELDS``) and put there
	by name, so a caller that shows them needs no second read."""
	pieces = get_all(
		"Studio Piece",
		filters={"stage": "In review", "archived": ["!=", 1]},
		fields=piece_wire.PIECE_FIELDS if pieces_out is not None else ["name", "current_version"],
	)
	if pieces_out is not None:
		pieces_out.update({p["name"]: p for p in pieces})
	names = [p["current_version"] for p in pieces if p.get("current_version")]
	return [
		v for v in bulk("Studio Version", names, version_wire.VERSION_FIELDS).values()
		if v.get("is_current") and not v.get("review_outcome")
	]  # fmt: skip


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


def approve_queue(pieces_out: dict | None = None) -> list[dict]:
	"""``[{"version": row, "since": iso datetime}]``: what waits for the founder, the longest wait first."""
	rows = awaiting_versions(pieces_out)
	by_piece = {r["piece"]: r for r in rows}
	since = _waiting_since(list(by_piece), by_piece) if rows else {}
	queue = [{"version": r, "since": since[r["piece"]]} for r in rows]
	queue.sort(key=lambda q: (q["since"], q["version"]["name"]))
	return queue


# Inbox order: current versions first, then new uploads, then imported old creatives. The import stamps every old
# creative with the import day, so by date alone 900 of them would bury the versions that wait on the team.
_RATE_RANK_VERSION, _RATE_RANK_ASSET, _RATE_RANK_OLD = "2", "1", "0"


def rate_candidates(loader: Loader, kind="all") -> list[dict]:
	"""Rows the caller has not rated yet, versions first, then assets, old creatives last, newest first within each:
	``{"target_type", "name", "key"}``; ``key`` sorts and is the cursor (``rank|creation|name``). An asset with no file
	has nothing to look at and is left out."""
	out: list[dict] = []
	rated = _rated_by(loader.me)
	if kind in ("all", "version"):
		versions = get_all(
			"Studio Version",
			filters={"is_current": 1, "rating_open": 1, "hidden": ["!=", 1]},
			fields=["name", "piece", "is_current", "rating_open", "hidden", "creation"],
		)
		stages = {
			p["name"]: p.get("stage")
			for p in bulk("Studio Piece", [v["piece"] for v in versions], ["stage", "archived"]).values()
			if not p.get("archived")
		}
		rateable = [
			v for v in versions if v["piece"] in stages and derived.is_rateable_version(v, stages[v["piece"]])
		]
		mine = rated["version"]
		for name in derived.waiting_for_rating([v["name"] for v in rateable], mine):
			v = next(x for x in rateable if x["name"] == name)
			out.append(
				{
					"target_type": "version",
					"name": name,
					"key": f"{_RATE_RANK_VERSION}|{v.get('creation')!s}|{name}",
				}
			)
	if kind in ("all", "asset"):
		assets = get_all(
			"Studio Asset",
			filters={"rating_open": 1, "hidden": ["!=", 1], "archived": ["!=", 1]},
			fields=["name", "kind", "media", "rating_open", "hidden", "archived", "creation"],
		)
		rateable = [a for a in assets if a.get("media") and derived.is_rateable_asset(a, "all")]
		mine = rated["asset"]
		for name in derived.waiting_for_rating([a["name"] for a in rateable], mine):
			a = next(x for x in rateable if x["name"] == name)
			rank = _RATE_RANK_OLD if a.get("kind") == "Old creative" else _RATE_RANK_ASSET
			out.append({"target_type": "asset", "name": name, "key": f"{rank}|{a.get('creation')!s}|{name}"})
	out.sort(key=lambda c: c["key"], reverse=True)
	return out


def counts() -> dict:
	loader = Loader()
	founder = actor.is_founder(loader.roles)
	to_approve = len(awaiting_versions()) if founder else 0  # the same query as the to_approve list
	decisions = frappe.db.count("Studio Decision", {"status": "Open"}) if founder else 0
	ideas = frappe.db.count("Studio Idea", {"status": "Open"}) if founder else 0
	unread = frappe.db.count(
		"Notification Log", {"for_user": loader.user, "read": 0, "studio_event": ["is", "set"]}
	)
	return {
		"to_approve": int(to_approve),
		"decisions": int(decisions or 0),
		"ideas": int(ideas or 0),
		"to_rate": len(rate_candidates(loader)),
		"unread_notifications": int(unread or 0),
		"total": int(to_approve) + int(decisions or 0) + int(ideas or 0),
	}


def to_rate(limit=None, after=None, kind=None) -> dict:
	kind = kind or "all"
	if kind not in KINDS:
		raise StudioValidationError("kind must be version, asset or all.", field="kind")
	loader = Loader()
	n = paging.clamp_limit(limit)
	cands = rate_candidates(loader, kind)
	if after:
		_, last = paging.decode_cursor(after)
		cands = [c for c in cands if c["key"] < last]
	page = cands[:n]
	nxt = paging.encode_cursor("rate", page[-1]["key"]) if len(cands) > n and page else None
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
	return {"items": items, "next": nxt}


def to_approve(limit=None, after=None) -> dict:
	"""``Page<ApproveCard>``: one card per waiting version, oldest wait first. The cursor is the last card's
	waiting time plus its version id."""
	n = paging.clamp_limit(limit)
	rule_service.preload()
	loader = Loader(memo=True)
	pieces_in_review: dict[str, dict] = {}
	queue = approve_queue(pieces_in_review)
	total = len(queue)
	start = 0
	if after:
		at, name = paging.decode_cursor(after)
		start = next((i for i, q in enumerate(queue) if (q["since"], q["version"]["name"]) > (at, name)), total)
	page = queue[start : start + n]
	nxt = paging.encode_cursor(page[-1]["since"], page[-1]["version"]["name"]) if start + n < total and page else None
	version_rows = [q["version"] for q in page]
	piece_rows = {v["piece"]: pieces_in_review[v["piece"]] for v in version_rows}
	loader.seed_bulk("Studio Piece", piece_wire.PIECE_FIELDS, piece_rows.values())
	loader.seed_bulk("Studio Version", version_wire.VERSION_FIELDS, version_rows)  # the pieces' current versions
	loader.load_verdicts(list(piece_rows), [v["name"] for v in version_rows])
	loader.load_posts(list(piece_rows), [v["name"] for v in version_rows], [p.get("next_post") for p in piece_rows.values()])
	versions = {w["id"]: w for w in loader.versions(version_rows, piece_rows=piece_rows)}
	summaries = {w["id"]: w for w in loader.piece_summaries(list(piece_rows.values()))}
	waiting = {v["name"] for v in version_rows}
	post_rows = [  # the dated, still open posts of the waiting versions, earliest slot first
		r
		for r in loader.loaded_posts()
		if r.get("studio_version") in waiting and r.get("status") in POST_OPEN and r.get("slot_time")
	]
	posts: dict[str, list] = {}
	for row, wire in zip(post_rows, loader.post_summaries(post_rows), strict=False):
		posts.setdefault(row["studio_version"], []).append(wire)
	all_facts = lifecycle_facts.load_facts_many([q["version"]["piece"] for q in page], reader=loader)  # one read per kind, not per card
	items = []
	for i, q in enumerate(page):
		v = q["version"]
		version = versions[v["name"]]
		facts = all_facts[v["piece"]]
		report = pieces_api.gate_wire(gate_rules.gate_report(facts.get("version"), facts))
		items.append(
			{
				"version": version,
				"piece": summaries[v["piece"]],
				"posts": posts.get(v["name"], []),
				"caption": version["caption"],
				"gate": report or {"ok": False, "version_id": v["name"], "caption_hash": None, "checks": [], "fails": []},
				"waiting_since": q["since"],
				"position": start + i + 1,
				"total": total,
			}
		)
	return {"items": items, "next": nxt}
