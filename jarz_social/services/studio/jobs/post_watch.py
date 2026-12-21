"""Post watch: a system post due soon that the publisher would refuse is flagged early, not found after its slot.

Why (20 Dec 2026): the 20:00 feed reel SP-2026-00256 pointed at v3 of its piece while v4 to v6 had been added on 12 Dec.
The publisher refused it at 20:00 ("A newer version of the piece exists") and the block had sat on the post for 8 days
with nobody told. The old review-jobs ``checks`` job flagged slots 48 h ahead; nothing in the ERPNext Studio did.

Hand posts too (21 Dec 2026): the 124 stories of the Dec-Jan load stayed Draft behind a stopped pre-flight and never
reached the poster's list, with nobody told. A ``By hand`` post still Draft or Checked in the window is watched the same way.

Every hour, for every post ``By system`` that is Draft, Checked or Scheduled with its slot from now to
``slot_lookahead_h`` hours ahead (a Studio rule), it runs the post's own checks, the ones the post screen shows as
``Post.checks`` (``calendar_api.post_checks``: what ``approval.publishable`` says, the consistency checks R1 to R10 that
are about the post, and a stopped pre-flight). No rule is written twice: whatever ``post_checks`` calls a stop sign
(``severity`` ``block``) is what this job flags, so ``not_current``, ``not_approved``, ``changed_after_approval``, a
machine-gate fail and a block-level calendar check all count.

For each such post:

* one Today line, src ``jobs-post-watch``, level ``stop`` (the Warnings block), no owner, so the founder and the lead
  both see it; the day's rows are replaced on every run and earlier days' rows are closed, so a fixed post drops off;
* one notification (``post_blocked``) to the founder and the lead, at most once per post per day (``notify`` dedupes on
  user, document, event and day). Notifications go out only when the Studio is Live; in Shadow only the lines are written.

Only reads posts and writes signals and notifications; it changes no post.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import calendar_api, calendar_facts, notify, words
from jarz_social.services.studio.jobs import base

SRC = "jobs-post-watch"
EVENT = notify.POST_BLOCKED
MODE = "By system"
HAND = "By hand"
WATCH_STATUSES = ("Draft", "Checked", "Scheduled")  # Failed is already a "didn't go out" line on Today
# A hand post that is Scheduled is on the poster's list; one still Draft or Checked near its slot never reaches it.
HAND_STATUSES = ("Draft", "Checked")


def watched(posting_mode, status) -> bool:
	"""A system post the publisher may refuse, or a hand post that has not reached the poster's "ready to post" list."""
	if posting_mode == MODE:
		return status in WATCH_STATUSES
	return posting_mode == HAND and status in HAND_STATUSES
RULE_KEY = "slot_lookahead_h"


def blocks(checks: Iterable[Mapping[str, Any]]) -> list[dict]:
	"""The stop signs among a post's ``CheckItem`` rows, one per code, in their order."""
	seen, out = set(), []
	for c in checks or ():
		if c.get("severity") != "block" or c.get("code") in seen:
			continue
		seen.add(c.get("code"))
		out.append(dict(c))
	return out


def decide(posts: Iterable[Mapping[str, Any]], now: datetime, lookahead_h: float) -> list[dict]:
	"""Facts in, warnings out. ``posts``: ``{name, title, channel, slot, posting_mode, status, checks: [CheckItem]}``
	(``slot`` a naive Cairo datetime). Returns one ``{key, level, text, owner, ids, post, title, body}`` per post due in
	the window (now to now + ``lookahead_h`` hours) that has at least one stop sign, soonest first."""
	ahead = now + timedelta(hours=float(lookahead_h))
	out: list[dict] = []
	for p in sorted(posts, key=lambda r: (base.wall(r.get("slot")) or datetime.max, str(r.get("name")))):
		slot = base.wall(p.get("slot"))
		if slot is None or not (now <= slot <= ahead):
			continue
		if not watched(p.get("posting_mode"), p.get("status")):
			continue
		stops = blocks(p.get("checks"))
		if not stops:
			continue
		title = p.get("title") or p["name"]
		channel = p.get("channel") or ""
		when = words.when(slot, now)
		why = words.joined([s.get("message") or s.get("code") for s in stops], sep=" ")
		route = f"/calendar/post/{p['name']}"
		out.append(
			{
				"key": f"post-watch:{p['name']}",
				"level": "stop",
				"text": words.line("sig.post_blocked", channel=channel, title=title, when=when, why=why),
				"owner": "",
				"ids": {"post": p["name"], "route": route, "codes": [s.get("code") for s in stops]},
				"post": p["name"],
				"title": words.line("note.post_blocked", title=title),
				"body": words.line("note.post_blocked_body", channel=channel, when=when, why=why),
				"route": route,
			}
		)
	return out


# ------------------------------------------------------------------ facts


def load(now: datetime, lookahead_h: float) -> list[dict]:
	"""The system posts due in the window, each with its ``Post.checks`` (the calendar checks run once for all)."""
	ahead = now + timedelta(hours=float(lookahead_h))
	rows = frappe.get_all(
		"Social Post",
		filters={
			"posting_mode": ["in", [MODE, HAND]],
			"status": ["in", list(WATCH_STATUSES)],
			"slot_time": ["between", [now, ahead]],
			"studio_piece": ["is", "set"],
		},
		fields=["name", "status", "posting_mode", "studio_channel", "slot_time", "studio_piece"],
		order_by="slot_time asc",
		limit_page_length=0,
	)
	rows = [r for r in rows if watched(r.get("posting_mode"), r.get("status"))]
	if not rows:
		return []
	titles = {
		r["name"]: r.get("title")
		for r in frappe.get_all(
			"Studio Piece", filters={"name": ["in", sorted({r["studio_piece"] for r in rows})]}, fields=["name", "title"], limit_page_length=0
		)
	}
	check_rows = calendar_facts.run(calendar_api.CHECK_DAYS)
	out = []
	for r in rows:
		out.append(
			{
				"name": r["name"],
				"title": titles.get(r["studio_piece"]),
				"channel": r.get("studio_channel"),
				"slot": r.get("slot_time"),
				"posting_mode": r.get("posting_mode"),
				"status": r.get("status"),
				"checks": calendar_api.post_checks(r["name"], r, check_rows=check_rows),
			}
		)
	return out


def _tell(warning: Mapping[str, Any], users: list[str]) -> int:
	return len(notify.notify(EVENT, users, warning["title"], warning["body"], ("Social Post", warning["post"]), warning["route"]))


def _run(ctx: base.Ctx) -> None:
	lookahead = float(base.rule(RULE_KEY))
	posts = load(ctx.now, lookahead)
	ctx.count("checked", len(posts))
	out = decide(posts, ctx.now, lookahead)
	ctx.count("flagged", len(out))
	base.write_signals(SRC, out, ctx.today, ctx)
	base.resolve_earlier([SRC], ctx.today)
	base.commit()
	if not ctx.live:
		return
	users = base.recipients()
	for w in out:
		sent = ctx.item(f"notify {w['post']}", _tell, w, users)
		ctx.count("notified", sent or 0)


SPEC = base.JobSpec("post_watch", "Post watch", 60, True, _run, "10 * * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
