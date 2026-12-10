"""One-time cleanup (API_CONTRACT 1.12): a piece at Approved, Scheduled or Posted follows its posts.

* a piece with a Published post is Posted (an Approved or Scheduled piece moves up);
* a Scheduled piece with no approved post that will go out is Approved;
* an Approved piece whose current version is Approved and that has an approved post that will go out is Scheduled;
* a Posted piece with no Published post at all is Scheduled or Approved by those two rules.

A piece at Read, a parked or an archived piece never moves. No post is changed: the derived status of a post shows what
still waits for approval. The counts of every kind of change are printed and logged. Idempotent: a second run changes
nothing. The rule is ``stage_rules.follow_posts``.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import stage_rules

POST_FIELDS = ["name", "studio_piece", "studio_version", "status", "slot_time", "posting_mode", "studio_fail_kind"]
PIECE_FIELDS = ["name", "stage", "current_version", "parked", "archived"]


def plan(pieces, posts, outcomes) -> list[tuple[str, str, str]]:
	"""``[(piece, old stage, new stage)]``. ``outcomes``: ``{version name: review outcome}``."""
	by_piece: dict = {}
	for p in posts:
		if p.get("studio_piece"):
			by_piece.setdefault(p["studio_piece"], []).append(p)
	out = []
	for pc in pieces:
		if pc.get("parked") or pc.get("archived"):
			continue
		cur = pc.get("current_version")
		new = stage_rules.follow_posts(pc.get("stage"), by_piece.get(pc["name"], []), cur, outcomes.get(cur))
		if new and new != pc.get("stage"):
			out.append((pc["name"], pc["stage"], new))
	return out


def counts(changes) -> dict:
	out: dict = {}
	for _name, old, new in changes:
		key = f"{old} -> {new}"
		out[key] = out.get(key, 0) + 1
	return out


def execute():
	pieces = frappe.get_all("Studio Piece", filters={"stage": ["in", list(stage_rules.FOLLOW_STAGES)]}, fields=PIECE_FIELDS, limit_page_length=0)
	posts = frappe.get_all("Social Post", filters={"studio_piece": ["in", [p["name"] for p in pieces]]}, fields=POST_FIELDS, limit_page_length=0) if pieces else []
	outcomes = {
		v["name"]: v.get("review_outcome")
		for v in frappe.get_all("Studio Version", filters={"piece": ["in", [p["name"] for p in pieces]]}, fields=["name", "review_outcome"], limit_page_length=0)
	}
	changes = plan([dict(p) for p in pieces], [dict(p) for p in posts], outcomes)
	for name, _old, new in changes:
		frappe.db.set_value("Studio Piece", name, "stage", new)  # modified moves, so the apps pick the new stage up
	frappe.db.commit()
	msg = f"restage_pieces_by_posts: {len(changes)} piece(s) changed {counts(changes)}"
	print(msg)
	frappe.logger().info(msg)
