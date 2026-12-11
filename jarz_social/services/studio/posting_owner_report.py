"""Who posts what: a read-only report of the posts that break the 11 Dec 2026 rule (videos By system; statics, carousels
and trial-share Feed reels By hand with a named person).

Lists, for posts still planned (Draft, Checked, Scheduled, Failed) with a slot from now on:

* ``hand_without_person``  By hand static, carousel or trial-share Feed reel with no named ``assignee`` (a team alone is not one)
* ``video_by_hand``        a video channel set to By hand that is not a trial share (the Studio should post it)
* ``stories_without_person``  a count only, never a block
* ``pieces_without_use``   pieces (not archived) whose ``use`` is blank; ``use`` is mandatory from creation, old rows are only listed

It never writes, on any site: ``dry_run`` is accepted for the bench convention and defaults to True; a False value changes
nothing. Production use (later, by the release chat)::

	bench --site frontend execute jarz_social.services.studio.posting_owner_report.run --kwargs "{'dry_run': True}"
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import post_rules

PLANNED = ("Draft", "Checked", "Scheduled", "Failed")
FIELDS = [
	"name", "title", "studio_channel", "slot_time", "status", "posting_mode", "assignee", "assignee_team", "post_how", "studio_note",
]  # fmt: skip


def decide(rows: Iterable[Mapping[str, Any]]) -> dict:
	"""Pure: sort the rows into the three answers. ``rows`` are planned posts from now on."""
	out = {"hand_without_person": [], "video_by_hand": [], "stories_without_person": 0}
	for r in rows:
		ch, mode = r.get("studio_channel"), r.get("posting_mode")
		item = {k: (str(r.get(k)) if k == "slot_time" else r.get(k)) for k in ("name", "title", "studio_channel", "slot_time", "assignee_team", "status")}
		if post_rules.needs_named_poster(ch, mode, r.get("assignee"), r.get("post_how"), r.get("studio_note")):
			out["hand_without_person"].append(item)
		elif ch == "Story" and mode == "By hand" and not r.get("assignee"):
			out["stories_without_person"] += 1
		elif ch in post_rules.VIDEO_CHANNELS and mode == "By hand" and not post_rules.is_trial_share(ch, r.get("post_how"), r.get("studio_note")):
			out["video_by_hand"].append(item)
	return out


def blank_use(rows: Iterable[Mapping[str, Any]]) -> list[dict]:
	"""Pure: the pieces with no ``use`` (name, title, stage)."""
	return [{"name": r.get("name"), "title": r.get("title"), "stage": r.get("stage")} for r in rows if not (r.get("use") or "").strip()]


def run(dry_run=True, now=None) -> dict:
	"""``{"dry_run", "hand_without_person", "video_by_hand", "stories_without_person", "pieces_without_use"}``. Read-only."""
	now = now or frappe.utils.now_datetime()
	rows = frappe.get_all(
		"Social Post",
		filters={"status": ["in", list(PLANNED)], "slot_time": [">=", now], "studio_channel": ["is", "set"]},
		fields=FIELDS, order_by="slot_time asc", limit_page_length=0,
	)  # fmt: skip
	out = decide([dict(r) for r in rows or ()])
	pieces = frappe.get_all("Studio Piece", filters={"archived": 0}, fields=["name", "title", "stage", "use"], limit_page_length=0)
	out["pieces_without_use"] = blank_use(pieces or ())
	out["dry_run"] = bool(dry_run) if not isinstance(dry_run, str) else dry_run.lower() not in ("0", "false")
	return out
