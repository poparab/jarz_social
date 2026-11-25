"""Comment and CommentResult (API_CONTRACT 2.3). DB: core ``Comment`` rows (``comment_type = Comment``) on a
Studio Version or Studio Asset; a story-frame comment carries the frame's child-row name in ``studio_frame``."""

from __future__ import annotations

import html
import re

from jarz_social.services.studio.wire._fmt import iso_dt

COMMENT_FIELDS = [
	"name", "reference_doctype", "reference_name", "content", "comment_email", "studio_frame", "creation",
]  # fmt: skip
TARGET_TYPES = {"Studio Version": "version", "Studio Asset": "asset"}


def plain(content) -> str:
	"""Comment text without the HTML Frappe may wrap it in."""
	text = re.sub(r"<br\s*/?>", "\n", str(content or ""), flags=re.I)
	text = re.sub(r"</p\s*>", "\n", text, flags=re.I)
	return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def comment(row, people, frame_positions=None) -> dict:
	"""``frame_positions`` maps a frame child-row name to its 1-based position on the version."""
	frame = row.get("studio_frame")
	return {
		"id": row.get("name"),
		"target_type": TARGET_TYPES.get(row.get("reference_doctype"), "version"),
		"target_id": row.get("reference_name"),
		"frame": (frame_positions or {}).get(frame) if frame else None,
		"body": plain(row.get("content")),
		"person": people.user(row.get("comment_email")),
		"at": iso_dt(row.get("creation")),
	}


def comment_result(comment_wire: dict, comments_count: int) -> dict:
	return {"comment": comment_wire, "comments_count": int(comments_count)}
