"""One-time (API_CONTRACT 1.13): the founder and co-founder trial reels are rejected so they can never be used by chance.

PC-00272, PC-00273 and PC-00274 are the trial reels with the founder and the co-founder on camera. The founder will
never use them (Abdelrahman, 10 Dec 2026). Each gets the stage Rejected with the reason below; its unpublished posts are
Cancelled and its source Library files go to Retired (the 46 files are already Retired, so nothing more changes there).
Idempotent: a piece already Rejected, or not found, is skipped. The counts are printed and logged.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import rejected

PIECES = ("PC-00272", "PC-00273", "PC-00274")
REASON = "Founder / co-founder trial footage: never used (Abdelrahman, 10 Dec 2026)"


def plan(rows) -> list[str]:
	"""The pieces to reject: found, not archived, not Rejected yet."""
	by = {r["name"]: r for r in rows}
	return [n for n in PIECES if n in by and by[n].get("stage") != rejected.REJECTED and not by[n].get("archived")]


def execute():
	rows = frappe.get_all(
		"Studio Piece", filters={"name": ["in", list(PIECES)]}, fields=["name", "stage", "archived"], limit_page_length=0
	)
	todo = plan([dict(r) for r in rows])
	who = {"user": "Administrator", "roles": [actors.FOUNDER], "person": None}
	cancelled = retired = 0
	for name in todo:
		done = rejected.reject(name, REASON, who)
		cancelled += len(done["posts_cancelled"])
		retired += len(done["assets_retired"])
	frappe.db.commit()
	msg = f"reject_founder_trial_pieces: {len(todo)} piece(s) rejected, {cancelled} post(s) cancelled, {retired} file(s) retired"
	print(msg)
	frappe.logger().info(msg)
