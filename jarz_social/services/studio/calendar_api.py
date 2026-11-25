"""Logic behind the ``calendar`` endpoint group, read side (API_CONTRACT 3.7): ``range`` and ``post_get``.

The writes (post_set, post_move, mark_posted ...) and the checks belong to the posting package.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import frappe

from jarz_social.services.studio import approval, derived, lifecycle_facts, paging, settings_api, tasks_api
from jarz_social.services.studio.errors import StudioNotFoundError, StudioValidationError
from jarz_social.services.studio.load import Loader, get_all, rule_or
from jarz_social.services.studio.lookups import bulk, child_rows
from jarz_social.services.studio.timefmt import hhmm, iso_date, now_iso
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.services.studio.wire import version as version_wire

MAX_WINDOW_DAYS = 92
TEAM_KEYS = ("claude", "creators")
SHOOT_FIELDS = ["name", "title", "shoot_date", "shoot_time", "status"]
ROUND_FIELDS = ["name", "round_code", "title", "launch_date"]


def _day(value, field) -> date:
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	try:
		return date.fromisoformat(str(value)[:10])
	except ValueError:
		raise StudioValidationError(f"{field} must be a date like 2026-11-25.", field=field) from None


def _changed(doctype, since, filters, fields, archived_field=None):
	got = paging.changed_since(doctype, since, filters=filters, fields=fields, archived_field=archived_field)
	return got["items"], got["deleted"]


def range_(from_date, to_date, channel=None, status=None, assignee=None, modified_since=None) -> dict:
	start, end = _day(from_date, "from"), _day(to_date, "to")
	if end < start:
		raise StudioValidationError("to must not be before from.", field="to")
	if (end - start).days > MAX_WINDOW_DAYS:
		raise StudioValidationError(f"The window is at most {MAX_WINDOW_DAYS} days.", field="to")
	loader = Loader()
	lo, hi = start.isoformat(), (end + timedelta(days=1)).isoformat()
	deleted: set[str] = set()

	post_filters = [["studio_channel", "is", "set"], ["slot_time", ">=", lo], ["slot_time", "<", hi]]
	if channel:
		post_filters.append(["studio_channel", "=", channel])
	if status:
		post_filters.append(["status", "=", status])
	if assignee:
		post_filters.append(["assignee_team" if assignee in TEAM_KEYS else "assignee", "=", assignee])
	post_rows, gone = _changed("Social Post", modified_since, post_filters, post_wire.POST_FIELDS)
	deleted.update(gone)
	post_rows.sort(key=lambda r: (str(r.get("slot_time") or ""), r["name"]))

	moment_rows, gone = _changed(
		"Studio Moment", modified_since, [["effective_date", "between", [lo, end.isoformat()]]],
		settings_api.MOMENT_FIELDS, "archived",
	)  # fmt: skip
	deleted.update(gone)
	moment_rows.sort(key=lambda r: (str(r.get("effective_date") or ""), r["name"]))

	shoot_rows, gone = _changed(
		"Studio Shoot",
		modified_since,
		[["shoot_date", "between", [lo, end.isoformat()]]],
		SHOOT_FIELDS,
		"archived",
	)
	deleted.update(gone)
	shoot_rows.sort(key=lambda r: (str(r.get("shoot_date") or ""), r["name"]))

	offsets = (int(rule_or("read_d4_offset", 3)), int(rule_or("read_d7_offset", 7)))
	round_rows, gone = _changed(
		"Studio Round", modified_since,
		[["launch_date", "between", [(start - timedelta(days=max(offsets))).isoformat(), end.isoformat()]]],
		ROUND_FIELDS, "archived",
	)  # fmt: skip
	deleted.update(gone)

	task_rows, gone = _changed(
		"Studio Task",
		modified_since,
		[["due", "between", [lo, end.isoformat()]]],
		tasks_api.TASK_FIELDS,
		"archived",
	)
	deleted.update(gone)
	task_rows.sort(key=lambda r: (str(r.get("due") or ""), str(r.get("due_time") or ""), r["name"]))

	return {
		"from": start.isoformat(),
		"to": end.isoformat(),
		"posts": loader.post_summaries(post_rows),
		"moments": settings_api._hydrate_moments(moment_rows, loader.roles),
		"shoots": _shoot_briefs(shoot_rows),
		"rounds": _round_briefs(round_rows, start, end, offsets),
		"tasks": tasks_api.task_list(task_rows, loader.roles, loader.me),
		"deleted": sorted(deleted),
		"server_time": now_iso(),
	}


def _shoot_briefs(rows) -> list[dict]:
	shots = (
		get_all(
			"Studio Shot",
			filters={"shoot": ["in", [r["name"] for r in rows]], "archived": ["!=", 1]},
			fields=["shoot", "done"],
		)
		if rows
		else []
	)
	n: dict[str, int] = {}
	done: dict[str, int] = {}
	for s in shots:
		n[s["shoot"]] = n.get(s["shoot"], 0) + 1
		done[s["shoot"]] = done.get(s["shoot"], 0) + (1 if s.get("done") else 0)
	return [
		{
			"id": r["name"],
			"title": r.get("title"),
			"shoot_date": iso_date(r.get("shoot_date")),
			"shoot_time": hhmm(r.get("shoot_time")),
			"status": r.get("status"),
			"n_shots": n.get(r["name"], 0),
			"n_done": done.get(r["name"], 0),
		}
		for r in rows
	]


def _round_briefs(rows, start: date, end: date, offsets) -> list[dict]:
	out = []
	for r in sorted(rows, key=lambda r: (str(r.get("launch_date") or ""), r["name"])):
		launch = _day(r["launch_date"], "launch_date")
		d4, d7 = launch + timedelta(days=offsets[0]), launch + timedelta(days=offsets[1])
		if not any(start <= d <= end for d in (launch, d4, d7)):
			continue
		code = r.get("round_code") or r["name"]
		n_ads = frappe.db.count("Studio Ad", {"round": r["name"], "archived": ["!=", 1]})
		out.append(
			{
				"code": code,
				"title": r.get("title") or None,
				"launch_date": launch.isoformat(),
				"d4_date": d4.isoformat(),
				"d7_date": d7.isoformat(),
				"n_ads": int(n_ads or 0),
			}
		)
	return out


# ---- one post --------------------------------------------------------------------------------


# What a post's own state says about sending it, minus what is true of every post until it is scheduled.
QUIET_CODES = ("shadow_mode", "not_scheduled")


def post_checks(post_id) -> list[dict]:
	"""``[CheckItem]`` for one post: what stops it going out, as ``approval.publishable`` says (approval withdrawn,
	changed after approval, a newer version, the machine gate failing). Every one is a stop sign (``block``)."""
	post, facts = lifecycle_facts.load_post_facts(post_id)
	return [
		{"code": p["code"], "severity": "block", "message": p["message"]}
		for p in approval.publishable(post, facts)
		if p["code"] not in QUIET_CODES
	]


def post_get(post_id) -> dict:
	from jarz_social.services.studio.pieces_api import _reads

	rows = frappe.get_all(
		"Social Post", filters={"name": post_id}, fields=post_wire.POST_FIELDS, limit_page_length=1
	)
	if not rows or not (rows[0].get("studio_channel") or rows[0].get("studio_piece")):
		raise StudioNotFoundError()
	row = rows[0]
	loader = Loader()
	summary = loader.post_summaries([row])[0]
	piece = bulk(
		"Studio Piece", [row.get("studio_piece")], ["title", "format", "stage", "current_version"]
	).get(row.get("studio_piece"))
	vname = row.get("studio_version") or (piece or {}).get("current_version")
	version = bulk("Studio Version", [vname], version_wire.VERSION_FIELDS).get(vname) if vname else None
	files, frames, brief = [], [], None
	if version:
		briefs = loader.version_briefs([version], {version["piece"]: (piece or {}).get("stage")})
		brief = briefs[version["name"]]
		if version.get("kind") == "story":
			frames = _frames(version, loader)
		else:
			own = child_rows("Post Asset", "Social Post", [post_id], ["parent", "studio_media", "idx"]).get(
				post_id, []
			)
			names = [r["studio_media"] for r in own if r.get("studio_media")]
			if not names:
				names = [
					r["media"] for r in loader.version_media_rows([version["name"]]).get(version["name"], [])
				]
			media = loader.media(names)
			files = [media[n] for n in names if n in media]
	checks = post_checks(post_id)
	return post_wire.post(
		row,
		summary=summary,
		files=files,
		frames=frames,
		version_brief=brief,
		checks=checks,
		caption_problems=derived.caption_problems(row.get("caption")) if row.get("studio_channel") else [],
		reads=_reads([row], loader),
		roles=loader.roles,
	)


def _frames(version, loader) -> list[dict]:
	rows = loader.version_frame_rows([version["name"]]).get(version["name"], [])
	assets = bulk("Studio Asset", [r["asset"] for r in rows], ["title", "kind", "media"])
	media = loader.media([a.get("media") for a in assets.values()])
	counts: dict[str, int] = {}
	for c in get_all(
		"Comment",
		filters={
			"reference_doctype": "Studio Version",
			"reference_name": version["name"],
			"comment_type": "Comment",
		},
		fields=["studio_frame"],
	):
		if c.get("studio_frame"):
			counts[c["studio_frame"]] = counts.get(c["studio_frame"], 0) + 1
	return version_wire.story_frames(rows, assets, media, counts, loader.people)
