"""One post, two platforms: fold each not-yet-published TikTok twin (Studio channel TikTok) into the Instagram post of the
same piece, and cancel the twin ("merged into <post>"; nothing is deleted).

The Instagram post gets the TikTok part (``post_to_tiktok`` 1; a static or carousel is by hand). A twin with no
Instagram post of its piece that has not gone out stays as it is. A piece goes to TikTok once, so only one Instagram post
per piece is the target. Idempotent: a cancelled twin is not a twin any more.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import post_rules

FIELDS = ["name", "studio_piece", "studio_channel", "status", "slot_time", "post_to_tiktok", "tiktok_status"]


def execute():
	rows = frappe.get_all(
		"Social Post",
		filters={"studio_piece": ["is", "set"], "studio_channel": ["in", ["TikTok", *post_rules.IG_TIKTOK_CHANNELS]]},
		fields=FIELDS,
		limit_page_length=0,
	)
	rows = [dict(r) for r in rows]
	by_name = {r["name"]: r for r in rows}
	folds, left = post_rules.plan_folds(rows)
	for twin, target in folds:
		t = by_name[target]
		frappe.db.set_value(
			"Social Post",
			target,
			{
				"post_to_tiktok": 1,
				"tiktok_status": post_rules.tiktok_status_for(t["studio_channel"], 1, t.get("tiktok_status")),
			},
			update_modified=False,
		)
		frappe.db.set_value(
			"Social Post",
			twin,
			{
				"status": "Cancelled",
				"workflow_state": "Cancelled",
				"skip_reason": f"merged into {target}",
				"publish_lock": "",
				"studio_fail_kind": "",
			},
		)
	frappe.db.commit()
	if left:
		frappe.log_error(
			title="TikTok twins left as they are",
			message=f"{len(left)} TikTok post(s) have no unpublished Instagram post of their piece: " + ", ".join(left[:50]),
		)
