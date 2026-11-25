"""Logic behind the ``inbox`` endpoint group, the read side the app needs first (API_CONTRACT 3.3): ``counts`` and
``to_rate``. ``to_approve`` is built with the approval package.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import actor, assets_api, derived, paging
from jarz_social.services.studio.wire import assets as asset_wire
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.lookups import bulk
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import version as version_wire

KINDS = ("version", "asset", "all")


def _rated_by(person, field) -> set[str]:
	if not person:
		return set()
	return {
		r[field]
		for r in get_all("Studio Rating", filters={"person": person, field: ["is", "set"]}, fields=[field])
	}


def awaiting_versions() -> list[dict]:
	"""Current versions of pieces In review with no review outcome yet (``versions.awaiting_review``)."""
	pieces = get_all(
		"Studio Piece",
		filters={"stage": "In review", "archived": ["!=", 1]},
		fields=["name", "current_version"],
	)
	names = [p["current_version"] for p in pieces if p.get("current_version")]
	return [
		v for v in bulk("Studio Version", names, ["is_current", "review_outcome", "piece"]).values()
		if v.get("is_current") and not v.get("review_outcome")
	]  # fmt: skip


def rate_candidates(loader: Loader, kind="all") -> list[dict]:
	"""Rows the caller has not rated yet, newest first: ``{"target_type", "name", "key"}``; ``key`` sorts and is the
	cursor (``creation|name``)."""
	out: list[dict] = []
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
		mine = _rated_by(loader.me, "version")
		for name in derived.waiting_for_rating([v["name"] for v in rateable], mine):
			v = next(x for x in rateable if x["name"] == name)
			out.append({"target_type": "version", "name": name, "key": f"{v.get('creation')!s}|{name}"})
	if kind in ("all", "asset"):
		assets = get_all(
			"Studio Asset",
			filters={"rating_open": 1, "hidden": ["!=", 1], "archived": ["!=", 1]},
			fields=["name", "kind", "rating_open", "hidden", "archived", "creation"],
		)
		rateable = [a for a in assets if derived.is_rateable_asset(a, "all")]
		mine = _rated_by(loader.me, "asset")
		for name in derived.waiting_for_rating([a["name"] for a in rateable], mine):
			a = next(x for x in rateable if x["name"] == name)
			out.append({"target_type": "asset", "name": name, "key": f"{a.get('creation')!s}|{name}"})
	out.sort(key=lambda c: c["key"], reverse=True)
	return out


def counts() -> dict:
	loader = Loader()
	founder = actor.is_founder(loader.roles)
	to_approve = len(awaiting_versions()) if founder else 0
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
