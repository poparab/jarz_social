"""Social Post <-> the old ``st_post`` row (``st/calendar`` posts, ``st/posts``, ``st/posted-pieces``)."""

from __future__ import annotations

from jarz_social.services.studio.compat.translate._c import Ctx, cairo_iso, nz, utc

OLD_STATUS = {
	"Draft": "planned", "Checked": "planned", "Scheduled": "planned", "Publishing": "planned", "Failed": "planned",
	"Published": "posted", "Cancelled": "skipped",
}  # fmt: skip
WHERE = {
	"Feed reel": "feed",
	"Trial reel": "trial",
	"Feed static": "feed",
	"Feed carousel": "feed",
	"Story": "story",
	"TikTok": "tiktok",
}


def post_id(doc, ctx: Ctx = None):
	return doc.get("legacy_id") or doc.get("name")


def slot_parts(slot) -> tuple[str, str]:
	"""``(date, HH:MM)`` of a slot kept as a datetime or ``YYYY-MM-DD HH:MM:SS`` text."""
	s = str(slot or "").replace("T", " ")
	return s[:10], s[11:16]


def post_row(doc: dict, ctx: Ctx) -> dict:
	owner, owner_name, team = ctx.owner(doc.get("assignee"), doc.get("assignee_team"))
	piece = doc.get("studio_piece")
	pkey = getattr(piece, "key", piece)
	date, time = slot_parts(doc.get("slot_time"))
	caption = nz(doc.get("caption"))
	today = getattr(
		ctx, "today", None
	)  # an empty caption only counts as missing for a slot that has not passed
	missing = not caption.strip() and (today is None or date >= today)
	return {
		"id": post_id(doc), "piece_id": ctx.old("Studio Piece", piece), "title": nz(doc.get("title")),
		"channel": doc.get("studio_channel") or "", "date": date, "time": time,
		"status": OLD_STATUS.get(doc.get("status"), "planned"), "caption": caption, "caption_missing": missing,
		"post_how": nz(doc.get("post_how")), "note": nz(doc.get("studio_note")), "owner": owner, "ownerName": owner_name,
		"team": team, "moment_id": ctx.old("Studio Moment", doc.get("moment")), "offset_days": doc.get("moment_offset_days"),
		"archived": 0, "pinned": False, "legacy_cal": "", "posted_at": cairo_iso(doc.get("published_at")),
		"posted_by": nz(doc.get("posted_by")), "read72": None, "read72_due": "",
		"piece": (getattr(ctx, "piece_summary", {}) or {}).get(pkey), "created": utc(doc.get("creation")),
		"updated": utc(doc.get("modified")),
	}  # fmt: skip


def posted_piece(doc: dict, ctx: Ctx) -> dict:
	"""``st/posted-pieces`` entry: the file's old id (its version's legacy id), where it went, when, the link."""
	version = doc.get("studio_version")
	pid = ctx.old("Studio Version", version) if version else ctx.old("Studio Piece", doc.get("studio_piece"))
	return {"piece": pid, "where": WHERE.get(doc.get("studio_channel"), "feed"), "at": utc(doc.get("published_at")), "link": nz(doc.get("ig_permalink"))}  # fmt: skip
