"""Studio Task <-> the old ``st_task`` row."""

from __future__ import annotations

from jarz_social.services.studio.compat.translate._c import Ctx, day, hhmm, nz, old_int, utc


def task_id(doc):
	return old_int(doc.get("legacy_id")) or doc.get("name")


def task_row(doc: dict, ctx: Ctx) -> dict:
	owner, owner_name, team = ctx.owner(doc.get("assignee"), doc.get("assignee_team"))
	return {
		"id": task_id(doc), "kind": doc.get("kind") or "todo", "text": nz(doc.get("text")), "owner": owner,
		"ownerName": owner_name, "team": team, "due": day(doc.get("due")), "time": hhmm(doc.get("due_time")),
		"done": 1 if doc.get("done") else 0, "skipped": 1 if doc.get("skipped") else 0,
		"done_by": nz(ctx.old("Studio Person", doc.get("done_by"))), "done_at": utc(doc.get("done_at")),
		"shoot_id": ctx.old("Studio Shoot", doc.get("shoot")), "piece_id": ctx.old("Studio Piece", doc.get("piece")),
		"post_id": ctx.old("Social Post", doc.get("post")), "src_key": nz(doc.get("src_key")), "note": nz(doc.get("note")),
		"ord": doc.get("sort_order") or 0.0, "archived": 1 if doc.get("archived") else 0, "auto_post": 0,
		"created": utc(doc.get("creation")), "created_by": "",
	}  # fmt: skip
