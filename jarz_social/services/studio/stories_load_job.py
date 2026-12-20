"""The ``stories_load`` data job: load finished story batches into calendar slots (Abdelrahman, 20 Dec 2026: "build the
stories_load job").

Params: ``rows``, a list of::

    {source_key, title, slot_time, assignee, note?, use?, batch?, frames: [asset id | {asset, overlay_text?, overlay_small?}]}

``source_key`` (e.g. ``sdj:2026-12-21:a``) is how a re-run finds the same piece: a piece with that key (or the old key in
``legacy_id``) is adopted, never duplicated. ``use`` is ``Stories only`` (the default). ``slot_time`` is ISO with its
offset (``2026-12-21T10:00:00+02:00``).

A preview writes nothing and reports per row what apply would do (``action``: ``create``, ``adopt`` or ``update``; a row
that would change nothing is counted in ``unchanged``). A row that cannot be applied is listed in ``counts.error_rows`` and
never written: an unknown or archived asset, an asset of a kind a story frame does not take, customer content without
the consent the use needs (``assets.placement_errors``), the same asset twice in one story, a slot that is not in the
future, an unknown person, a key given twice, a blocked title term, a piece that is not a story, is archived, parked,
Rejected, already posted or half way through the review path, or a story post that already went out. The frame-repeat
rule (an asset used in another story less than ``check_repeat_days`` apart, ``jobs/used_check``) is a warning on the row,
as it is on Today.

Apply, per row, in its own transaction (a failed row is rolled back and reported; the others stand):

1. the piece: created at Idea (format story) or adopted, with its title, use, batch and assignee (``pieces_api``);
2. the story version with the frames in order (``versions_api.add``; at Idea or Script only inside this job, ``flags.story_job``);
   no new version when the current one already holds the same frames and lines;
3. Approved through the lifecycle (``lifecycle.approve_story_by_job``: the Story Lead's rule, recorded as this job with
   ``APPROVAL_REASON`` in the piece's note);
4. one By hand Story post at ``slot_time`` with that assignee and the note (``service_post.post_set``): the piece's open
   story post is moved and updated, else one is created.
"""

from __future__ import annotations

from datetime import datetime

import frappe

from jarz_social.services.studio import assets as asset_rules
from jarz_social.services.studio import (
	blocked_terms,
	content,
	label_job,
	lifecycle,
	load,
	lookups,
	post_rules,
	rules,
	service_post,
	versions_api,
)
from jarz_social.services.studio import flags as flags_rules
from jarz_social.services.studio.publish import story_bake
from jarz_social.services.studio.timefmt import iso_dt, parse_dt

JOB = "stories_load"
APPROVAL_REASON = "stories_load job, approved by Abdelrahman 20 Dec 2026"
PIECE, VERSION, POST, ASSET = "Studio Piece", "Studio Version", "Social Post", "Studio Asset"
USE = "Stories only"
CHANNEL = "Story"
MODE = "By hand"
LOADABLE = ("Idea", "Script")  # approved from here by this job
KEPT = ("Approved", "Scheduled")  # already approved: updated in place
OPEN_POSTS = ("Draft", "Checked", "Scheduled", "Failed")
MAX_KEY = 140
DEFAULT_REPEAT_DAYS = 14
ERROR_ROWS_SHOWN = label_job.ERROR_ROWS_SHOWN


def _text(v) -> str:
	return str(v).strip() if v not in (None,) else ""


def _clean_frames(frames) -> tuple[list[dict], str | None]:
	if not isinstance(frames, list) or not frames:
		return [], "frames must be a list of at least one asset."
	if len(frames) > post_rules.STORY_MAX_FRAMES:
		return [], f"A story takes at most {post_rules.STORY_MAX_FRAMES} frames."
	if any(not isinstance(f, str | dict) for f in frames):
		return [], "Each frame is an asset id or an object with asset."
	ids, lines = story_bake.split_frames(frames)
	out = []
	for asset, line in zip(ids, lines, strict=True):
		asset = _text(asset) if isinstance(asset, str) else ""
		if not asset:
			return [], "Each frame needs its asset."
		out.append(
			{
				"asset": asset,
				"overlay_text": line["overlay_text"] or "",
				"overlay_small": line["overlay_small"] or "",
			}
		)
	return out, None


def _clean_row(row) -> tuple[dict, str | None]:
	"""``(row, error)``: the row with its fields cleaned (``slot`` the naive Cairo datetime)."""
	if not isinstance(row, dict):
		return {}, "A row must be an object."
	r = {
		"source_key": _text(row.get("source_key")),
		"title": _text(row.get("title")),
		"assignee": _text(row.get("assignee")),
		"note": _text(row.get("note")),
		"use": _text(row.get("use")) or USE,
		"batch": _text(row.get("batch")),
	}
	if not r["source_key"]:
		return r, "source_key is needed."
	if len(r["source_key"]) > MAX_KEY:
		return r, f"source_key is longer than {MAX_KEY} characters."
	if not r["title"]:
		return r, "title is needed."
	if r["use"] != USE:
		return r, f"use must be {USE}: this job loads stories only."
	if not r["assignee"]:
		return r, "assignee is needed: a story by hand is posted by a person."
	try:
		slot = parse_dt(row.get("slot_time"))
	except (TypeError, ValueError):
		slot = None
	if slot is None:
		return r, "slot_time must be an ISO date and time, e.g. 2026-12-21T10:00:00+02:00."
	r["slot"] = slot
	r["frames"], err = _clean_frames(row.get("frames"))
	return r, err


def _repeat_days() -> int:
	try:
		return int(rules.get_rule("check_repeat_days"))
	except Exception:
		return DEFAULT_REPEAT_DAYS


def _frame_key(frames) -> list[tuple]:
	return [(f.get("asset"), f.get("overlay_text") or "", f.get("overlay_small") or "") for f in frames]


def _load(rows: list[dict]) -> dict:
	"""Everything the plan reads, in a few queries."""
	keys = sorted({r["source_key"] for r in rows})
	fields = [
		"name",
		"title",
		"format",
		"stage",
		"use",
		"archived",
		"parked",
		"assignee",
		"batch",
		"current_version",
		"source_key",
		"legacy_id",
	]
	pieces: dict = {}
	for field in ("legacy_id", "source_key"):  # the key wins over the old key
		if keys:
			for p in frappe.get_all(PIECE, filters={field: ["in", keys]}, fields=fields, limit_page_length=0):
				pieces[p[field]] = dict(p)
	asset_ids = sorted({f["asset"] for r in rows for f in r["frames"]})
	assets = {}
	if asset_ids:
		for a in frappe.get_all(
			ASSET,
			filters={"name": ["in", asset_ids]},
			fields=["name", "title", "kind", "consent_status", "consent_scope", "archived"],
			limit_page_length=0,
		):
			assets[a["name"]] = dict(a)
	people = sorted({r["assignee"] for r in rows if r["assignee"]})
	persons = (
		{
			p["name"]
			for p in frappe.get_all(
				"Studio Person", filters={"name": ["in", people]}, fields=["name"], limit_page_length=0
			)
		}
		if people
		else set()
	)
	names = sorted({p["name"] for p in pieces.values()})
	vnames = [p["current_version"] for p in pieces.values() if p.get("current_version")]
	frames = (
		lookups.child_rows(
			"Studio Version Frame", VERSION, vnames, ["asset", "overlay_text", "overlay_small"]
		)
		if vnames
		else {}
	)
	posts: dict = {}
	if names:
		for p in frappe.get_all(
			POST, filters={"studio_piece": ["in", names], "studio_channel": CHANNEL, "status": ["!=", "Cancelled"]},
			fields=["name", "studio_piece", "status", "slot_time", "posting_mode", "assignee", "studio_note", "studio_version"],
			order_by="slot_time asc", limit_page_length=0,
		):  # fmt: skip
			posts.setdefault(p["studio_piece"], []).append(dict(p))
	return {"pieces": pieces, "assets": assets, "persons": persons, "frames": frames, "posts": posts}


def _uses(asset_ids) -> list[dict]:
	"""``[{asset, piece, slot}]``: every planned or posted story of these assets (the frame-repeat rule)."""
	if not asset_ids:
		return []
	rows = frappe.get_all(
		"Studio Version Frame", filters={"parenttype": VERSION, "asset": ["in", sorted(asset_ids)]},
		fields=["asset", "parent"], parent_doctype=VERSION, limit_page_length=0,
	)  # fmt: skip
	by_version: dict = {}
	for r in rows:
		by_version.setdefault(r["parent"], set()).add(r["asset"])
	if not by_version:
		return []
	out = []
	for p in frappe.get_all(
		POST, filters={"studio_version": ["in", sorted(by_version)], "status": ["!=", "Cancelled"]},
		fields=["studio_piece", "studio_version", "slot_time"], limit_page_length=0,
	):  # fmt: skip
		slot = parse_dt(p.get("slot_time"))
		if slot:
			out += [
				{"asset": a, "piece": p.get("studio_piece"), "slot": slot}
				for a in by_version[p["studio_version"]]
			]
	return out


def _repeat_warnings(planned: list[dict], uses: list[dict], days: int) -> dict:
	"""``{source_key: [warning]}``: an asset of a row used in another story (stored, or another row of this batch) less
	than ``days`` apart."""
	out: dict = {}
	for r in planned:
		mine = {f["asset"] for f in r["frames"]}
		seen = set()
		others = [u for u in uses if u["piece"] != r.get("piece_id") or not r.get("piece_id")]
		others += [
			{"asset": f["asset"], "piece": o["source_key"], "slot": o["slot"]}
			for o in planned
			if o is not r
			for f in o["frames"]
		]
		for u in others:
			if u["asset"] in mine and abs((u["slot"] - r["slot"]).total_seconds()) < days * 86400:
				k = (u["asset"], u["slot"])
				if k in seen:
					continue
				seen.add(k)
				out.setdefault(r["source_key"], []).append(
					f"{u['asset']} is also in a story on {u['slot'].date().isoformat()}, less than {days} days apart."
				)
	return out


def _piece_problem(p: dict) -> str | None:
	if p.get("format") != "story":
		return f"{p['name']} is a {p.get('format')}, not a story."
	if p.get("archived"):
		return f"{p['name']} is archived."
	if p.get("parked"):
		return f"{p['name']} is parked."
	if p.get("stage") == "Rejected":
		return f"{p['name']} is Rejected and takes no change."
	if p.get("stage") in ("Posted", "Read"):
		return f"{p['name']} has already gone out; it is not changed."
	if p.get("stage") not in LOADABLE + KEPT:
		return f"{p['name']} is at {p.get('stage')}: this job loads a story at Idea or Script, or updates an approved one."
	return None


def _plan(rows) -> tuple[list[dict], list[dict], int]:
	"""``(items, errors, unchanged)``: what apply would do. Writes nothing."""
	now = load.cairo_now()
	cleaned = [_clean_row(r) for r in (rows or [])]
	ok = [r for r, err in cleaned if not err]
	data = _load(ok)
	items, errors, unchanged, seen = [], [], 0, set()
	planned = []
	for r, err in cleaned:
		key = r.get("source_key") or ""
		if not err and key in seen:
			err = "This source_key is given twice; the first row counts."
		if not err:
			seen.add(key)
			err = _row_problem(r, data, now)
		if err:
			errors.append({"source_key": key, "error": err})
			continue
		r["piece_id"] = (data["pieces"].get(key) or {}).get("name")  # its own stories are not a repeat
		planned.append(r)
	warnings = (
		_repeat_warnings(planned, _uses({f["asset"] for r in planned for f in r["frames"]}), _repeat_days())
		if planned
		else {}
	)
	for r in planned:
		it = _item(r, data)
		it["warnings"] = warnings.get(r["source_key"], [])
		if not it["changes"]:
			unchanged += 1
			continue
		items.append(it)
	return items, errors, unchanged


def _row_problem(r: dict, data: dict, now: datetime) -> str | None:
	found = blocked_terms.found(r["title"])
	if found:
		return f"The title shows {found.strip()}, which may not be published."
	if r["slot"] <= now:
		return f"slot_time {iso_dt(r['slot'])} is not in the future."
	if r["assignee"] not in data["persons"]:
		return f"{r['assignee']} is not a person in the Studio."
	ids = [f["asset"] for f in r["frames"]]
	twice = sorted({a for a in ids if ids.count(a) > 1})
	if twice:
		return "The same asset is in this story twice: " + ", ".join(twice) + "."
	missing = [a for a in ids if a not in data["assets"]]
	if missing:
		return "These assets do not exist: " + ", ".join(missing) + "."
	for a in ids:
		asset = data["assets"][a]
		if asset.get("archived"):
			return f"{a} is archived."
		bad = asset_rules.placement_errors(asset, in_frame=True, piece_use=r["use"])
		if bad:
			return " ".join(bad)
	p = data["pieces"].get(r["source_key"])
	if p:
		bad = _piece_problem(p)
		if bad:
			return bad
		posts = data["posts"].get(p["name"]) or []
		if any(x.get("status") == "Published" for x in posts) and not any(
			x.get("status") in OPEN_POSTS for x in posts
		):
			return f"The story of {p['name']} has already gone out; it is not changed."
	conflicts = content.conflicts_of("story", r["use"])
	return conflicts[0] if conflicts else None


def _open_post(posts) -> dict | None:
	return next((x for x in posts or () if x.get("status") in OPEN_POSTS), None)


def _item(r: dict, data: dict) -> dict:
	p = data["pieces"].get(r["source_key"])
	changes: list[dict] = []

	def change(field, label, was, now):
		if (was or None) != (now or None):
			changes.append({"field": field, "label": label, "was": was or None, "now": now or None})

	if p is None:
		action, stage = "create", None
		changes.append({"field": "piece", "label": "Piece", "was": None, "now": r["title"]})
	else:
		stage = p.get("stage")
		action = "adopt" if stage in LOADABLE else "update"
		change("title", "Title", p.get("title"), r["title"])
		change("use", "Use", p.get("use"), r["use"])
		if r["batch"]:
			change("batch", "Batch", p.get("batch"), r["batch"])
		change("assignee", "Assignee", p.get("assignee"), r["assignee"])
	have = [dict(f) for f in data["frames"].get((p or {}).get("current_version"), [])] if p else []
	new_version = _frame_key(have) != _frame_key(r["frames"])
	if new_version:
		changes.append(
			{
				"field": "version",
				"label": "Story version",
				"was": (p or {}).get("current_version"),
				"now": f"{len(r['frames'])} frame(s)",
			}
		)
	if stage not in KEPT:
		changes.append({"field": "stage", "label": "Stage", "was": stage, "now": "Approved"})
	post = _open_post(data["posts"].get((p or {}).get("name"))) if p else None
	if post is None:
		changes.append(
			{"field": "post", "label": "Story post", "was": None, "now": f"{MODE} {iso_dt(r['slot'])}"}
		)
	else:
		change("slot_time", "Slot", iso_dt(post.get("slot_time")), iso_dt(r["slot"]))
		change("posting_mode", "Goes out", post.get("posting_mode"), MODE)
		change("post_assignee", "Posted by", post.get("assignee"), r["assignee"])
		if r["note"]:
			change("note", "Note", post.get("studio_note"), r["note"])
	return {
		"id": r["source_key"], "source_key": r["source_key"], "action": action, "piece_id": (p or {}).get("name"),
		"title": r["title"], "stage": stage, "slot_time": iso_dt(r["slot"]), "assignee": r["assignee"],
		"frames": [f["asset"] for f in r["frames"]], "post_id": (post or {}).get("name"), "new_version": new_version,
		"changes": changes, "_row": r, "_post": (post or {}).get("name"),
	}  # fmt: skip


# ---- apply -----------------------------------------------------------------------------------


def _apply_row(it: dict) -> dict:
	r = it["_row"]
	name = it["piece_id"]
	from jarz_social.services.studio import pieces_api

	if name is None:
		made = pieces_api.create(
			{"title": r["title"], "format": "story", "use": r["use"], "assignee": r["assignee"]}
		)
		name = made["id"]
		frappe.db.set_value(PIECE, name, "source_key", r["source_key"], update_modified=False)
		if r["batch"]:
			pieces_api.update(name, {"batch": r["batch"]})
	else:
		cur = frappe.db.get_value(PIECE, name, ["title", "use", "batch", "assignee"], as_dict=True) or {}
		body = {k: r[k] for k in ("title", "use", "batch") if r[k] and (cur.get(k) or None) != r[k]}
		if body:
			pieces_api.update(name, body)
		if (cur.get("assignee") or None) != r["assignee"]:
			pieces_api.assign(name, {"assignee": r["assignee"]})
	if it["new_version"]:
		with flags_rules.story_job():
			versions_api.add(name, "story", [], [], [dict(f) for f in r["frames"]], r["title"])
	if frappe.db.get_value(PIECE, name, "stage") in LOADABLE:
		lifecycle.approve_story_by_job(name, JOB, APPROVAL_REASON)
	version = frappe.db.get_value(PIECE, name, "current_version")
	post = service_post.post_set(
		it["_post"], name, version, CHANNEL, r["slot"], None, MODE, None, r["assignee"], None, r["note"] or None, None,
	)  # fmt: skip
	return {
		"piece_id": name,
		"version_id": version,
		"post_id": post.get("post_id") or (post.get("post") or {}).get("id"),
		"stage": frappe.db.get_value(PIECE, name, "stage"),
	}


APPLY_LOCK = "stories_load_apply"
APPLY_LOCK_TTL_S = 3600  # well past 200 rows; released as soon as the apply ends
BUSY = "Another stories_load apply is still running. Nothing was changed: try again when it has finished."


def run(dry_run: bool, rows=None, **_params) -> dict:
	rows = rows or []
	if dry_run:
		return _run(True, rows)
	# One apply at a time. A client that times out and retries, or two people applying at once, would otherwise plan
	# against the same empty state and each create the same pieces (20 Dec 2026: 94 duplicates on production).
	from jarz_social.services.studio.errors import StudioValidationError
	from jarz_social.services.studio.jobs.base import acquire_lock, release_lock

	token = acquire_lock(APPLY_LOCK, APPLY_LOCK_TTL_S)
	if not token:
		raise StudioValidationError(BUSY)
	try:
		return _run(
			False, rows
		)  # planned inside the lock: a retry after the first apply finds those rows unchanged
	finally:
		release_lock(APPLY_LOCK, token)


def _run(dry_run: bool, rows: list) -> dict:
	items, errors, unchanged = _plan(rows)
	if not dry_run:
		done = []
		for it in items:
			try:
				it["result"] = _apply_row(it)
			except Exception as exc:
				frappe.db.rollback()  # this row only: every row before it was committed
				errors.append(
					{"source_key": it["source_key"], "error": str(getattr(exc, "message", None) or exc)[:300]}
				)
				continue
			frappe.db.commit()
			it["piece_id"] = it["result"]["piece_id"]
			it["post_id"] = it["result"]["post_id"]
			done.append(it)
		items = done
	for it in items:
		it.pop("_row", None)
		it.pop("_post", None)
	return {
		"counts": {
			"rows": len(rows),
			"create": sum(1 for i in items if i["action"] == "create"),
			"adopt": sum(1 for i in items if i["action"] == "adopt"),
			"update": sum(1 for i in items if i["action"] == "update"),
			"unchanged": unchanged,
			"warnings": sum(len(i.get("warnings") or ()) for i in items),
			"errors": len(errors),
			"error_rows": errors[:ERROR_ROWS_SHOWN],
		},
		"items": items,
	}
