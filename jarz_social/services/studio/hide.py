"""``exclude_format``: leave whole formats out of a read (the app's "Hide stories" switch, API_CONTRACT 1.7).

The value is a comma-separated string of piece formats (``story``, or ``story,trial``); a JSON list is accepted too.
Nothing sent means nothing is left out, so every older client reads exactly what it read before. The filtering is done
here, on the server, so a paged list stays full and every count leaves the hidden formats out too.
"""

from __future__ import annotations

import json

from jarz_social.services.studio import content
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.load import get_all
from jarz_social.services.studio.lookups import bulk

STORY = "story"
STORY_CHANNEL = "Story"  # the Social Post channel of a story
STORY_ASSET_KINDS = ("Story frame", "Story photo")  # the Library kinds that are stories


def parse(value) -> list[str]:
	"""The formats to leave out, as a sorted list (empty when none were sent)."""
	if value is None or value == "" or value == []:
		return []
	if isinstance(value, str):
		text = value.strip()
		if text.startswith("["):
			try:
				value = json.loads(text)
			except ValueError:
				raise StudioValidationError("exclude_format is not valid.", field="exclude_format") from None
		else:
			value = [p for p in text.replace(";", ",").split(",")]
	if not isinstance(value, (list, tuple)):
		raise StudioValidationError("exclude_format must be a list of formats.", field="exclude_format")
	out = sorted({str(p).strip().lower() for p in value if str(p).strip()})
	bad = [p for p in out if p not in content.FORMATS]
	if bad:
		raise StudioValidationError(
			f"{', '.join(bad)} is not a format. Use: " + ", ".join(content.FORMATS) + ".", field="exclude_format"
		)
	return out


def asset_kinds(formats) -> list[str]:
	"""The Library kinds that go with the hidden formats: Story frame and Story photo hide with stories."""
	return list(STORY_ASSET_KINDS) if STORY in (formats or ()) else []


def keep_pieces(rows, formats, key="format") -> list[dict]:
	"""``rows`` (dicts carrying the piece format under ``key``) without the hidden formats."""
	if not formats:
		return list(rows)
	return [r for r in rows if r.get(key) not in formats]


def post_hidden_flags(rows, formats) -> list[bool]:
	"""One flag per Social Post row: True when the post belongs to a hidden format. A story post is one on the Story
	channel; any other post is judged by the format of its piece (one read of the pieces for the whole list)."""
	if not formats:
		return [False] * len(rows)
	pieces = sorted({r.get("studio_piece") for r in rows if r.get("studio_piece")})
	fmt = {n: p.get("format") for n, p in bulk("Studio Piece", pieces, ["format"]).items()} if pieces else {}
	out = []
	for r in rows:
		channel = r.get("studio_channel") or r.get("channel")
		out.append(
			(STORY in formats and channel == STORY_CHANNEL) or fmt.get(r.get("studio_piece")) in formats
		)
	return out


def keep_posts(rows, formats) -> list[dict]:
	"""``rows`` (Social Post rows) without the posts of the hidden formats."""
	flags = post_hidden_flags(rows, formats)
	return [r for r, hidden in zip(rows, flags, strict=False) if not hidden]


def piece_names(formats) -> list[str]:
	"""The names of the pieces of the hidden formats (for a query that must leave them out)."""
	if not formats:
		return []
	return sorted(r["name"] for r in get_all("Studio Piece", filters={"format": ["in", list(formats)]}, fields=["name"]))


def drop_rejected_posts(rows) -> list[dict]:
	"""``rows`` (Social Post rows) without the posts of a rejected piece (API_CONTRACT 1.13): they are history, never a plan.
	One read of the pieces' stages for the whole list."""
	pieces = sorted({r.get("studio_piece") for r in rows if r.get("studio_piece")})
	if not pieces:
		return list(rows)
	stage = {n: p.get("stage") for n, p in bulk("Studio Piece", pieces, ["stage"]).items()}
	return [r for r in rows if stage.get(r.get("studio_piece")) != "Rejected"]


def filter_lines(lines, formats) -> tuple[list[dict], dict[str, int]]:
	"""Today lines without the hidden formats, and how many each block lost. A line is judged by its ref: a piece, a
	version (by its piece) or a post. The story block goes whole when stories are hidden. Other lines stay."""
	if not formats:
		return list(lines), {}
	pieces = sorted({l["ref"]["name"] for l in lines if (l.get("ref") or {}).get("doctype") == "Studio Piece"})
	version_ids = sorted({l["ref"]["name"] for l in lines if (l.get("ref") or {}).get("doctype") == "Studio Version"})
	post_ids = sorted({l["ref"]["name"] for l in lines if (l.get("ref") or {}).get("doctype") == "Social Post"})
	versions = bulk("Studio Version", version_ids, ["piece"])
	posts = bulk("Social Post", post_ids, ["studio_piece", "studio_channel"])
	fmt = {
		n: p.get("format")
		for n, p in bulk(
			"Studio Piece",
			pieces + [v.get("piece") for v in versions.values()] + [p.get("studio_piece") for p in posts.values()],
			["format"],
		).items()
	}
	hidden_post = dict(zip(posts, post_hidden_flags(list(posts.values()), formats), strict=False))
	kept, lost = [], {}
	for l in lines:
		ref = l.get("ref") or {}
		doctype, name = ref.get("doctype"), ref.get("name")
		drop = False
		if doctype == "Studio Piece":
			drop = fmt.get(name) in formats
		elif doctype == "Studio Version":
			drop = fmt.get((versions.get(name) or {}).get("piece")) in formats
		elif doctype == "Social Post":
			drop = bool(hidden_post.get(name))
		if STORY in formats and l.get("_block") == "stories":
			drop = True
		if drop:
			lost[l["_block"]] = lost.get(l["_block"], 0) + 1
		else:
			kept.append(l)
	return kept, lost
