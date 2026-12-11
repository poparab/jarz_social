"""``today.get`` for a day other than today (API_CONTRACT 3.2): what the day holds, with no action on any line.

A person's Today is what waits on them now, so it only means something for today. For another day (past or
future) the answer is the day's plain list: the posts that were or are planned for it, the tasks due on it, the
shoot on it. Every line's ``actions`` is empty and ``counts`` is zero (the inbox is today's). Lines come out of
``wire.today.line`` like every other Today line; the posts and tasks follow the same "is it mine" rules as the
person's own Today (``today_rules._Ctx``), so a creator sees their own posts and the founder sees all.

Queries: the day's posts, tasks and shoots, the pieces of the posts: 4 to 6, however many lines.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from jarz_social.services.studio import today_rules, words
from jarz_social.services.studio.load import cairo_now, get_all
from jarz_social.services.studio.rules import get_rule
from jarz_social.services.studio.lookups import bulk
from jarz_social.services.studio.timefmt import hhmm, parse_dt
from jarz_social.services.studio.today_rules import STORY, _Ctx
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.services.studio.wire import today as wire

ZERO_COUNTS = {
	"to_approve": 0, "decisions": 0, "ideas": 0, "to_rate": 0, "unread_notifications": 0, "total": 0, "waiting_for_me": 0, "rate_open": 0,
}  # fmt: skip
TASK_FIELDS = ["name", "kind", "text", "assignee", "assignee_team", "due", "due_time", "done", "skipped", "shoot", "piece", "post"]
SHOOT_FIELDS = ["name", "title", "shoot_date", "shoot_time", "status"]
PIECE_FIELDS = ["name", "title", "format", "stage", "assignee", "assignee_team", "current_version"]


def _midnight(day) -> datetime:
	return datetime(day.year, day.month, day.day)


def lines(person: dict, day) -> list[dict]:
	"""Every line of ``day`` for ``person``, ordered by time, each with ``actions`` empty."""
	lo, hi = _midnight(day), _midnight(day) + timedelta(days=1)
	posts = get_all(
		"Social Post",
		filters=[["studio_channel", "is", "set"], ["slot_time", ">=", lo], ["slot_time", "<", hi]],
		fields=post_wire.POST_FIELDS,
		order_by="slot_time asc",
	)
	pieces = bulk("Studio Piece", [p.get("studio_piece") for p in posts], PIECE_FIELDS)
	posts = [p for p in posts if (pieces.get(p.get("studio_piece")) or {}).get("stage") != "Rejected"]  # Today never shows it
	shoots = (
		[]
		if person["role"] == STORY
		else get_all(
			"Studio Shoot", filters={"archived": ["!=", 1], "shoot_date": day}, fields=SHOOT_FIELDS, order_by="shoot_time asc"
		)
	)
	tasks = get_all(
		"Studio Task",
		filters={"archived": ["!=", 1]},
		or_filters=[["due", "=", day], ["shoot", "in", [s["name"] for s in shoots]]] if shoots else [["due", "=", day]],
		fields=TASK_FIELDS,
		order_by="sort_order asc",
	)
	ctx = _Ctx(person, {"pieces": pieces, "versions": {}}, hi)
	out: list[dict] = []
	grace_h, clock_now = float(get_rule("trial_grace_h")), cairo_now()
	for post in posts:
		if not ctx.post_visible(post):
			continue
		slot = parse_dt(post.get("slot_time"))
		title = post.get("title") or (pieces.get(post.get("studio_piece")) or {}).get("title") or post["name"]
		sub = words.joined([post.get("studio_channel"), words.clock(slot), words.term("pstatus", post.get("status"))])
		out.append(
			wire.line(
				"day_posts", post["name"], "post", title, f"/calendar/post/{post['name']}", subtitle=sub, due=slot,
				level="warn" if post.get("status") == "Failed" else "info",
				ref=wire.ref("Social Post", post["name"]), actions=(),
				state=post_wire.state_fields(post, (pieces.get(post.get("studio_piece")) or {}).get("stage"), clock_now, grace_h),
			)  # fmt: skip
		)
	for t in tasks:
		if t.get("skipped") or not ctx.task_is_mine(t):
			continue
		if t.get("kind") == "prep" and t.get("shoot") not in {s["name"] for s in shoots}:
			continue
		at = hhmm(t.get("due_time"))
		due = _midnight(day).replace(hour=int(at[:2]), minute=int(at[3:5])) if at else None
		out.append(
			wire.line(
				"day_tasks", t["name"], "task", t.get("text") or t["name"], today_rules._task_route(t),
				subtitle=words.line("today.due_at", t=at) if at else None, due=due,
				badge="done" if t.get("done") else None, ref=wire.ref("Studio Task", t["name"]), actions=(),
			)  # fmt: skip
		)
	for s in shoots:
		at = hhmm(s.get("shoot_time"))
		out.append(
			wire.line(
				"day_shoots", s["name"], "shoot", s.get("title") or s["name"], f"/shoots/{s['name']}",
				subtitle=words.joined([at, words.term("sstatus", s.get("status"))]) if at else words.term("sstatus", s.get("status")),
				due=_midnight(day).replace(hour=int(at[:2]), minute=int(at[3:5])) if at else None,
				ref=wire.ref("Studio Shoot", s["name"]), actions=(),
			)  # fmt: skip
		)
	return out


def blocks(found: list[dict], cap: int) -> list[dict]:
	"""The day's blocks in a fixed order (shoot, posts, tasks); a line with no time sorts after the timed ones."""
	out = []
	for key in ("day_shoots", "day_posts", "day_tasks"):
		mine = [l for l in found if l["_block"] == key]
		mine.sort(key=lambda l: (l["_due"] is None, l["_due"] or datetime.max, l["id"]))
		if mine:
			out.append(wire.block(key, mine, len(mine), cap))
	return out
