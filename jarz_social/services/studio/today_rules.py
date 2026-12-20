"""What waits on a person today, derived from the state of the system (SYSTEM_DESIGN D3, DATA_MODEL 10).

One pure function, ``today_lines(person, facts, now)``: no database, no clock. ``facts`` is the plain dict
``today_facts.load`` builds with bulk queries; ``person`` is ``{"key", "role", "roles", "name"}``; ``now`` is a naive
Cairo datetime. Every line comes from the shapers in ``wire/today.py`` and carries the route that opens the exact
thing. Lines come back grouped by block in the role's block order and, inside a block, overdue first, then due
today, then waiting. ``blocks`` turns the lines into the contract's ``TodayBlock`` list.

Every threshold is a Studio rule read by the loader (``RULE_KEYS``); a rule that is not in the table fails loudly.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from jarz_social.services.studio import actual_rules, derived, post_rules, rule_changes, signals, stored_lines, words
from jarz_social.services.studio.timefmt import hhmm, parse_dt
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.services.studio.wire import today as wire

FOUNDER, LEAD, CREATOR, STORY = "Founder", "Marketing Lead", "Creator", "Story Lead"

# Block order per role. API_CONTRACT 3.2 fixes the first four lists; the entries marked (+) are blocks the person's
# own jobs need that the contract's list leaves out (BlockKey allows them): Founder due_today.
ROLE_ORDER = {
	FOUNDER: (
		"to_approve", "decisions", "ready_to_post", "due_today", "reads_missing", "didnt_go_out",
		"unplanned", "unconfirmed", "shoot_tomorrow", "ideas", "rules_changed", "advice", "warnings",
	),
	LEAD: (
		"blocked", "didnt_go_out", "due_today", "ready_to_post", "reads_missing", "unconfirmed", "shoot_tomorrow",
		"ads_due", "rules_changed", "advice", "warnings",
	),
	CREATOR: ("sent_back", "due_today", "shoot_tomorrow", "ready_to_post", "reads_missing", "didnt_go_out"),
	STORY: ("sent_back", "stories", "due_today", "didnt_go_out"),
}  # fmt: skip

# Every rule Today reads lives in the Studio rule table (jarz_studio/seed/rules.json); a missing one fails loudly.
RULE_KEYS = (
	"test_round_weekday", "test_round_weekday_2", "read_72h_offset", "read_d4_offset", "read_d7_offset", "trial_grace_h",
	"slot_lookahead_h", "today_line_cap", "ready_post_lead_min", "drift_missing_min", "drift_days",
	"today_unplanned_days", "today_task_days", "today_prep_days", "today_shoot_days", "today_approve_warn_days",
	"today_parked_days", "today_reads_days", "today_ads_days", "campaign_quiet_days",
)  # fmt: skip

PLANNED = ("Draft", "Checked", "Scheduled", "Failed")
HAND_CHANNELS = post_rules.HAND_CHANNELS
READ_CHANNELS = ("Feed reel", "Trial reel", "Trial reel → feed")
TRIAL = ("Trial reel", "Trial reel → feed")
OPEN_AD_STATES = ("", None, "Testing", "One more round")
SIGNAL_LEVEL = {
	"stop": "stop",
	"red": "stop",
	"bad": "stop",
	"warn": "warn",
	"action": "warn",
	"info": "info",
	"ok": "info",
}
FORMATS = ("reel", "trial", "static", "carousel", "story")  # the words for them: ``fmt.<format>`` in words/
STAGE_WORK = ("Script", "To shoot", "To edit")  # the words for the work at each: ``work.<stage>``
# Paid ACTION is the lead's (contract 1.8; Ali runs the buying): the paid rulebook and ad-match signals, the day-4 and
# day-7 ad reads and the weekly "launch the round" line show on the lead's Today whatever owner they name, never on the
# founder's, who reads paid results in More > Paid and the Today "Paid results" card instead.
PAID_SIGNAL_SRC = ("jobs-paid", "jobs-paid-budget", "jobs-ads-match")
BOTH_MANAGERS_SRC = PAID_SIGNAL_SRC  # kept for callers that import the old name
SECTION_ROUTE = {"paid": "/paid", "budget": "/paid", "signals": "/calendar", "ai": "/today"}


# ---- small helpers ----------------------------------------------------------------------------


def rule_value(rules, key):
	"""One Today rule from the loaded table; a rule that is not there fails loudly."""
	value = (rules or {}).get(key)
	if value in (None, ""):
		raise KeyError(f"The rule {key} is not in the Studio rules.")
	return value


def _rule(facts, key):
	return rule_value(facts.get("rules"), key)


def _dt(value) -> datetime | None:
	return parse_dt(value)


def _day(value) -> date | None:
	if value in (None, ""):
		return None
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	return date.fromisoformat(str(value)[:10])


def _midnight(d: date) -> datetime:
	return datetime(d.year, d.month, d.day)


def _dow(d: date):
	return words.dow(d)


def _when(dt: datetime, now: datetime):
	return words.when(dt, now)


def _days_since(since, now) -> int:
	s = _dt(since)
	return max(0, (now - s).days) if s else 0


def _waiting(days: int):
	return words.line("today.waiting_today") if days < 1 else words.line("today.waiting", days=words.count_days(days))


def _rank(due, now: datetime, timed: bool) -> int:
	"""0 overdue, 1 due today, 2 waiting."""
	if due is None:
		return 2
	d = _dt(due)
	if d.date() < now.date() or (timed and d < now and d.date() == now.date()):
		return 0
	return 1 if d.date() == now.date() else 2


def _sort_key(l):
	due = l["_due"]
	return (
		l["_rank"],
		_dt(due) if due is not None else datetime.max,
		-wire.LEVEL_RANK[l["level"]],
	)  # ties keep the loader's order


class _Ctx:
	"""The person, the facts and the clock, with the lookups every block shares."""

	def __init__(self, person, facts, now):
		self.p, self.f, self.now = person, facts, now
		self.key, self.role = person.get("key"), person.get("role")
		self.today = now.date()
		self.pieces = facts.get("pieces") or {}
		self.versions = facts.get("versions") or {}
		self.manager = self.role in (FOUNDER, LEAD)

	def rule(self, key):
		return _rule(self.f, key)

	def thumb(self, doctype, name):
		"""The picture ``today_thumbs`` found for the row behind a line, or None."""
		return (self.f.get("line_thumbs") or {}).get((doctype, name))

	def person_name(self, user_or_key):
		people = self.f.get("people") or {}
		return (people.get(user_or_key) or {}).get("full_name") or user_or_key or ""

	def state_of(self, post) -> dict:
		"""The one status of a post line (``post_state``): the piece stage, the clock, the missed grace rule."""
		return post_wire.state_fields(post, (self.piece_of_post(post) or {}).get("stage"), self.now, float(self.rule("trial_grace_h")))

	def piece_of_post(self, post):
		return self.pieces.get(post.get("studio_piece"))

	def version_of_post(self, post):
		name = post.get("studio_version") or (self.piece_of_post(post) or {}).get("current_version")
		return self.versions.get(name)

	# who
	def poster_is_me(self, post) -> bool:
		a, t = post.get("assignee"), post.get("assignee_team")
		if a:
			return a == self.key
		if t == "creators":
			return self.role == CREATOR
		if t == "claude":
			return False
		return self.role == (STORY if post.get("studio_channel") == "Story" else FOUNDER)

	def piece_is_mine(self, piece) -> bool:
		if not piece:
			return False
		a = piece.get("assignee")
		if a:
			return a == self.key
		if self.role == CREATOR:
			return piece.get("assignee_team") == "creators"
		if self.role == STORY:
			return piece.get("format") == "story"
		return False

	def post_visible(self, post) -> bool:
		if self.manager:
			return True
		if self.role == STORY:
			return post.get("studio_channel") == "Story" and self.poster_is_me(post)
		a, t = post.get("assignee"), post.get("assignee_team")
		return a == self.key or t == "creators" or self.piece_is_mine(self.piece_of_post(post))

	def task_is_mine(self, t) -> bool:
		if t.get("assignee"):
			return t["assignee"] == self.key
		team = t.get("assignee_team")
		if team == "creators":
			return self.role == CREATOR
		if team == "claude":
			return False
		return self.role == LEAD


# ---- blocks -----------------------------------------------------------------------------------


def _to_approve(c: _Ctx):
	warn_days = c.rule("today_approve_warn_days")
	for v in c.f.get("awaiting") or ():
		piece = c.pieces.get(v.get("piece")) or {}
		days = _days_since(piece.get("modified") or v.get("modified"), c.now)
		fmt = (
			words.term("fmt", piece.get("format"))
			if piece.get("format") in FORMATS
			else (v.get("kind") or "").capitalize()
		)
		label = piece.get("verdict_label")
		score = piece.get("score")
		badge = None
		if label:
			badge = f"{label} {score:g}" if isinstance(score, int | float) and score else label
		yield wire.line(
			"to_approve", v["name"], "version", piece.get("title") or v.get("title") or v["name"],
			f"/inbox/approve/{v['name']}",
			subtitle=words.joined([fmt, _waiting(days)]) if fmt else _waiting(days),
			level="warn" if days >= warn_days else "info", rank=2,
			thumb=(c.f.get("thumbs") or {}).get(v["name"]), ref=wire.ref("Studio Version", v["name"]),
			badge=badge, actions=("approve", "fix", "open"),
		)  # fmt: skip


def _decisions(c: _Ctx):
	warn_days = c.rule("today_approve_warn_days")
	for d in c.f.get("decisions") or ():
		days = _days_since(d.get("waiting_since") or d.get("creation"), c.now)
		yield wire.line(
			"decisions", d["name"], "decision", d.get("question") or d["name"], f"/inbox/decisions/{d['name']}",
			subtitle=_waiting(days), level="warn" if days >= warn_days else "info",
			ref=wire.ref("Studio Decision", d["name"]),
		)  # fmt: skip


def _ideas(c: _Ctx):
	n = int((c.f.get("counts") or {}).get("ideas") or 0)
	if not n:
		return
	newest = c.f.get("idea_newest")
	yield wire.line(
		"ideas", "ideas", "summary", words.line("today.ideas_waiting", n=n), "/inbox/ideas",
		subtitle=words.line("today.newest", title=newest) if newest else None,
	)  # fmt: skip


def _slot(post):
	return _dt(post.get("slot_time"))


def _hand_ready(c: _Ctx, post, slot) -> bool:
	version = c.version_of_post(post) or {}
	if not post_rules.hand_post_ready(
		status=post.get("status"), posting_mode=post.get("posting_mode"), studio_channel=post.get("studio_channel"),
		review_outcome=version.get("review_outcome"), post_how=post.get("post_how"), note=post.get("studio_note"),
	):  # fmt: skip
		return False
	return post_rules.hand_post_due(
		studio_channel=post.get("studio_channel"), slot_time=slot, now=c.now, lead_min=c.rule("ready_post_lead_min")
	)


def _posts(c: _Ctx):
	"""ready_to_post, stories, didnt_go_out, blocked from the planned posts; reads_missing from the published."""
	missed_min = timedelta(minutes=c.rule("drift_missing_min"))
	grace = timedelta(hours=c.rule("trial_grace_h"))
	back = c.now - timedelta(days=c.rule("drift_days"))
	ahead = c.now + timedelta(hours=c.rule("slot_lookahead_h"))
	for post in c.f.get("posts") or ():
		slot = _slot(post)
		if slot is None or post.get("status") in ("Cancelled", "Published", "Publishing"):
			continue
		if post.get("status") not in PLANNED or not c.post_visible(post):
			continue
		channel = post.get("studio_channel")
		title = post.get("title") or (c.piece_of_post(post) or {}).get("title") or post["name"]
		route = f"/calendar/post/{post['name']}"
		pref = wire.ref("Social Post", post["name"])
		on_my_plate = c.poster_is_me(post)
		story_today = (
			c.role == STORY
			and channel == "Story"
			and (post.get("posting_mode") or "") == "By hand"
			and slot.date() == c.today
			and on_my_plate
		)

		if story_today:
			frames = (c.f.get("frames") or {}).get(post.get("studio_version")) or []
			posted = sum(1 for fr in frames if fr.get("status") == "posted")
			decided = sum(1 for fr in frames if fr.get("status") in ("posted", "skipped"))
			n = len(frames)
			yield wire.line(
				"stories", post["name"], "post", title, route,
				subtitle=(
					words.line("today.frames", frames=words.count_frames(n), posted=posted, left=n - decided)
					if n
					else words.line("today.no_frames")
				),
				level="warn" if slot < c.now and decided < n else "info", due=slot, rank=_rank(slot, c.now, True),
				thumb=c.thumb("Social Post", post["name"]), ref=pref,
				badge=f"{posted}/{n}" if n else None, actions=("frame_set", "open"), state=c.state_of(post),
			)  # fmt: skip
			continue

		if on_my_plate and slot.date() >= c.today and _hand_ready(c, post, slot):
			passed = slot < c.now
			yield wire.line(
				"ready_to_post", post["name"], "post", title, route,
				subtitle=words.line("today.ready_post", channel=channel, when=_when(slot, c.now)),
				level="warn" if passed else "info", due=slot, rank=_rank(slot, c.now, True),
				thumb=c.thumb("Social Post", post["name"]), ref=pref,
				actions=("mark_posted", "open"), state=c.state_of(post),
			)  # fmt: skip
			continue

		limit = grace if channel in TRIAL else missed_min
		failed = post.get("status") == "Failed"
		if slot < c.now and slot >= back and (failed or slot + limit <= c.now):
			due_text = words.line("today.was_due", day=_dow(slot.date()), t=words.clock(slot))
			kind = post.get("studio_fail_kind")
			what = words.line({"Missed": "today.missed", "Refused": "today.refused"}.get(kind, "today.failed"))
			still = words.line("today.still", status=words.term("pstatus", post.get("status")))
			why = words.joined([channel, what, due_text]) if failed else words.joined([channel, due_text, still])
			yield wire.line(
				"didnt_go_out", post["name"], "post", title, route, subtitle=why, level="stop", due=slot,
				rank=_rank(slot, c.now, True), thumb=c.thumb("Social Post", post["name"]), ref=pref,
				actions=("wont_post", "open") if c.manager or (c.role == STORY and channel == "Story") else ("open",),
				state=c.state_of(post),
			)  # fmt: skip
			continue

		if c.role == LEAD and not failed and c.now <= slot <= ahead:
			yield from _blocked_post(c, post, slot, title, route, pref)


def _blocked_post(c: _Ctx, post, slot, title, route, pref):
	piece = c.piece_of_post(post)
	version = c.version_of_post(post)
	vname = (version or {}).get("name")
	final = (c.f.get("final_runs") or {}).get(vname) or {}
	blocker = derived.post_blocker(
		{"status": post.get("status"), "slot_time": slot, "channel": post.get("studio_channel")},
		piece, c.now,
		has_video_file=vname in (c.f.get("video_files") or ()),
		final_run_ok=bool(final.get("verdict") == "RUN" and not final.get("stale")),
		lookahead_h=c.rule("slot_lookahead_h"),
	)  # fmt: skip
	needs, waits_on, level = [], None, "warn"
	if blocker:
		reason = blocker["reason"]
		needs.append(reason.trimmed() if isinstance(reason, words.Line) else reason.rstrip("."))
		waits_on, level = blocker.get("waits_on"), blocker["level"]
	if not post.get("caption_ready") and not (post.get("caption") or "").strip():
		needs.append(words.line("today.no_caption"))
		waits_on = waits_on or derived.CLAUDE
		if slot - c.now <= timedelta(hours=derived.URGENT_HOURS):
			level = "stop"
	if not needs:
		return
	who = c.person_name(waits_on) if waits_on else None
	parts = [words.line("date.day_at", d=_dow(slot.date()), t=words.clock(slot)), *needs]
	if who:
		parts.append(words.line("today.waits_on", who=who))
	channel = post.get("studio_channel")
	yield wire.line(
		"blocked", post["name"], "post",
		words.line("today.post_title", channel=channel, title=title) if channel else words.line("today.post_title_plain", title=title),
		route, subtitle=words.joined(parts), level=level, due=slot, rank=2, ref=pref, state=c.state_of(post),
	)  # fmt: skip


def _reads(c: _Ctx):
	offset = c.rule("read_72h_offset")
	back = c.today - timedelta(days=c.rule("today_reads_days"))
	filed = c.f.get("reads") or set()
	for post in c.f.get("published") or ():
		if post.get("studio_channel") not in READ_CHANNELS or post["name"] in filed:
			continue
		slot = _slot(post)
		if slot is None or not (back <= slot.date() <= c.today - timedelta(days=offset)):
			continue
		if not c.post_visible(post):
			continue
		title = post.get("title") or post["name"]
		yield wire.line(
			"reads_missing", f"{post['name']}:72h", "read", title, f"/calendar/post/{post['name']}",
			subtitle=words.line("today.read_missing", channel=post.get("studio_channel"), day=_dow(slot.date())),
			level="warn", rank=2, thumb=c.thumb("Social Post", post["name"]), ref=wire.ref("Social Post", post["name"]), badge="72h",
		)  # fmt: skip


def _actuals(c: _Ctx):
	back = c.now - timedelta(days=c.rule("today_unplanned_days"))
	for a in c.f.get("actuals") or ():
		if not actual_rules.is_unplanned(a):
			continue
		at = _dt(a.get("posted_at"))
		if at is None or at < back:
			continue
		what = f"{(a.get('platform') or '').capitalize()} {a.get('kind') or 'post'}".strip()
		yield wire.line(
			"unplanned", a["name"], "actual",
			words.line("today.unplanned", what=what, day=_dow(at.date()), t=words.clock(at)), f"/calendar?actual={a['name']}",
			subtitle=words.line("today.unplanned_sub"), level="warn", rank=2,
			thumb=c.thumb("Studio Actual", a["name"]), ref=wire.ref("Studio Actual", a["name"]), actions=("match", "ignore"),
		)  # fmt: skip


def _ads(c: _Ctx):
	if c.role != LEAD:  # paid action is the lead's; the founder reads results only (contract 1.8)
		return
	d4, d7 = c.rule("read_d4_offset"), c.rule("read_d7_offset")
	rounds = c.f.get("rounds") or {}
	totals = c.f.get("ad_totals") or {}
	for ad in c.f.get("ads") or ():
		rnd = rounds.get(ad.get("round"))
		if not rnd or ad.get("state") not in OPEN_AD_STATES:
			continue
		launch = _day(rnd.get("launch_date"))
		if launch is None:
			continue
		set_at = _dt(ad.get("state_set_at"))
		which = None
		due7, due4 = launch + timedelta(days=d7), launch + timedelta(days=d4)
		if due7 <= c.today and (set_at is None or set_at.date() < due7):
			which, due = 7, due7
		elif due4 <= c.today and set_at is None:
			which, due = 4, due4
		if which is None:
			continue
		t = totals.get(ad.get("social_ad")) or {}
		parts = [words.term("adstate", ad.get("state") or "Testing")]
		if t.get("purchases"):
			parts += [
				words.count_purchases(t["purchases"]),
				words.line("today.egp_each", x=words.egp(round(t["spend"] / t["purchases"]))),
			]
		elif t:
			parts.append(words.line("today.no_purchases"))
		code = rnd.get("round_code") or rnd.get("name")
		yield wire.line(
			"ads_due", f"{ad['name']}:d{which}", "ad",
			words.line("today.ad_read", name=ad.get("ad_name") or ad["name"], day=which),
			f"/paid?round={code}", subtitle=words.joined(parts), level="warn", due=_midnight(due),
			rank=_rank(_midnight(due), c.now, False), thumb=c.thumb("Studio Ad", ad["name"]), ref=wire.ref("Studio Ad", ad["name"]), badge=f"d{which}",
		)  # fmt: skip
	if c.role == LEAD and c.today.weekday() in (
		c.rule("test_round_weekday"),
		c.rule("test_round_weekday_2"),
	):
		if not any(_day(r.get("launch_date")) == c.today for r in rounds.values()):
			queued = sum(1 for a in c.f.get("ads") or () if a.get("state") == "Queued")
			yield wire.line(
				"ads_due", f"round:{c.today.isoformat()}", "summary", words.line("today.launch_round"), "/paid",
				subtitle=words.line("today.in_queue", ads=words.count_ads(queued)) if queued else words.line("today.queue_empty"),
				level="warn", due=_midnight(c.today), rank=1,
			)  # fmt: skip


def _shoots(c: _Ctx):
	horizon = c.today + timedelta(days=c.rule("today_shoot_days"))
	prep = c.f.get("prep") or {}
	for s in c.f.get("shoots") or ():
		d = _day(s.get("shoot_date"))
		if d is None:
			continue
		status = s.get("status")
		if status in ("Shot", "Done", "Skipped"):
			continue
		done, total = prep.get(s["name"], (0, 0))
		hm = hhmm(s.get("shoot_time"))
		at = _midnight(d).replace(hour=int(hm[:2]), minute=int(hm[3:5])) if hm else _midnight(d)
		when = _when(at, c.now) if hm else _dow(d)
		subtitle = words.line("today.prep_of", when=when, done=done, total=total) if total else when
		if c.today <= d <= horizon:
			yield wire.line(
				"shoot_tomorrow", s["name"], "shoot", s.get("title") or s["name"], f"/shoots/{s['name']}",
				subtitle=subtitle, level="warn" if (done < total or d == c.today) else "info", due=at,
				rank=_rank(at, c.now, False) if d == c.today else 2, thumb=c.thumb("Studio Shoot", s["name"]), ref=wire.ref("Studio Shoot", s["name"]),
			)  # fmt: skip
		elif d < c.today and status in ("Idea", "Prep", "Ready") and c.manager:
			yield wire.line(
				"unconfirmed", s["name"], "shoot", s.get("title") or s["name"], f"/shoots/{s['name']}",
				subtitle=words.line("today.unconfirmed_shoot", day=_dow(d), status=words.term("sstatus", status)), level="warn", due=_midnight(d), rank=0,
				thumb=c.thumb("Studio Shoot", s["name"]), ref=wire.ref("Studio Shoot", s["name"]),
			)  # fmt: skip


def _task_route(t) -> str:
	if t.get("shoot"):
		return f"/shoots/{t['shoot']}"
	if t.get("piece"):
		return f"/pieces/{t['piece']}"
	if t.get("post"):
		return f"/calendar/post/{t['post']}"
	return f"/today?task={t['name']}"


def _tasks(c: _Ctx):
	horizon = c.today + timedelta(days=c.rule("today_task_days"))
	prep_to = c.today + timedelta(days=c.rule("today_prep_days"))
	shoots = {s["name"]: s for s in c.f.get("shoots") or ()}
	for t in c.f.get("tasks") or ():
		if t.get("done") or t.get("skipped") or not c.task_is_mine(t):
			continue
		ref = wire.ref("Studio Task", t["name"])
		if t.get("kind") == "prep":
			shoot = shoots.get(t.get("shoot")) or {}
			d = _day(shoot.get("shoot_date"))
			if d is None or not (c.today <= d <= prep_to):
				continue
			when = (
				words.line("today.shoot_today")
				if d == c.today
				else (
					words.line("today.shoot_tomorrow")
					if d == c.today + timedelta(days=1)
					else words.line("today.shoot_on", day=_dow(d))
				)
			)
			yield wire.line(
				"due_today", t["name"], "task", t.get("text") or t["name"], _task_route(t), subtitle=words.line("today.prep_list", when=when),
				due=None, rank=2, ref=ref, actions=("tick", "open"),
			)  # fmt: skip
			continue
		due = _day(t.get("due"))
		if due is None or due > horizon:
			continue
		at = _midnight(due)
		hm = hhmm(t.get("due_time"))
		timed = bool(hm)
		if timed:
			at = at.replace(hour=int(hm[:2]), minute=int(hm[3:5]))
		rank = _rank(at, c.now, timed)
		block = "unconfirmed" if (rank == 0 and due < c.today and c.manager) else "due_today"
		sub = (
			words.line("today.due_at", t=words.clock(at))
			if timed and due == c.today
			else (words.line("today.due_on", day=_dow(due)) if due != c.today else words.line("today.due_today"))
		)
		yield wire.line(
			block, t["name"], "task", t.get("text") or t["name"], _task_route(t), subtitle=sub,
			level="warn" if rank == 0 else "info", due=at, rank=rank, thumb=c.thumb("Studio Task", t["name"]), ref=ref, actions=("tick", "open"),
		)  # fmt: skip


def _my_pieces(c: _Ctx):
	"""sent_back (with the reason) and the work waiting on me by stage."""
	sent_back = (
		"sent_back" if "sent_back" in ROLE_ORDER[c.role] else "due_today"
	)  # Founder, Lead: a piece sent back is work due
	for p in c.f.get("my_pieces") or ():
		if p.get("parked") or not c.piece_is_mine(p):
			continue
		stage = p.get("stage")
		due = _day(p.get("due_date"))
		due_at = _midnight(due) if due else None
		ref = wire.ref("Studio Piece", p["name"])
		version = c.versions.get(p.get("current_version")) or {}
		if stage == "To edit" and version.get("review_outcome") == "Fix":
			who = c.person_name(version.get("reviewed_by") or version.get("legacy_reviewed_by"))
			reason = (version.get("review_reason") or "").strip()
			yield wire.line(
				sent_back, p["name"], "piece", p.get("title") or p["name"], f"/pieces/{p['name']}",
				subtitle=words.line("today.who_said", who=who, reason=reason)
				if who and reason
				else (reason or words.line("today.sent_back_fix")),
				level="warn", due=due_at, rank=_rank(due_at, c.now, False), thumb=c.thumb("Studio Piece", p["name"]), ref=ref, badge="Fix",
			)  # fmt: skip
		elif stage in STAGE_WORK and c.role in (CREATOR, STORY, LEAD, FOUNDER):
			rank = _rank(due_at, c.now, False)
			yield wire.line(
				"due_today", p["name"], "piece", p.get("title") or p["name"], f"/pieces/{p['name']}",
				subtitle=(
					words.line("today.work_due", work=words.line(f"work.{stage}"), day=_dow(due))
					if due
					else words.line(f"work.{stage}")
				),
				level="warn" if rank == 0 else "info", due=due_at, rank=rank, thumb=c.thumb("Studio Piece", p["name"]), ref=ref,
			)  # fmt: skip


def _parked(c: _Ctx):
	if c.role != LEAD:
		return
	limit = c.rule("today_parked_days")
	for p in c.f.get("my_pieces") or ():
		if not p.get("parked"):
			continue
		days = _days_since(p.get("parked_at"), c.now)
		if days >= limit:
			yield wire.line(
				"blocked", p["name"], "piece", p.get("title") or p["name"], f"/pieces/{p['name']}",
				subtitle=words.line("today.parked", days=words.count_days(days), stage=words.term("stage", p.get("stage"))),
				level="warn",
				thumb=c.thumb("Studio Piece", p["name"]),
				ref=wire.ref("Studio Piece", p["name"]),
			)  # fmt: skip


def _campaigns_quiet(c: _Ctx):
	"""One line per open campaign with no activity for ``campaign_quiet_days`` days (founder and lead): close it?"""
	if not c.manager:
		return
	limit = c.rule("campaign_quiet_days")
	for cp in c.f.get("campaigns_quiet") or ():
		days = _days_since(cp.get("last_activity"), c.now)
		if days >= limit:
			yield wire.line(
				"advice", f"campaign:{cp['name']}", "summary",
				words.line("today.campaign_quiet", title=cp.get("title") or cp["name"], days=words.count_days(days)),
				f"/library/campaign/{cp['name']}", level="info", ref=wire.ref("Studio Campaign", cp["name"]),
			)  # fmt: skip


def _loose_assets(c: _Ctx):
	"""One line for the Lead: finished creatives in the Library that no piece holds (API_CONTRACT 1.13)."""
	if c.role != LEAD:
		return
	n = len(c.f.get("loose_assets") or ())
	if n:
		yield wire.line(
			"blocked", "loose_assets", "summary", words.line("today.loose_assets", n=n), "/library?not_in_piece=1",
			subtitle=words.line("today.loose_assets_sub"), level="warn",
		)  # fmt: skip


def _signal_route(s) -> str:
	try:
		data = json.loads(s.get("ids_json") or "{}")
	except (TypeError, ValueError):
		data = {}
	route = data.get("route") if isinstance(data, dict) else None
	return (
		route
		if isinstance(route, str) and route.startswith("/")
		else SECTION_ROUTE.get(s.get("section"), "/today")
	)


def _signals(c: _Ctx):
	if not c.manager:
		return
	me = {str(x).lower() for x in (c.p.get("name"), c.key) if x}
	for s in c.f.get("signals") or ():
		if s.get("resolved"):
			continue
		owner = (s.get("owner_name") or "").strip()
		is_paid = s.get("src") in PAID_SIGNAL_SRC
		if is_paid and c.role != LEAD:  # paid action lines are the lead's only
			continue
		if c.role != FOUNDER and owner and owner.lower() not in me and not is_paid:
			continue
		level = SIGNAL_LEVEL.get(s.get("level"), "info")
		is_warning = s.get("section") != "ai" and signals.is_stop_sign(s.get("level"))
		yield wire.line(
			"warnings" if is_warning else "advice", s["name"], "signal", stored_lines.unpack(s.get("text_key"), s.get("text_params_json"), s.get("text")) or s["name"], _signal_route(s),
			subtitle=owner or None, level=level, thumb=c.thumb("Studio Signal", s["name"]), ref=wire.ref("Studio Signal", s["name"]), actions=("open", "resolve"),
		)  # fmt: skip


def _rules_changed(c: _Ctx):
	"""A line for each rule value added in the last 7 days: the rule, old to new, from which day."""
	for r in c.f.get("rule_changes") or ():
		unit = r.get("unit")
		yield wire.line(
			"rules_changed", f"rule:{r['rule']}:{r['valid_from'].isoformat()}", "summary",
			words.line(
				"today.rule_changed", label=rule_changes.label(r["rule"]), old=rule_changes.amount(r["old"], unit),
				new=rule_changes.amount(r["new"], unit),
			),
			"/settings?section=rules", subtitle=words.line("today.rule_from", day=_dow(r["valid_from"])),
			ref=wire.ref("Studio Rule", r["rule"]),
		)  # fmt: skip


def _scorecard(c: _Ctx):
	if not c.manager or c.today.weekday() != 6:  # Sunday
		return
	start = derived.week_start(c.today)
	card = c.f.get("scorecard")
	status = (card or {}).get("status") or "Not started"
	if status == "Reviewed":
		return
	yield wire.line(
		"due_today", f"scorecard:{start.isoformat()}", "summary", words.line("today.scorecard"), f"/results?week={start.isoformat()}",
		subtitle=words.line("today.scorecard_week", day=_dow(start), status=words.term("scstatus", status)), level="warn", due=_midnight(c.today), rank=1,
	)  # fmt: skip


def _to_rate(c: _Ctx):
	n = int((c.f.get("counts") or {}).get("to_rate") or 0)
	if n:
		yield wire.line(
			"due_today", "to_rate", "summary", words.line("today.to_rate", n=n), "/inbox",
			subtitle=words.line("today.to_rate_sub"),
		)  # fmt: skip


# ---- the whole day -----------------------------------------------------------------------------


def today_lines(person: dict, facts: dict, now: datetime) -> list[dict]:
	"""Every line this person has today, in the role's block order, each block overdue first, then due today, then
	waiting. A line whose block the role does not show is left out."""
	c = _Ctx(person, facts, now)
	order = ROLE_ORDER.get(person.get("role"))
	if not order:
		return []
	role = person["role"]
	makers = [_my_pieces, _tasks, _shoots, _posts, _to_rate]
	if role == FOUNDER:
		makers += [_to_approve, _decisions, _ideas, _reads, _actuals, _ads, _signals, _scorecard, _campaigns_quiet, _rules_changed]
	elif role == LEAD:
		makers += [_reads, _ads, _signals, _scorecard, _parked, _loose_assets, _campaigns_quiet, _rules_changed]
	elif role == CREATOR:
		makers += [_reads]
	lines = [l for make in makers for l in make(c) if l["_block"] in order]
	lines.sort(key=lambda l: (order.index(l["_block"]), *_sort_key(l)))
	return lines


def blocks(person: dict, lines: list[dict], counts: dict, cap: int) -> list[dict]:
	"""The contract's blocks: in the role's order, empty ones left out, lines capped, ``count`` the real total."""
	out = []
	for key in ROLE_ORDER.get(person.get("role"), ()):
		mine = [l for l in lines if l["_block"] == key]
		total = counts.get(key) if key in ("to_approve", "decisions", "ideas") else len(mine)
		if mine and total:
			out.append(wire.block(key, mine, total, cap))
	return out
