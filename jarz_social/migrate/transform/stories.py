"""Story tasks to story pieces (DATA_MODEL 13.4): per task one Studio Piece, one Version v1 with frames, one Social Post.

Legacy ids are ``task:<id>`` on all three, so a story post and a Studio Actual with ``post_id = task:<id>`` meet.
"""

from __future__ import annotations

from jarz_social.migrate.common import Problems, Ref, blank, cairo_dt, cint, nn, owner_split, ref, slot, stamps, text
from jarz_social.migrate.transform.pieces import waived
from jarz_social.migrate.transform.posts import channel_fields
from jarz_social.services.studio import gate


def _state(t: dict, n_frames: int) -> str:
	if cint(t.get("done")):
		return "done"
	if cint(t.get("skipped")):
		return "skipped"
	return "open_frames" if n_frames else "open_empty"


STAGE = {"done": "Posted", "skipped": "Script", "open_frames": "Approved", "open_empty": "Script"}


def build(src, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	frames: dict[int, list[dict]] = {}
	for m in sorted(src.rows("st_task_media"), key=lambda x: (cint(x.get("task_id")), cint(x.get("ord")))):
		frames.setdefault(m.get("task_id"), []).append(m)
	docs = []
	for tid, t in ctx.story_tasks.items():
		lid = f"task:{tid}"
		fr = frames.get(tid, [])
		state = _state(t, len(fr))
		stage = STAGE[state]
		assignee, team, problem = owner_split(t.get("owner"), t.get("team"), ctx.people)
		if problem:
			P.add("st_task", tid, "owner_unknown", problem)
		st = slot(t.get("due"), t.get("time"))
		mode = "By system" if (cint(t.get("auto_post")) or team == "claude") else "By hand"
		if stage == "Approved" and gate.live_dated_post([{"status": "Draft", "slot_time": st, "posting_mode": mode}], lenient_hand=True):
			stage = "Scheduled"  # the story is Approved by its own rule and its hand-posted slot is live in the plan
		title = text(t.get("text")) or lid
		piece = {
			"doctype": "Studio Piece",
			"legacy_id": lid,
			"title": title[:140],
			"format": "story",
			"use": "Stories only",
			"stage": stage,
			"assignee": assignee,
			"assignee_team": team,
			"source_key": nn(text(t.get("src_key"))),
			"legacy_gate_waived": waived(stage),
			"archived": 0,
		}
		if state == "skipped":
			reason = text(t.get("note")) or "Skipped in the old Studio (no reason recorded)"
			piece.update(archived=1, parked=reason if reason.startswith("Won't post") else f"Won't post: {reason}",
			             parked_by="migration", parked_at=cairo_dt(t.get("created")))  # fmt: skip
		piece.update(stamps(t, "created", "created"))
		docs.append(piece)

		vref = None
		if fr:
			rows = []
			for m in fr:
				mid = text(m.get("media_id"))
				tgt = ctx.item_target(mid)
				if tgt is None or tgt[0] != "asset":
					P.add("st_task_media", f"{tid}:{mid}", "frame_not_an_asset", f"file {mid!r} is missing or is a piece version; frame skipped")
					continue
				status = text(m.get("status"))
				if status not in ("posted", "skipped"):
					status = ""
				by = text(m.get("set_by"))
				row = {"asset": tgt[1], "status": status or None, "reason": nn(text(m.get("reason"))),
				       "set_by": ref("Studio Person", by) if by in ctx.people else None, "set_at": cairo_dt(m.get("set_at"))}  # fmt: skip
				if status == "skipped" and not row["reason"]:
					row["reason"] = "Skipped (no reason recorded)"
				rows.append(row)
			if rows:
				vref = Ref("Studio Version", lid)
				v = {
					"doctype": "Studio Version",
					"legacy_id": lid,
					"piece": Ref("Studio Piece", lid),
					"version_no": 1,
					"kind": "story",
					"title": title[:140],
					"frames": rows,
					"rating_open": 0,
					"hidden": 0,
					"locked": 1 if state == "done" else 0,
				}
				if state == "done":
					v["review_outcome"] = "Approved"
				v.update(stamps(t, "created", "created"))
				docs.append(v)
		elif state == "done":
			P.add("st_task", tid, "story_done_no_frames", "story marked done but has no frames; piece Posted with no version")

		if st is None:
			P.add("st_task", tid, "story_no_due", "story task has no due date; no post created")
			continue
		post = {
			"doctype": "Social Post",
			"legacy_id": lid,
			"title": title[:140],
			"slot_time": st,
			"studio_piece": Ref("Studio Piece", lid),
			"studio_version": vref,
			"studio_channel": "Story",
			"posting_mode": mode,
			"assignee": assignee,
			"assignee_team": team,
			"studio_note": nn(text(t.get("note"))),
			"status": "Draft",
			"workflow_state": "Draft",
		}
		post.update(channel_fields("Story"))
		if state == "done":
			by = text(t.get("done_by"))
			post.update(status="Published", workflow_state="Published", published_at=cairo_dt(t.get("done_at")), posted_by=nn(by), posted_how="hand" if by else None)
		elif state == "skipped":
			post.update(status="Cancelled", workflow_state="Cancelled", skip_reason=text(t.get("note")) or "Skipped in the old Studio (no reason recorded)")
		post.update(stamps(t, "created", "created"))
		docs.append(post)
	return docs, P.items
