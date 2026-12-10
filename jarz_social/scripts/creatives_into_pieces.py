"""Move the finished creatives that sit loose in the Library into pieces (API_CONTRACT 1.13). NOT a patch: it never runs by
itself. Dry run by default; ``--apply`` writes.

    python -m jarz_social.scripts.creatives_into_pieces --scratch DIR            # dry run on a scratch copy (no site)
    python -m jarz_social.scripts.creatives_into_pieces --site SITE              # dry run on a site (read only)
    python -m jarz_social.scripts.creatives_into_pieces --site SITE --apply      # write (founder's go first)

What it does
* Takes every Old creative and every Photo not tagged ``raw`` that no version holds (its media is in no version's files
  and is no version's origin; archived ones are skipped).
* Groups them by the legacy group (``legacy_group``) or the stem of the legacy id (``-vN`` and ``#N`` cut off), so
  st-073-v1..v5 is one piece and reel-t08a-v1..v4 is one piece. A Photo with no legacy key is a piece of its own.
* Each group becomes one piece. Its assets become versions in order: the assets of one legacy version number are the
  files of that version (the slides of a carousel, in the order of ``#N``). The title is the newest asset's; the format
  comes from the media kind (video: reel; one image: static; several images: carousel).
* Stage comes from evidence, first match wins:
    ran in a Social Ad, or in a Published post  ->  Posted (Read when a published post has its 72-hour read);
    every asset Retired                          ->  Rejected;
    every asset Skipped                          ->  Approved, archived;
    otherwise                                    ->  Approved, archived (so old unused creatives do not flood the board).
* Then the Social Ads that named one of the assets (``studio_asset``) get ``studio_piece`` and ``piece_match`` Map when
  they have no piece yet.
Idempotent: a group whose legacy key is already a piece's ``legacy_id`` is left out on a second run.

Scope flags (founder's Option A, 10 Dec 2026)
* ``--include-prefixes st,reel,...``  only these group types become pieces (default: every type).
* ``--raw-prefixes kit,ks,photo``     these group types stay in the Library as raw material: tagged ``raw``; an Old creative
  also changes kind (``Kitchen shot`` for kit/ks, ``Clip`` for a video, else ``Photo``) because the raw tag never excuses an
  Old creative. Done through the document save, never SQL.
* ``--cal-decisions FILE.json``       ``{"cal-x": {"decision": "finished"|"sketch"|"duplicate", "reason": "..."}}``: finished cal
  groups become pieces, sketch ones become raw; a duplicate (the very files of another group that becomes a piece) and an
  undecided cal group are left alone.
* ``--retire-empty``                  every asset with no file that is not Retired is set Retired with a note (the service layer).
A group that is neither selected nor raw is left in the Library untouched and counted under "left".
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping

SOURCE_KEY = "creatives_into_pieces"
FINISHED = ("Old creative", "Photo")
STAGES = ("Posted", "Read", "Rejected", "Approved")
SUFFIX = re.compile(r"(#\d+|-v\d+)$")
SLIDE = re.compile(r"#(\d+)$")
RETIRE_NOTE = "Calendar placeholder with no file; retired in the creatives-into-pieces move (Abdelrahman, 10 Dec 2026)"
KITCHEN_TYPES = ("kit", "ks")


# ---------------------------------------------------------------- pure: grouping


def has_raw_tag(tags) -> bool:
	return any(t.strip().lower() == "raw" for t in str(tags or "").replace(",", "\n").splitlines())


def with_raw(tags) -> str:
	"""The tags text with ``raw`` added (once), one tag per line."""
	nl = chr(10)
	parts = [t.strip() for t in str(tags or "").replace(",", nl).splitlines() if t.strip()]
	return nl.join(parts if has_raw_tag(tags) else [*parts, "raw"])


def is_finished(kind, tags) -> bool:
	return kind == "Old creative" or (kind == "Photo" and not has_raw_tag(tags))


def group_key(a: Mapping[str, Any]) -> str:
	"""The group an asset belongs to: its legacy group, else the stem of its legacy id, else itself alone."""
	if a.get("legacy_group"):
		return str(a["legacy_group"])
	lid = str(a.get("legacy_id") or "").strip()
	while lid and SUFFIX.search(lid):
		lid = SUFFIX.sub("", lid)
	return lid or f"asset:{a['name']}"


def group_type(key: str) -> str:
	"""The family of a group for the report: ``st``, ``reel``, ``car``, ``cal``, ``aes``, ``kit``... ``photo`` for a lone Photo."""
	if key.startswith("asset:"):
		return "photo"
	return re.split(r"[-:#]", key, maxsplit=1)[0] or "other"


def slide_no(a: Mapping[str, Any]) -> int:
	m = SLIDE.search(str(a.get("legacy_id") or ""))
	return int(m.group(1)) if m else 0


def version_no(a: Mapping[str, Any]) -> int:
	return int(a.get("legacy_v") or 0) or 1


def format_of(files_kinds: list[str]) -> str:
	if "video" in files_kinds:
		return "reel"
	return "carousel" if len(files_kinds) > 1 else "static"


def stage_of(assets: list[Mapping[str, Any]], ran_ad: bool, published: bool, read: bool) -> tuple[str, bool]:
	"""``(stage, archived)`` from the evidence."""
	if published or ran_ad:
		return ("Read" if read else "Posted"), False
	statuses = {a.get("status") for a in assets}
	if statuses == {"Retired"}:
		return "Rejected", False
	return "Approved", True  # skipped, or unused: archived so the board stays clear


def plan(
	assets: Iterable[Mapping[str, Any]],
	linked_media: Iterable[str],
	media_kind: Mapping[str, str],
	ad_assets: Iterable[str],
	published_media: Mapping[str, bool],
	existing_keys: Iterable[str] = (),
	include_prefixes: Iterable[str] | None = None,
	raw_prefixes: Iterable[str] = (),
	cal_decisions: Mapping[str, Any] | None = None,
) -> dict:
	"""The groups to create. ``published_media``: ``{media: has a 72-hour read}`` for media on a Published post.
	Returns ``{"groups": [...], "raw": [...], "cannot": [...], "skipped_existing": n, "partial": n, "left": {...}, "undecided": [...]}``."""
	held, ads, have = set(linked_media), set(ad_assets), set(existing_keys)
	include = None if include_prefixes is None else set(include_prefixes)
	raw_types, decisions = set(raw_prefixes), {k: decision_of(v) for k, v in (cal_decisions or {}).items()} if cal_decisions is not None else None
	loose, cannot, raw_items, left, undecided = defaultdict(list), [], defaultdict(list), Counter(), set()
	partial_keys = set()
	every = [a for a in assets if is_finished(a.get("kind"), a.get("tags")) and not a.get("archived")]
	for a in every:
		key = group_key(a)
		route = route_of(key, include, raw_types, decisions)
		if route in ("left", "undecided", "duplicate"):
			if a.get("media"):  # an asset with no file is not a creative: --retire-empty settles it
				left[group_type(key) + (" (duplicate files)" if route == "duplicate" else "")] += 1
				if route == "undecided":
					undecided.add(key)
			continue
		if a.get("media") in held:
			partial_keys.add(key)
			continue
		if route == "raw":
			if a.get("media") and a["media"] in media_kind:
				raw_items[key].append((a, media_kind[a["media"]]))
			continue
		if not a.get("media") or a["media"] not in media_kind:
			if a.get("status") != "Retired":
				cannot.append({"asset": a["name"], "why": "its file (media) is missing"})
			continue
		loose[key].append(a)
	groups, skipped = [], 0
	for key, items in loose.items():
		if key in have:
			skipped += 1
			continue
		by_v: dict[int, list] = defaultdict(list)
		for a in items:
			by_v[version_no(a)].append(a)
		versions = []
		for n in sorted(by_v):
			files = sorted(by_v[n], key=lambda a: (slide_no(a), a["name"]))
			versions.append({"no": len(versions) + 1, "legacy_v": n, "assets": [a["name"] for a in files], "media": [a["media"] for a in files]})
		newest = by_v[max(by_v)]
		first = sorted(newest, key=lambda a: (slide_no(a), a["name"]))[0]
		kinds = [media_kind[m] for m in versions[-1]["media"]]
		ran = any(a["name"] in ads for a in items)
		pub = any(a["media"] in published_media for a in items)
		read = any(published_media.get(a["media"]) for a in items)
		stage, archived = stage_of(items, ran, pub, read)
		groups.append(
			{
				"key": key, "type": group_type(key), "title": first.get("title") or key, "format": format_of(kinds),
				"stage": stage, "archived": archived, "versions": versions, "assets": [a["name"] for a in items],
				"evidence": "ad" if ran else "post" if pub else "retired" if stage == "Rejected" else "skipped" if {a.get("status") for a in items} == {"Skipped"} else "none",
				"ran_in_ad": ran,
			}
		)
	groups.sort(key=lambda g: g["key"])
	raw = [
		{"key": k, "type": group_type(k), "assets": [{"name": a["name"], "kind_now": a["kind"], "kind_to": raw_kind(group_type(k), a["kind"], mk), "tags": a.get("tags") or ""} for a, mk in items]}
		for k, items in sorted(raw_items.items())
	]
	return {
		"groups": groups, "raw": raw, "cannot": cannot, "skipped_existing": skipped, "partial": len(partial_keys & set(loose)),
		"left": dict(left), "undecided": sorted(undecided),
	}


def decision_of(v) -> str:
	"""``finished``, ``sketch`` (``raw`` is the same) or ``duplicate`` from a decision entry (a string or ``{"decision": ...}``)."""
	d = str(v.get("decision") if isinstance(v, Mapping) else v or "").strip().lower()
	return "sketch" if d == "raw" else d if d in ("finished", "sketch", "duplicate") else ""


def route_of(key: str, include, raw_types, decisions) -> str:
	"""``piece``, ``raw``, ``undecided``, ``duplicate`` or ``left`` for a group. The cal decisions, when given, rule the cal groups.
	A ``duplicate`` cal group has the very files of another group that becomes a piece, so it makes no piece of its own."""
	t = group_type(key)
	if t == "cal" and decisions is not None:
		d = decisions.get(key, "")
		return {"finished": "piece", "sketch": "raw", "duplicate": "duplicate"}.get(d, "undecided")
	if t in raw_types:
		return "raw"
	return "piece" if include is None or t in include else "left"


def raw_kind(gtype: str, kind_now: str, media_kind: str) -> str:
	"""The raw kind an asset takes when it stays in the Library: a Photo stays a Photo (the tag raw excuses it)."""
	if kind_now == "Photo":
		return "Photo"
	if media_kind == "video":
		return "Clip"
	return "Kitchen shot" if gtype in KITCHEN_TYPES else "Photo"


def report(result: dict, examples: int = 15) -> str:
	groups = result["groups"]
	by_type, by_stage = Counter(g["type"] for g in groups), Counter(g["stage"] + (" (archived)" if g["archived"] else "") for g in groups)
	lines = [
		f"groups to create: {len(groups)}   assets in them: {sum(len(g['assets']) for g in groups)}   versions: {sum(len(g['versions']) for g in groups)}",
		f"already pieces (left out): {result['skipped_existing']}   groups with some assets already in a version: {result['partial']}",
		"by group type: " + ", ".join(f"{k} {v}" for k, v in by_type.most_common()),
		"by stage: " + ", ".join(f"{k} {v}" for k, v in by_stage.most_common()),
		"by format: " + ", ".join(f"{k} {v}" for k, v in Counter(g["format"] for g in groups).most_common()),
		f"stay in the Library as raw (tag raw): {len(result.get('raw', []))} groups, {sum(len(r['assets']) for r in result.get('raw', []))} assets; "
		+ ", ".join(f"{k} {v}" for k, v in Counter(r["type"] for r in result.get("raw", [])).most_common())
		+ "; kind changes: " + ", ".join(f"{k} {v}" for k, v in Counter(f"{x['kind_now']}->{x['kind_to']}" for r in result.get("raw", []) for x in r["assets"] if x["kind_now"] != x["kind_to"]).most_common()),
		f"left alone (not selected): " + ", ".join(f"{k} {v}" for k, v in sorted(result.get("left", {}).items())) + f"   cal groups with no decision: {len(result.get('undecided', []))}",
		f"assets with no file to retire: {len(result['retire'])}" + (" (by kind: " + ", ".join(f"{k} {v}" for k, v in Counter(r["kind"] for r in result["retire"]).most_common()) + ")" if result.get("retire") else "") if "retire" in result else "no-file retire: not asked",
		f"assets it cannot group: {len(result['cannot'])}" + "".join(f"\n  {c['asset']}: {c['why']}" for c in result["cannot"][:20]),
		"examples:",
	]
	seen_types, shown = set(), []
	for g in groups:  # one of each type first, then the biggest groups
		if g["type"] not in seen_types:
			seen_types.add(g["type"])
			shown.append(g)
	for g in sorted(groups, key=lambda g: -len(g["assets"])):
		if len(shown) >= examples:
			break
		if g not in shown:
			shown.append(g)
	for g in shown[:examples]:
		lines.append(
			f"  {g['key']:<34} {g['format']:<8} {g['stage']}{' archived' if g['archived'] else '':<9} "
			f"{len(g['versions'])} version(s), {len(g['assets'])} asset(s)  evidence: {g['evidence']}  title: {g['title'][:44]}"
		)
	return "\n".join(lines)


# ---------------------------------------------------------------- loading


def load_scratch(folder: Path) -> dict:
	"""A scratch copy of the rows (JSON files): assets, linked_media, ads, posts, reads72, media, piece_legacy."""
	read = lambda n: json.loads((folder / f"{n}.json").read_text(encoding="utf-8"))  # noqa: E731
	assets = read("assets")
	linked = {r["media"] if "media" in r else list(r.values())[0] for r in read("linked_media")}
	posts, reads = read("posts"), {r["social_post"] if "social_post" in r else list(r.values())[0] for r in read("reads72")}
	published: dict[str, bool] = {}
	for p in posts:
		if p.get("status") == "Published":
			published[p["media"]] = published.get(p["media"], False) or p["post"] in reads
	return {
		"assets": assets, "linked": linked, "kinds": {r["name"]: r["kind"] for r in read("media")},
		"ad_assets": {r["studio_asset"] for r in read("ads")}, "published": published,
		"existing": {r["legacy_id"] for r in read("piece_legacy")},
		"empty": [a for a in assets if not a.get("media") and a.get("status") != "Retired" and not a.get("archived")],
	}


def load_site() -> dict:
	import frappe

	g = lambda dt, **kw: frappe.get_all(dt, limit_page_length=0, **kw)  # noqa: E731
	assets = g("Studio Asset", filters={"kind": ["in", list(FINISHED)], "archived": 0},
		fields=["name", "title", "kind", "media", "tags", "status", "legacy_group", "legacy_v", "legacy_id", "archived", "creation"])  # fmt: skip
	media = {m["name"]: m["kind"] for m in g("Studio Media", filters={"name": ["in", sorted({a["media"] for a in assets if a["media"]})]}, fields=["name", "kind"])}
	linked = set(g("Studio Version Media", filters={"parenttype": "Studio Version"}, pluck="media")) | set(g("Studio Version", filters={"origin_media": ["is", "set"]}, pluck="origin_media"))
	ads = set(g("Social Ad", filters={"studio_asset": ["is", "set"]}, pluck="studio_asset"))
	posts = {p["name"]: p for p in g("Social Post", filters={"status": "Published"}, fields=["name"])}
	reads = set(g("Post Results", filters={"age_bucket": "72h"}, pluck="social_post"))
	published: dict[str, bool] = {}
	for r in g("Post Asset", filters={"parenttype": "Social Post", "parent": ["in", list(posts)]}, fields=["parent", "studio_media"]):
		if r.get("studio_media"):
			published[r["studio_media"]] = published.get(r["studio_media"], False) or r["parent"] in reads
	return {"assets": assets, "linked": linked, "kinds": media, "ad_assets": ads, "published": published,
		"existing": set(g("Studio Piece", filters={"legacy_id": ["is", "set"]}, pluck="legacy_id")),
		"empty": g("Studio Asset", filters={"archived": 0, "status": ["!=", "Retired"], "media": ["is", "not set"]}, fields=["name", "title", "kind", "legacy_group", "legacy_id"])}  # fmt: skip


def run(data: dict, include_prefixes=None, raw_prefixes=(), cal_decisions=None, retire_empty: bool = False) -> dict:
	out = plan(data["assets"], data["linked"], data["kinds"], data["ad_assets"], data["published"], data["existing"], include_prefixes, raw_prefixes, cal_decisions)
	if retire_empty:
		out["retire"] = [{"name": a["name"], "kind": a.get("kind")} for a in data.get("empty", [])]
	return out


# ---------------------------------------------------------------- writing (--apply only)


def apply(result: dict, assets_by_name: Mapping[str, Mapping[str, Any]]) -> dict:
	"""Create the pieces, versions and ad links. Runs as the importer (history is written as it happened)."""
	import frappe
	from frappe.utils import now_datetime

	made = {"pieces": 0, "versions": 0, "ads_linked": 0, "raw_tagged": 0, "kind_changed": 0, "retired": 0}
	for r in result.get("retire", []):  # the service layer, as the logged-in user (Administrator)
		from jarz_social.services.studio import assets_api

		assets_api.mark_used(r["name"], "Retired", RETIRE_NOTE)
		made["retired"] += 1
	for r in result.get("raw", []):  # the document save (not SQL): tag raw, and the raw kind for an Old creative
		for x in r["assets"]:
			doc = frappe.get_doc("Studio Asset", x["name"])
			doc.tags = with_raw(doc.tags)
			if doc.kind != x["kind_to"]:
				doc.kind = x["kind_to"]
				made["kind_changed"] += 1
			doc.save(ignore_permissions=True)
			made["raw_tagged"] += 1
	frappe.flags.in_import_studio = True
	try:
		for g in result["groups"]:
			piece = frappe.get_doc(
				{
					"doctype": "Studio Piece", "title": g["title"][:140], "format": g["format"],
					"use": "Feed + paid" if g["ran_in_ad"] else "Feed only", "stage": g["stage"], "archived": 1 if g["archived"] else 0,
					"legacy_id": g["key"], "source_key": SOURCE_KEY, "legacy_gate_waived": 1,
					"note": f"Moved from the Library by {SOURCE_KEY}: {len(g['assets'])} file(s). Evidence: {g['evidence']}.",
				}
			)
			if g["stage"] == "Rejected":
				piece.rejected_reason = "Retired in the Library before the move into pieces"
				piece.rejected_at = now_datetime()
			piece.insert(ignore_permissions=True)
			made["pieces"] += 1
			last = None
			for v in g["versions"]:
				kinds = {a: assets_by_name[a] for a in v["assets"]}
				doc = frappe.get_doc(
					{
						"doctype": "Studio Version", "piece": piece.name, "version_no": v["no"], "legacy_v": v["legacy_v"], "legacy_group": g["key"],
						"kind": "video" if g["format"] == "reel" else ("carousel" if len(v["media"]) > 1 else "static"),
						"title": next(iter(kinds.values())).get("title"),
						"review_outcome": None if g["stage"] == "Rejected" else "Approved",
						"media": [{"media": m} for m in v["media"]],
					}
				)
				doc.insert(ignore_permissions=True)
				last = doc.name
				made["versions"] += 1
			if last:
				frappe.db.set_value("Studio Piece", piece.name, "current_version", last, update_modified=False)
			for ad in frappe.get_all("Social Ad", filters={"studio_asset": ["in", g["assets"]], "studio_piece": ["is", "not set"]}, pluck="name"):
				frappe.db.set_value("Social Ad", ad, {"studio_piece": piece.name, "piece_match": "Map"}, update_modified=False)
				made["ads_linked"] += 1
	finally:
		frappe.flags.in_import_studio = False
	frappe.db.commit()
	return made


def main(argv=None) -> int:
	ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
	ap.add_argument("--dry-run", action="store_true", help="plan and report only (the default)")
	ap.add_argument("--apply", action="store_true", help="write the pieces, versions and ad links")
	ap.add_argument("--scratch", help="folder with the scratch JSON copy of the rows (dry run only, no site)")
	ap.add_argument("--site", help="the Frappe site to read (and write with --apply)")
	ap.add_argument("--include-prefixes", help="comma list of group types that become pieces (default: all)")
	ap.add_argument("--raw-prefixes", help="comma list of group types that stay in the Library as raw (tag raw)")
	ap.add_argument("--cal-decisions", help="JSON file {cal-group: {decision: finished|sketch, reason}}")
	ap.add_argument("--retire-empty", action="store_true", help="set every asset with no file to Retired, with a note")
	ap.add_argument("--json", help="also write the full plan to this file")
	args = ap.parse_args(argv)
	if args.apply and args.dry_run:
		ap.error("--apply and --dry-run exclude each other")
	if args.scratch and args.apply:
		ap.error("--apply needs a site, not a scratch copy")
	if args.scratch:
		data = load_scratch(Path(args.scratch))
	elif args.site:
		import frappe

		frappe.init(site=args.site)
		frappe.connect()
		data = load_site()
	else:
		ap.error("give --scratch DIR or --site SITE")
	split = lambda v: None if v is None else [x.strip() for x in v.split(",") if x.strip()]  # noqa: E731
	decisions = json.loads(Path(args.cal_decisions).read_text(encoding="utf-8")) if args.cal_decisions else None
	result = run(data, split(args.include_prefixes), split(args.raw_prefixes) or (), decisions, args.retire_empty)
	print(report(result))
	if args.json:
		Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
	if args.apply:
		made = apply(result, {a["name"]: a for a in data["assets"]})
		print("applied:", made)
	else:
		print("dry run: nothing was written")
	return 0


if __name__ == "__main__":
	sys.exit(main())
