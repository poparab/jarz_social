"""The "Not in a piece" check (API_CONTRACT 1.13): a finished creative in the Library that no piece version holds.

The Library holds raw material only. A finished creative (a Photo not tagged raw, an Old creative) belongs in a piece, as
a version's media. Any one that is not linked to a version (its file is in no version's files, and no version names it as
its origin) is "loose": the Lead sees the count on Today, and the Library can list them. A Retired or Skipped file is
settled (a rejected piece's, or one the team passed on) and an archived one is gone: neither counts.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from jarz_social.services.studio import assets as asset_rules

ASSET = "Studio Asset"
SETTLED = ("Retired", "Skipped")
FIELDS = ["name", "title", "kind", "media", "tags", "status", "legacy_group", "legacy_v", "modified"]


def loose(assets: Iterable[Mapping[str, Any]], linked_media: Iterable[str]) -> list[dict]:
	"""The assets (dicts with ``kind``, ``tags``, ``status``, ``media``) that are finished, unsettled and in no version."""
	held = set(linked_media)
	return [
		dict(a)
		for a in assets
		if asset_rules.is_finished(a.get("kind"), a.get("tags")) and a.get("status") not in SETTLED and a.get("media") not in held
	]


def linked_media_names() -> set[str]:
	"""Every Studio Media a version holds: its files, and the media a version came from (``origin_media``). Two reads."""
	import frappe

	files = frappe.get_all("Studio Version Media", filters={"parenttype": "Studio Version"}, pluck="media", limit_page_length=0)
	origins = frappe.get_all("Studio Version", filters={"origin_media": ["is", "set"]}, pluck="origin_media", limit_page_length=0)
	return {m for m in [*files, *origins] if m}


def loose_assets() -> list[dict]:
	"""The loose finished creatives, newest first. Three reads, however many assets there are."""
	import frappe

	rows = frappe.get_all(
		ASSET,
		filters={"archived": ["!=", 1], "kind": ["in", list(asset_rules.PERSON_FINISHED_KINDS)], "status": ["not in", list(SETTLED)]},
		fields=FIELDS,
		order_by="modified desc",
		limit_page_length=0,
	)
	return loose(rows, linked_media_names())
