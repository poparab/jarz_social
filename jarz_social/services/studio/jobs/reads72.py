"""72-hour reads (SYSTEM_DESIGN 4 "72-hour read job: Keep", DATA_MODEL 5.3 and 10 "Reads due").

For every published reel (``Feed reel``, ``Trial reel``, ``Trial reel -> feed``) whose read window has opened
(slot date + rule ``read_72h_offset``) and that has no ``Post Results`` row with ``age_bucket = 72h``, fetch the
numbers through the app's existing results code (``services/insights.pull_post``), store the 72h row
(``source = api``) and the Post Results controller calls ``lifecycle.on_read_filed``, which moves the piece to Read.

The 3-second hold is ``100 - reels_skip_rate`` (``readings.hold3_from_skip_rate``, the rule of the live system's
``ig_trial.py``). The read is filed automatically when the pulled row carries a skip rate; only when the API returned
none is it left for a person: the founder is told the hold is "not available from the API" and enters it by hand
(``results.read_set``). That is not a failed try, so nothing is retried.

A failure is logged and retried on the next run. After ``read_fetch_max_tries`` tries (rule) the job stops
fetching that post, writes a warning signal and tells the founder (``read_due``) that it must be filed by hand;
the notification repeats once a day until it is filed. Writes results and notifies, so it does NOT run in Shadow.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import lifecycle, readings, lifecycle_facts, notify, results_rules, words
from jarz_social.services.studio.common import to_date
from jarz_social.services.studio.jobs import base

READ_CHANNELS = ("Feed reel", "Trial reel", "Trial reel → feed")
LOOKBACK_DAYS = 30
MAX_PER_RUN = 20
TRIES_TTL_S = 14 * 24 * 3600
SRC = "jobs-reads72"
RESULT_COPY = (
	"reach", "views", "shares", "saves", "likes", "comments_count", "avg_watch_time_ms",
	"total_watch_time_ms", "skip_rate", "shares_per_reach", "fb_reach", "fb_views", "raw",
)  # fmt: skip


NOT_AVAILABLE = "not available from the API"


class HoldNotAvailable(Exception):
	"""The pulled row has no 3-second hold: a person enters it."""


def hold3_from_row(row) -> float | None:
	"""The hold of a pulled row: from its skip rate through the one function (``readings``)."""
	return readings.hold3_from_skip_rate(row.get("skip_rate"))


def _hand_line(h: Mapping[str, Any], title: str):
	"""The signal for a read that has to be filed by hand (its English is the sentence this job always wrote)."""
	if h.get("not_available"):
		return words.line("sig.read72_hand", title=title, na=words.line("sig.not_available"))
	if h.get("no_media_id"):
		return words.line("sig.read72_noid", title=title)
	return words.line("sig.read72_tries", title=title, tries=words.count_tries(h["tries"]))


def decide(posts: Iterable[Mapping[str, Any]], done: Iterable[str], tries: Mapping[str, int], today: date, offset: int, max_tries: int) -> list[dict]:
	"""Which reads to fetch (``fetch``) and which to hand over to a person (``give_up``).

	``posts``: ``name, status, studio_channel, slot_time, ig_media_id``. ``done``: posts that have a 72h row.
	``tries``: failed fetches so far per post. Oldest slot first.
	"""
	done = set(done)
	out = []
	for p in sorted(posts, key=lambda r: (str(r.get("slot_time")), r["name"])):
		if p.get("status") != "Published" or p.get("studio_channel") not in READ_CHANNELS or p["name"] in done:
			continue
		slot = to_date(p.get("slot_time"))
		if slot is None or today < results_rules.read_opens_on(slot, offset):
			continue
		n = int(tries.get(p["name"], 0))
		if n >= max_tries or not p.get("ig_media_id"):
			out.append({"post": p["name"], "action": "give_up", "tries": n, "no_media_id": not p.get("ig_media_id")})
		else:
			out.append({"post": p["name"], "action": "fetch", "tries": n})
	return out


def plan_row(post: Mapping[str, Any], source_row: Mapping[str, Any], now: datetime, offset: int) -> tuple[dict | None, list[str]]:
	"""The 72h Post Results values from a freshly pulled row, and the rule errors that stop filing it."""
	values = {k: source_row.get(k) for k in RESULT_COPY if source_row.get(k) is not None}
	hold3 = hold3_from_row(source_row)
	errors = results_rules.results_72h_errors(
		age_bucket="72h",
		post_status=post.get("status"),
		hold3_pct=hold3,
		slot_date=to_date(post.get("slot_time")),
		today=now.date(),
		other_72h_rows=0,
		offset_days=offset,
	)
	if errors:
		return None, errors
	values["hold3_pct"] = hold3
	return values, []


# ------------------------------------------------------------------ facts and runner


def _tries_key(post: str) -> str:
	return f"studio_read72_tries:{post}"


def _get_tries(posts: Iterable[str]) -> dict:
	cache = frappe.cache()
	return {p: int(cache.get_value(_tries_key(p)) or 0) for p in posts}


def _bump_tries(post: str) -> int:
	n = int(frappe.cache().get_value(_tries_key(post)) or 0) + 1
	frappe.cache().set_value(_tries_key(post), n, expires_in_sec=TRIES_TTL_S)
	return n


def _newest_manual_row(post: str, since: datetime) -> dict | None:
	rows = frappe.get_all(
		"Post Results",
		filters={"social_post": post, "age_bucket": "manual", "pulled_at": [">=", since]},
		fields=["name", *RESULT_COPY],
		order_by="pulled_at desc",
		limit_page_length=1,
	)
	return dict(rows[0]) if rows else None


def _file_one(ctx: base.Ctx, post: Mapping[str, Any], offset: int) -> str:
	"""Fetch (or reuse a pull from the last day) and file one 72h read. Returns ``filed``; raises to count a try."""
	from jarz_social.services import insights

	name = post["name"]
	row = _newest_manual_row(name, ctx.now - timedelta(days=1))
	if row is None:
		if not insights.pull_post(name, "manual"):
			raise RuntimeError("nothing to pull for this post")
		row = _newest_manual_row(name, ctx.now - timedelta(days=1))
		if row is None:
			raise RuntimeError("the pull wrote no row")
	if hold3_from_row(row) is None:
		raise HoldNotAvailable(f"The 3-second hold is {NOT_AVAILABLE}")
	values, errors = plan_row(post, row, ctx.now, offset)
	if errors:
		raise RuntimeError("; ".join(errors))
	doc = frappe.get_doc(
		{
			"doctype": "Post Results",
			"social_post": name,
			"age_bucket": "72h",
			"pulled_at": ctx.now,
			"source": "api",
			"entered_by": "claude",
			**values,
		}
	)
	doc.insert(ignore_permissions=True)
	frappe.cache().delete_value(_tries_key(name))
	return "filed"


def _try_file(ctx: base.Ctx, post: Mapping[str, Any], offset: int) -> str:
	"""``filed`` or ``failed``. A failed fetch is expected now and then (Meta limits, a post with no skip rate yet):
	it is logged and retried on the next run, and does not make the job itself fail."""
	try:
		return _file_one(ctx, post, offset)
	except HoldNotAvailable:
		return "by_hand"
	except Exception as exc:
		base.rollback()
		try:
			frappe.log_error(title=f"Studio 72h read failed: {post['name']}", message=f"{exc} {frappe.get_traceback()}")
		except Exception:
			pass
		return "failed"


def _run(ctx: base.Ctx) -> None:
	from jarz_social.services import meta_client

	offset = int(base.rule("read_72h_offset"))
	max_tries = int(base.rule("read_fetch_max_tries"))
	cutoff = (ctx.today - timedelta(days=LOOKBACK_DAYS)).isoformat()
	posts = [
		dict(p)
		for p in frappe.get_all(
			"Social Post",
			filters={"status": "Published", "studio_channel": ["in", list(READ_CHANNELS)], "studio_piece": ["is", "set"], "slot_time": [">=", cutoff]},
			fields=["name", "status", "studio_channel", "slot_time", "ig_media_id", "studio_piece", "title"],
			limit_page_length=0,
		)
	]
	done = frappe.get_all(
		"Post Results", filters={"social_post": ["in", [p["name"] for p in posts] or ["-"]], "age_bucket": "72h"}, pluck="social_post", limit_page_length=0
	)
	actions = decide(posts, done, _get_tries([p["name"] for p in posts]), ctx.today, offset, max_tries)
	by_name = {p["name"]: p for p in posts}
	hand = []
	deferred = False
	fetched = 0
	for a in actions:
		post = by_name[a["post"]]
		if a["action"] == "give_up":
			hand.append(a)
			continue
		if deferred or fetched >= MAX_PER_RUN:
			ctx.count("later")
			continue
		if meta_client.should_defer("insights"):
			deferred = True
			ctx.count("later")
			continue
		fetched += 1
		outcome = ctx.item(f"read {post['name']}", _try_file, ctx, post, offset)
		if outcome == "filed":
			ctx.count("filed")
		elif outcome == "by_hand":
			hand.append({**a, "action": "give_up", "tries": 0, "not_available": True})
		else:
			n = _bump_tries(post["name"])
			ctx.count("retry")
			if n >= max_tries:
				hand.append({**a, "action": "give_up", "tries": n})
	rows = [
		{
			"key": f"read72:{h['post']}",
			"level": "warn",
			"text": _hand_line(h, by_name[h["post"]].get("title") or h["post"]),
			"owner": "Abdelrahman",
			"ids": {"post": h["post"]},
		}
		for h in hand
	]
	base.write_signals(SRC, rows, ctx.today, ctx)
	ctx.count("by_hand", len(hand))
	founders = lifecycle_facts.users_with_role(actors.FOUNDER)
	for h in hand:
		title = by_name[h["post"]].get("title") or h["post"]
		ctx.item(
			f"tell {h['post']}",
			notify.notify,
			"read_due",
			founders,
			words.line("note.read_due", title=title),
			(words.line("note.read_due_na", na=words.line("sig.not_available")) if h.get("not_available") else words.line("note.read_due_fetch")),
			("Social Post", h["post"]),
			f"/calendar/post/{h['post']}",
		)


SPEC = base.JobSpec("reads72", "72-hour reads", 60, False, _run, "20 * * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
