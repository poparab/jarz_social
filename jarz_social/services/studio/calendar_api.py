"""Logic behind the ``calendar`` endpoint group, read side (API_CONTRACT 3.7): ``range`` and ``post_get``.

The writes (post_set, post_move, mark_posted ...) and the checks belong to the posting package.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import frappe

from jarz_social.services.studio import actor, approval, calendar_facts, derived, hide, lifecycle_facts, paging, settings_api, tasks_api
from jarz_social.services.studio.errors import StudioNotFoundError, StudioValidationError
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.publish import story_bake
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.rules import get_rule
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


def sees_paid_lane(roles) -> bool:
	"""Who may read the paid lane of Plan (the test rounds and the budget steps): the founder and the marketing lead, and the
	script user that reads on their behalf. A creator or the story lead gets nothing paid there (restructure C, decision 5)."""
	return actor.can_review(roles) or actor.is_service(roles)


def range_(from_date, to_date, channel=None, status=None, assignee=None, modified_since=None, exclude_format=None) -> dict:
	hidden = hide.parse(exclude_format)
	start, end = _day(from_date, "from"), _day(to_date, "to")
	if end < start:
		raise StudioValidationError("to must not be before from.", field="to")
	if (end - start).days > MAX_WINDOW_DAYS:
		raise StudioValidationError(f"The window is at most {MAX_WINDOW_DAYS} days.", field="to")
	rule_service.preload()
	loader = Loader(memo=True)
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
	post_rows = hide.keep_posts(post_rows, hidden)  # a hidden format's post is left out, never reported as deleted
	post_rows = hide.drop_rejected_posts(post_rows)  # so is a rejected piece's (API_CONTRACT 1.13)
	post_rows.sort(key=lambda r: (str(r.get("slot_time") or ""), r["name"]))

	moment_rows, gone = _changed(
		"Studio Moment", modified_since, [["effective_date", "between", [lo, end.isoformat()]]],
		settings_api.MOMENT_FIELDS, "archived",
	)  # fmt: skip
	deleted.update(gone)
	paid_lane = sees_paid_lane(loader.roles)
	if not paid_lane:  # a budget step is a paid date (restructure C, decision 5)
		moment_rows = [r for r in moment_rows if r.get("kind") != "budget_step"]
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

	offsets = (int(get_rule("read_d4_offset")), int(get_rule("read_d7_offset")))
	round_rows: list[dict] = []
	if paid_lane:  # the test rounds are the paid lane of Plan: the founder and the marketing lead only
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
	shown = []
	for r in sorted(rows, key=lambda r: (str(r.get("launch_date") or ""), r["name"])):
		launch = _day(r["launch_date"], "launch_date")
		d4, d7 = launch + timedelta(days=offsets[0]), launch + timedelta(days=offsets[1])
		if any(start <= d <= end for d in (launch, d4, d7)):
			shown.append((r, launch, d4, d7))
	ads = (  # one read for every round shown (the live ads of each)
		get_all("Studio Ad", filters={"round": ["in", [r["name"] for r, *_ in shown]], "archived": ["!=", 1]}, fields=["round"])
		if shown
		else []
	)
	in_round: dict[str, int] = {}
	for a in ads:
		in_round[a["round"]] = in_round.get(a["round"], 0) + 1
	for r, launch, d4, d7 in shown:
		code = r.get("round_code") or r["name"]
		n_ads = in_round.get(r["name"], 0)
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
CHECK_DAYS = 60


def post_checks(post_id, row=None, check_rows=None) -> list[dict]:
	"""``[CheckItem]`` for one post, the union the contract describes (2.5, ``CheckItem``): the consistency checks
	R1 to R10 that are about this post (``calendar_checks``; a block is a stop sign, a warning a warning) and what
	stops it going out, as ``approval.publishable`` says (approval withdrawn, changed after approval, a newer
	version, the machine gate failing; each a stop sign). The R checks look at the window of the calendar checks
	(a few days back, ``CHECK_DAYS`` ahead); a post outside it has only the second kind. ``check_rows``: the rows of one
	``calendar_facts.run(CHECK_DAYS)`` already made, for a caller that checks many posts (the post watch job); None runs
	the checks for this post."""
	post, facts = lifecycle_facts.load_post_facts(post_id)
	history = post.get("status") in approval.HISTORY_STATUSES  # posted or won't post: pre-publish problems are over
	problems = [] if history else approval.publishable(post, facts)
	codes = {p["code"] for p in problems}
	out = [
		{"code": p["code"], "severity": "block", "message": p["message"]}
		for p in problems
		if p["code"] not in QUIET_CODES
		# a version that is not approved already says so; "changed after approval" would repeat it
		and not (p["code"] == "changed_after_approval" and "not_approved" in codes)
	]
	if (row or post).get("studio_channel"):
		rows = (
			calendar_facts.rows_for_post(post_id, CHECK_DAYS)
			if check_rows is None
			else [r for r in check_rows if r.get("post") == post_id]
		)
		out = [post_wire.check_item(r) for r in rows] + out
	return ([] if history else _preflight_items(post_id)) + out


def _preflight_items(post_id) -> list[dict]:
	"""What ``scheduling.advance`` found when the pre-flight stopped a dated Draft: one stop sign per problem."""
	from jarz_social.services.studio import scheduling

	row = frappe.db.get_value("Social Post", post_id, ["status", "preflight_ok", "preflight_report"], as_dict=True) or {}
	if row.get("status") not in scheduling.ADVANCEABLE or row.get("preflight_ok") or not row.get("preflight_report"):
		return []
	return [
		{"code": "preflight", "severity": "block", "message": text}
		for text in scheduling.problems_from_report(row["preflight_report"])
	]


def files_and_frames(row, version, loader) -> tuple[list, list]:
	"""The files (or the story frames) of a post: its own Post Asset rows, else those of the version."""
	if not version:
		return [], []
	if version.get("kind") == "story":
		frames = _frames(version, loader)
		return [], story_bake.decorate_frames(row["name"], frames, loader=loader)
	own = child_rows("Post Asset", "Social Post", [row["name"]], ["parent", "studio_media", "idx"]).get(row["name"], [])
	names = [r["studio_media"] for r in own if r.get("studio_media")]
	if not names:
		names = [r["media"] for r in loader.version_media_rows([version["name"]]).get(version["name"], [])]
	media = loader.media(names)
	return [media[n] for n in names if n in media], []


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
	brief = None
	if version:
		briefs = loader.version_briefs([version], {version["piece"]: (piece or {}).get("stage")})
		brief = briefs[version["name"]]
	files, frames = files_and_frames(row, version, loader)
	checks = post_checks(post_id, row)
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
