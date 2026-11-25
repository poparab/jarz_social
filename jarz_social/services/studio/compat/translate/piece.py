"""Studio Piece (+ script lines, flavours) <-> the old ``st_piece`` row (``st/pieces``, ``st/piece``, cx items)."""

from __future__ import annotations

from jarz_social.services.studio.compat.translate._c import Ctx, day, nz, utc

OLD_STAGES = ["Idea", "Script", "To shoot", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read"]
AUTO_STAGES = ["Scheduled", "Posted", "Read"]


def piece_id(doc, ctx: Ctx = None):
	return doc.get("legacy_id") or doc.get("name")


def script_lines(doc) -> list[dict]:
	rows = sorted(doc.get("script_lines") or [], key=lambda r: r.get("idx") or 0)
	return [{"lang": r.get("lang"), "t": nz(r.get("t")), "line": r.get("line") or ""} for r in rows]


def flavour_ids(doc, ctx: Ctx) -> list[str]:
	out = [ctx.old("Studio Flavour", r.get("flavour")) for r in (doc.get("flavours") or [])]
	return [f for f in out if f]


def verdict_short(v: dict | None):
	if not v:
		return None
	return {
		"verdict": v.get("verdict"), "phase": v.get("phase"), "sell": v.get("sell"), "pct": v.get("pct"),
		"stale": 1 if v.get("stale") else 0, "batch": nz(v.get("batch")), "at": day(v.get("judged_on")),
	}  # fmt: skip


def piece_row(doc: dict, ctx: Ctx) -> dict:
	owner, owner_name, team = ctx.owner(doc.get("assignee"), doc.get("assignee_team"))
	name = doc.get("name")
	row = {
		"id": piece_id(doc), "key": nz(doc.get("source_key")), "title": nz(doc.get("title")), "title_ar": nz(doc.get("title_ar")),
		"fmt": doc.get("format") or "reel", "use": nz(doc.get("use")), "series": nz(doc.get("series")),
		"persona": nz(doc.get("persona")), "situation": nz(doc.get("situation")), "layer": nz(doc.get("layer")),
		"level": doc.get("level"), "no_flavour": 1 if doc.get("no_flavour") else 0,
		"launch_id": ctx.old("Studio Moment", doc.get("launch")), "stage": doc.get("stage") or "Idea",
		"parked": nz(doc.get("parked")), "parked_by": nz(doc.get("parked_by")), "parked_at": utc(doc.get("parked_at")),
		"owner": owner, "ownerName": owner_name, "team": team, "route": nz(doc.get("route")), "lane": nz(doc.get("lane")),
		"batch": nz(doc.get("batch")), "script_len": nz(doc.get("script_len")), "script_opening": nz(doc.get("script_opening")),
		"script_screen_ar": nz(doc.get("script_screen_ar")), "script_screen_en": nz(doc.get("script_screen_en")),
		"script_block": nz(doc.get("script_block")), "script_holds": nz(doc.get("script_holds")),
		"script_notes": nz(doc.get("script_notes")), "own_text": nz(doc.get("own_text")), "ad_copy": nz(doc.get("ad_copy")),
		"note": nz(doc.get("note")), "flag": nz(doc.get("flag")), "why": nz(doc.get("why")), "score": nz(doc.get("score")),
		"paid_state": nz(doc.get("paid_state")), "archived": 1 if doc.get("archived") else 0,
		"flavours": flavour_ids(doc, ctx), "created": utc(doc.get("creation")), "updated": utc(doc.get("modified")),
	}  # fmt: skip
	row["verdict"] = verdict_short((getattr(ctx, "verdicts_of", {}) or {}).get(name))
	row["next_post"] = (getattr(ctx, "next_post_of", {}) or {}).get(name)
	return row


def verdict_row(v: dict, ctx: Ctx) -> dict:
	fixes = [f.get("fix") if isinstance(f, dict) else f for f in (v.get("fixes") or [])]
	return {
		"id": v.get("legacy_id") or v.get("name"), "piece_id": ctx.old("Studio Piece", v.get("piece")), "verdict": v.get("verdict"),
		"phase": v.get("phase"), "sell": v.get("sell"), "pct": v.get("pct"), "conf": nz(v.get("conf")),
		"at": day(v.get("judged_on")), "batch": nz(v.get("batch")), "why": nz(v.get("why")), "stops": nz(v.get("stops")),
		"fixes": [f for f in fixes if f], "stale": 1 if v.get("stale") else 0, "by": nz(v.get("judged_by")),
		"created": utc(v.get("creation")),
	}  # fmt: skip


def piece_full(doc: dict, ctx: Ctx) -> dict:
	"""The ``st/piece`` object: the row plus script lines, verdicts, posts, versions and the machine gate."""
	row = piece_row(doc, ctx)
	name = doc.get("name")
	row["script_lines"] = script_lines(doc)
	row["verdicts"] = [verdict_row(v, ctx) for v in (getattr(ctx, "verdict_rows_of", {}) or {}).get(name, [])]
	row["posts"] = (getattr(ctx, "posts_of", {}) or {}).get(name, [])
	row["versions"] = (getattr(ctx, "versions_of", {}) or {}).get(name, [])
	row["media"] = [m for v in row["versions"] for m in v.get("media", [])]
	gate = (getattr(ctx, "gate_of", {}) or {}).get(name)
	if gate is not None:
		row["gate"] = gate
	for k in ("ads", "refs", "shoots", "shots", "tasks", "changes"):
		row[k] = (getattr(ctx, k + "_of", {}) or {}).get(name, [])
	return row
