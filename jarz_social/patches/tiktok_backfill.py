"""One post, two platforms, for posts that were imported before the rule applied: every Instagram post of a piece that has
not gone out and whose slot is in the future gets the TikTok part (``post_to_tiktok`` 1), once per piece (the first
Instagram post), never a story, never Facebook. A static or carousel takes the by-hand mark exactly as a new post does.

``post_to_tiktok`` and ``tiktok_status`` are not in ``HASH_FIELDS``, so approvals and the stored hashes are untouched.
Idempotent: a post that has the part is not selected again. The rule is ``post_rules.plan_tiktok_backfill``.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import post_rules
from jarz_social.services.studio.load import cairo_now

FIELDS = [
	"name", "studio_piece", "studio_channel", "status", "slot_time", "post_to_tiktok",
	"tiktok_status", "tiktok_publish_id", "ig_media_id", "posted_how",
]  # fmt: skip


def execute():
	rows = frappe.get_all(
		"Social Post",
		filters={"studio_piece": ["is", "set"], "studio_channel": ["in", list(post_rules.IG_TIKTOK_CHANNELS)]},
		fields=FIELDS,
		limit_page_length=0,
	)
	plan = post_rules.plan_tiktok_backfill([dict(r) for r in rows], cairo_now())
	for name, status in plan:
		frappe.db.set_value("Social Post", name, {"post_to_tiktok": 1, "tiktok_status": status}, update_modified=False)
	frappe.db.commit()
	frappe.logger().info(f"tiktok_backfill: {len(plan)} post(s) got the TikTok part")
