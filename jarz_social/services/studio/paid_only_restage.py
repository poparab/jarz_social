"""Re-run the To edit to In review rule for Paid only pieces, and nothing else.

A Paid only piece has no organic post, so before the ``no_slot`` fix it could never pass the In review gate and sat in
To edit. The stage rule runs on writes only (no schedule), so pieces already stuck need one nudge after the deploy.

Bench use (idempotent; ``dry_run`` first)::

	bench --site <site> execute jarz_social.services.studio.paid_only_restage.run --kwargs "{'dry_run': 1}"
	bench --site <site> execute jarz_social.services.studio.paid_only_restage.run

Only a piece with ``use == "Paid only"`` at To edit, neither parked, archived nor Rejected, whose derived stage is In review
moves. Every other piece and every other move is left alone.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import lifecycle

PIECE = "Studio Piece"
USE = "Paid only"


def candidates() -> list[str]:
	return frappe.get_all(
		PIECE,
		filters={"use": USE, "stage": "To edit", "archived": ["!=", 1], "parked": ["is", "not set"]},
		pluck="name",
		limit_page_length=0,
	)


def run(dry_run=0) -> dict:
	"""``{"checked", "moved": [names], "dry_run"}``. A second run moves nothing."""
	names = candidates()
	moved = []
	for name in names:
		check = lifecycle.verify_stage(name)  # read-only
		if not check or check["derived"] != "In review":
			continue
		if not int(dry_run or 0):
			lifecycle.restage(name)
		moved.append(name)
	if not int(dry_run or 0):
		frappe.db.commit()
	return {"checked": len(names), "moved": moved, "dry_run": int(bool(int(dry_run or 0)))}
