"""Feed goes everywhere (API_CONTRACT 1.12): every feed post (Feed reel, Feed static, Feed carousel) that has not gone out and is
not cancelled gets the TikTok part (``post_to_tiktok`` 1), once per piece. A trial reel and a story keep their own targets;
Facebook stays off.

``post_to_tiktok`` and ``tiktok_status`` are not in ``HASH_FIELDS``, so no approval changes. Idempotent: a post that has
the part is not selected again. The rule is ``post_rules.plan_feed_tiktok``.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import post_rules

FIELDS = [
	"name", "studio_piece", "studio_channel", "status", "slot_time", "post_to_tiktok", "tiktok_status", "tiktok_publish_id",
]  # fmt: skip


def execute():
	rows = frappe.get_all(
		"Social Post",
		filters={"studio_channel": ["in", [*post_rules.FEED_CHANNELS, *post_rules.IG_TIKTOK_CHANNELS, "TikTok"]]},
		fields=FIELDS,
		limit_page_length=0,
	)
	plan = post_rules.plan_feed_tiktok([dict(r) for r in rows])
	for name, status in plan:
		frappe.db.set_value("Social Post", name, {"post_to_tiktok": 1, "tiktok_status": status}, update_modified=False)
	frappe.db.commit()
	print(f"feed_everywhere: {len(plan)} feed post(s) got the TikTok part")
