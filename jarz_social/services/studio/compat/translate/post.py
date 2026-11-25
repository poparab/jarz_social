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


HISTORY_USED_PREFIX = "hist:used:"  # a post made only to mark an asset Used: the old list never had it


def posted_pieces(posts, frames_by_version, ctx: Ctx) -> list[dict]:
	"""``st/posted-pieces`` entries from Published posts (the old list, DATA_MODEL 13):

	* a feed, trial or TikTok post with a version: one entry, ``piece`` = the version's old id (the file);
	* a story post: one entry per frame that was not skipped, ``piece`` = the frame's old item id, ``where`` = story;
	* a post with no version, or a ``hist:used:`` post (it only marks an asset Used): none.

	``frames_by_version``: ``{version name: [frame row: asset, status]}``."""
	out = []
	for doc in posts:
		if doc.get("status") != "Published" or str(doc.get("legacy_id") or "").startswith(HISTORY_USED_PREFIX):
			continue
		version = doc.get("studio_version")
		if not version:
			continue
		at, link = utc(doc.get("published_at")), nz(doc.get("ig_permalink"))
		if doc.get("studio_channel") == "Story":
			vkey = getattr(version, "key", version)
			for f in frames_by_version.get(vkey) or ():
				if f.get("status") != "skipped":
					out.append({"piece": ctx.old("Studio Asset", f.get("asset")), "where": "story", "at": at, "link": link})
			continue
		out.append({"piece": ctx.old("Studio Version", version), "where": WHERE.get(doc.get("studio_channel"), "feed"), "at": at, "link": link})
	return out
