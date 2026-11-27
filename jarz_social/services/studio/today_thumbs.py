"""The picture beside each Today line (house rule: a piece is never shown as an ID or title alone).

``resolve(loader, facts)`` runs once at the end of ``today_facts.load``, after the rows the lines read are loaded. It
works out which version carries the picture of every line that is about a creative, reads the missing rows in bulk
(one query per kind, never one per line) and sets:

- ``facts["thumbs"]``: ``{version name: Media or None}`` (the first file, or the first story frame, of the version);
- ``facts["line_thumbs"]``: ``{(doctype, name): Media or None}`` for the Social Post, Studio Piece, Studio Ad, Studio
  Task, Studio Actual, Studio Shoot and Studio Signal behind a line. ``today_rules`` only reads it.

Sources, in order: a post, piece or ad -> the current version (the post's own version first); an actual -> the picture
the actuals pull stored (``thumb_url``), never a live call; a shoot -> the first piece linked to its first shots
(a shot stores no picture of its own); a signal -> what its ``ids_json`` points at; a decision stores no image, so it
has none. Nothing here calls Instagram.
"""

from __future__ import annotations

import json
import re

from jarz_social.services.studio.load import get_all
from jarz_social.services.studio.lookups import bulk, child_rows
from jarz_social.services.studio.wire import media as media_wire

_VERSION = re.compile(r"^PC-\d+-v\d+$")
_PIECE = re.compile(r"^PC-\d+$")
_POST = re.compile(r"^SP-")
_AD = re.compile(r"^AD-")
_ACTUAL = re.compile(r"^(instagram|facebook|tiktok):")
_DICT_KEYS = {
	"version": "Studio Version", "post": "Social Post", "ad": "Studio Ad", "piece": "Studio Piece",
	"actual": "Studio Actual", "asset": "Studio Asset",
}  # fmt: skip


def signal_refs(signal) -> list[tuple[str, str]]:
	"""``[(doctype, name)]`` a Studio Signal points at, in the order its ``ids_json`` lists them. The jobs write an
	object (``{"post": ...}``), Claude's own advice a list of ids; anything else points at nothing."""
	try:
		data = json.loads(signal.get("ids_json") or "null")
	except (TypeError, ValueError):
		return []
	out: list[tuple[str, str]] = []
	if isinstance(data, dict):
		for key, doctype in _DICT_KEYS.items():
			if isinstance(data.get(key), str) and data[key]:
				out.append((doctype, data[key]))
	elif isinstance(data, list):
		for x in data:
			x = str(x)
			for rx, doctype in (
				(_VERSION, "Studio Version"), (_PIECE, "Studio Piece"), (_POST, "Social Post"),
				(_AD, "Studio Ad"), (_ACTUAL, "Studio Actual"),
			):  # fmt: skip
				if rx.match(x):
					out.append((doctype, x))
					break
	return out


def resolve(loader, facts) -> None:
	pieces, versions = facts.get("pieces") or {}, facts.get("versions") or {}
	posts = [*(facts.get("posts") or ()), *(facts.get("published") or ())]
	ads, tasks = facts.get("ads") or [], facts.get("tasks") or []
	shoots, signals, actuals = facts.get("shoots") or [], facts.get("signals") or [], facts.get("actuals") or []

	# ---- 1. rows the lines point at that are not loaded yet: one read per kind --------------------------------
	post_row = {p["name"]: p for p in posts}
	ad_row = {a["name"]: a for a in ads}
	actual_row = {a["name"]: a for a in actuals}
	refs = {s["name"]: signal_refs(s) for s in signals}
	flat = [r for rs in refs.values() for r in rs]

	def named(doctype, extra=()):
		return {n for d, n in flat if d == doctype} | {x for x in extra if x}

	post_row.update(bulk("Social Post", named("Social Post", (t.get("post") for t in tasks)) - set(post_row), ["name", "studio_version", "studio_piece"]))
	ad_row.update(bulk("Studio Ad", named("Studio Ad") - set(ad_row), ["name", "version", "piece"]))
	actual_row.update(bulk("Studio Actual", named("Studio Actual") - set(actual_row), ["name", "thumb_url"]))
	asset_row = bulk("Studio Asset", named("Studio Asset"), ["name", "media"])

	shot_piece = {}  # shoot -> the first piece linked to its first shots
	if shoots:
		shots = get_all(
			"Studio Shot",
			filters=[["shoot", "in", sorted({s["name"] for s in shoots})], ["archived", "!=", 1]],
			fields=["name", "shoot", "sort_order"],
			order_by="sort_order asc",
		)
		kids = child_rows("Studio Shot Piece", "Studio Shot", [s["name"] for s in shots], ["piece"])
		for s in shots:
			first = next((r["piece"] for r in kids.get(s["name"], ()) if r.get("piece")), None)
			if first:
				shot_piece.setdefault(s["shoot"], first)

	# ---- 2. each line's version, through the pieces ----------------------------------------------------------
	cv = {n: p.get("current_version") for n, p in pieces.items()}
	piece_names = (
		{p.get("studio_piece") for p in post_row.values()}
		| {a.get("piece") for a in ad_row.values()}
		| {t.get("piece") for t in tasks}
		| set(shot_piece.values())
		| named("Studio Piece")
	) - {None, ""}
	for n, r in bulk("Studio Piece", piece_names - set(cv), ["name", "current_version"]).items():
		cv[n] = r.get("current_version")

	def of_post(row):
		return (row or {}).get("studio_version") or cv.get((row or {}).get("studio_piece"))

	version_of: dict[tuple[str, str], str | None] = {}
	for name, row in post_row.items():
		version_of[("Social Post", name)] = of_post(row)
	for name, row in ad_row.items():
		version_of[("Studio Ad", name)] = row.get("version") or cv.get(row.get("piece"))
	for name, version in cv.items():
		version_of[("Studio Piece", name)] = version
	for t in tasks:
		version_of[("Studio Task", t["name"])] = cv.get(t.get("piece")) or of_post(post_row.get(t.get("post")))
	for shoot, piece in shot_piece.items():
		version_of[("Studio Shoot", shoot)] = cv.get(piece)

	# ---- 3. the versions to show, and their media in one go --------------------------------------------------
	cap = int((facts.get("rules") or {}).get("today_line_cap") or 0)
	want = {v["name"] for v in (facts.get("awaiting") or [])[: cap or None]}
	want |= {v for v in version_of.values() if v}
	want |= {n for d, n in flat if d == "Studio Version"}
	rows = {n: versions[n] for n in want if n in versions}
	rows.update(bulk("Studio Version", want - set(versions), ["name", "kind"]))
	by_version = loader.thumbs(list(rows.values())) if rows else {}
	facts["thumbs"] = by_version

	out: dict[tuple[str, str], dict | None] = {}
	for key, version in version_of.items():
		out[key] = by_version.get(version) if version else None
	for name, row in actual_row.items():
		out[("Studio Actual", name)] = media_wire.actual_media(row)
	media_of_asset = loader.media([a.get("media") for a in asset_row.values()]) if asset_row else {}

	def of_ref(doctype, name):
		if doctype == "Studio Version":
			return by_version.get(name)
		if doctype == "Studio Asset":
			return media_of_asset.get((asset_row.get(name) or {}).get("media"))
		return out.get((doctype, name))

	for s in signals:
		out[("Studio Signal", s["name"])] = next((m for m in (of_ref(*r) for r in refs[s["name"]]) if m), None)
	facts["line_thumbs"] = out
