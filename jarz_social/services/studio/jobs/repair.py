"""Nightly repair and consistency (SYSTEM_DESIGN 4, DATA_MODEL 10 and 11).

1. In Live mode, ``lifecycle.restage`` runs over every piece that is not parked or archived. It recomputes the stage
   from the facts and writes it only when it differs (it also sends its own stage notifications). Nothing else is
   fixed by this job.
2. Then ``decide`` looks for what ``restage`` cannot or must not fix and reports each as a warning signal for
   Today (src ``jobs-repair``, the day's rows replaced on every run, rows that are fixed resolve):

   ``current``    a version's ``is_current`` flag, or the piece's ``current_version``, is not what the rule gives
   ``unapproved`` a scheduled post whose version is not approved
   ``hash``       a scheduled post whose approval hash is missing or no longer matches its content
   ``stage``      a piece with a live post but an earlier stage than that post implies
   ``no_post``    a piece In review, Approved or Scheduled (not parked) with no live post (section 11, R9)
   ``media``      a media row with neither an S3 key nor a CDN link

   The remaining section 11 checks (R1 to R8) need the launch moments and file readings and belong to the calendar
   checks (``calendar.checks``); they are not repeated here.

Shadow: runs there too, but only the checks; ``restage`` runs only in Live mode. It writes signals only in Shadow.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import lifecycle, post_rules, versions, words
from jarz_social.services.studio.jobs import base

SRC = "jobs-repair"
LIVE_POST_STATUSES = ("Draft", "Checked", "Scheduled", "Publishing", "Published", "Failed")  # section 11, R9
SCHEDULED_STATUSES = ("Scheduled", "Publishing")
STAGE_ORDER = ("Idea", "Script", "To shoot", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read")
NEEDS_POST_STAGES = ("In review", "Approved", "Scheduled")
MAX_ROWS = 200


def _at_least(stage: str | None, floor: str) -> bool:
	return stage in STAGE_ORDER and STAGE_ORDER.index(stage) >= STAGE_ORDER.index(floor)


def _row(code: str, key: str, level: str, text, owner: str, ids: dict) -> dict:
	return {"key": f"{code}:{key}", "level": level, "text": text, "owner": owner, "ids": {"code": code, **ids}}


def decide(pieces: Iterable[Mapping[str, Any]], media: Iterable[Mapping[str, Any]]) -> list[dict]:
	"""Signal rows for every failing check. ``pieces``: ``{name, title, stage, parked, archived, current_version,
	versions: [...], posts: [...]}`` (versions: ``name, version_no, hidden, tags, creation, is_current,
	review_outcome``; posts: ``name, status, studio_version, studio_channel, posting_mode, approval_hash,
	content_hash``). ``media``: media rows ``{name, s3_key, cdn_url}``."""
	out: list[dict] = []
	for p in pieces:
		if p.get("archived"):
			continue
		pname, title = p["name"], p.get("title") or p["name"]
		vers = list(p.get("versions") or ())
		posts = [x for x in p.get("posts") or () if x.get("status") != "Cancelled"]

		if vers or p.get("current_version"):
			want = versions.compute_is_current(vers, piece_owned=True)
			wrong = [v["name"] for v in vers if bool(v.get("is_current")) != (v["name"] == want)]
			if wrong or (p.get("current_version") or None) != want:
				out.append(_row("current", pname, "warn", words.line("sig.repair_current", title=title, want=want or words.line("sig.none")), "Claude", {"piece": pname, "versions": wrong, "expected": want}))

		by_version = {v["name"]: v for v in vers}
		for post in posts:
			needs_review = post_rules.review_required(post.get("posting_mode"), post.get("studio_channel"))
			if post.get("status") in SCHEDULED_STATUSES and needs_review:
				ver = by_version.get(post.get("studio_version"))
				if ver is None or ver.get("review_outcome") != "Approved":
					out.append(_row("unapproved", post["name"], "stop", words.line("sig.repair_unapproved", title=title), "Abdelrahman", {"piece": pname, "post": post["name"]}))
				elif not post.get("approval_hash") or post.get("approval_hash") != post.get("content_hash"):
					out.append(_row("hash", post["name"], "stop", words.line("sig.repair_hash", title=title), "Abdelrahman", {"piece": pname, "post": post["name"]}))

		if not p.get("parked"):
			stage = p.get("stage")
			if any(x.get("status") == "Published" for x in posts) and not _at_least(stage, "Posted"):
				out.append(_row("stage", pname, "warn", words.line("sig.repair_posted", title=title, stage=words.term("stage", stage)), "Claude", {"piece": pname, "stage": stage}))
			elif any(x.get("status") in SCHEDULED_STATUSES for x in posts) and not _at_least(stage, "Scheduled"):
				out.append(_row("stage", pname, "warn", words.line("sig.repair_scheduled", title=title, stage=words.term("stage", stage)), "Claude", {"piece": pname, "stage": stage}))
			if stage in NEEDS_POST_STAGES and not any(x.get("status") in LIVE_POST_STATUSES and x.get("slot_time") for x in posts):
				out.append(_row("no_post", pname, "warn", words.line("sig.repair_no_post", title=title, stage=words.term("stage", stage)), "Ali", {"piece": pname, "stage": stage}))

	for m in media:
		if not (m.get("s3_key") or "").strip() and not (m.get("cdn_url") or "").strip():
			out.append(_row("media", m["name"], "warn", words.line("sig.repair_media", name=m["name"]), "Claude", {"media": m["name"]}))
	return out[:MAX_ROWS]


# ------------------------------------------------------------------ facts and runner


def load_pieces() -> list[dict]:
	pieces = [
		dict(p)
		for p in frappe.get_all(
			"Studio Piece",
			filters={"archived": 0},
			fields=["name", "title", "stage", "parked", "archived", "current_version"],
			limit_page_length=0,
		)
	]
	names = [p["name"] for p in pieces]
	vers: dict = {}
	for v in frappe.get_all(
		"Studio Version",
		filters={"piece": ["in", names or ["-"]]},
		fields=["name", "piece", "version_no", "hidden", "tags", "creation", "is_current", "review_outcome"],
		limit_page_length=0,
	):
		vers.setdefault(v["piece"], []).append(dict(v))
	posts: dict = {}
	for x in frappe.get_all(
		"Social Post",
		filters={"studio_piece": ["in", names or ["-"]]},
		fields=["name", "studio_piece", "status", "studio_version", "studio_channel", "posting_mode", "slot_time", "approval_hash", "content_hash", "studio_fail_kind"],
		limit_page_length=0,
	):
		posts.setdefault(x["studio_piece"], []).append(dict(x))
	for p in pieces:
		p["versions"], p["posts"] = vers.get(p["name"], []), posts.get(p["name"], [])
	return pieces


def load_media() -> list[dict]:
	return [
		dict(m)
		for m in frappe.get_all(
			"Studio Media",
			filters={"s3_key": ["is", "not set"], "cdn_url": ["is", "not set"]},
			fields=["name", "s3_key", "cdn_url"],
			limit_page_length=0,
		)
	]


def _restage(piece: str) -> str | None:
	return lifecycle.restage(piece)


def _adopt() -> int:
	from jarz_social.services.studio import approval

	return len(approval.adopt_all_superseded()["adopted"])


def _run(ctx: base.Ctx) -> None:
	if ctx.live:
		# a post left on an older version of a piece whose current version is approved moves onto it (PC-00387)
		ctx.count("adopted", ctx.item("adopt superseded posts", _adopt) or 0)
		for p in frappe.get_all("Studio Piece", filters={"archived": 0, "parked": ["is", "not set"]}, fields=["name"], limit_page_length=0):
			ctx.count("pieces")
			if ctx.item(f"restage {p['name']}", _restage, p["name"]):
				ctx.count("restaged")
	rows = decide(load_pieces(), load_media())
	ctx.count("problems", base.write_signals(SRC, rows, ctx.today, ctx))


SPEC = base.JobSpec("repair", "Nightly repair and consistency", 1440, True, _run, "30 3 * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
