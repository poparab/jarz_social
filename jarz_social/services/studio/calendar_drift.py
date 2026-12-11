"""Plan against what really went out: ``drift``, ``actual_match``, ``actual_ignore``, and the hand-poster's list
``ready_to_post`` (API_CONTRACT 3.7; DATA_MODEL 5.7, 10, 12.3; old ``studio.py`` ``drift`` and ``link_actual``).

``drift`` is read-only. The thresholds are Studio rules read with a default of the old value: ``drift_missing_min``
(180: a planned post is missing when its slot is 3 hours gone), ``drift_late_min`` (120: posted more than 2 hours
off its slot) and ``ready_post_lead_min`` (60: a by-hand post is listed one hour before its slot).
"""

from __future__ import annotations

from datetime import datetime, timedelta

import frappe

from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import actual_rules, lifecycle, paging, post_rules
from jarz_social.services.studio import calendar_facts as facts_loader
from jarz_social.services.studio import calendar_posting as posting
from jarz_social.services.studio import load as load_mod
from jarz_social.services.studio.calendar_api import files_and_frames
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioValidationError,
)
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.rules import get_rule
from jarz_social.services.studio.lookups import bulk
from jarz_social.services.studio.timefmt import parse_dt
from jarz_social.services.studio.wire import post as post_wire

ACTUAL = "Studio Actual"
POST = "Social Post"
MAX_DAYS = 90
HAND_CHANNELS = post_rules.HAND_CHANNELS


def _rule(key) -> float:
	return float(get_rule(key))


def _days(days) -> int:
	if days in (None, ""):
		return int(get_rule("drift_days"))
	try:
		n = int(days)
	except (TypeError, ValueError):
		raise StudioValidationError("days must be a number from 1 to 90.", field="days") from None
	if not 1 <= n <= MAX_DAYS:
		raise StudioValidationError("days must be a number from 1 to 90.", field="days")
	return n


def _actor_filter(roles, me):
	"""``(post_ok, actual_ok)``: Creators see only their team's posts, the Story Lead only stories."""
	if actors.can_review(roles) or actors.is_service(roles):  # the script user reads everything (contract v1.1)
		return (lambda p: True), (lambda a: True)
	if actors.STORY_LEAD in roles:
		return (lambda p: p.get("studio_channel") == "Story"), (lambda a: a.get("kind") == "story")
	return (lambda p: p.get("assignee_team") == "creators" or (bool(me) and p.get("assignee") == me)), (lambda a: True)


# ------------------------------------------------------------------ drift


def classify(rows, actuals, matched_posts, moments, now, days, missing_min, late_min, post_ok=None, actual_ok=None) -> dict:
	"""THE drift rule (old ``studio.py`` behaviour, verified by the calendar parity script); the endpoint and the
	``reconcile`` job both call it. Pure: plain rows in, plain rows out.

	``rows``: planned posts (``studio_channel`` set, an open status); ``actuals``: ``Studio Actual`` rows;
	``matched_posts``: ``{name: post row}`` of the posts the actuals are linked to; ``moments``: ``{name: moment row}``
	for pinned posts (the planned day follows the moment). A post is missing when its planned moment plus
	``missing_min`` has passed and its day is inside the window; an actual with no post is unplanned (unless ignored);
	a matched actual further than ``late_min`` minutes from its plan is late; an automatic match synced inside the
	window is closed. Returns ``{"missing": [(day, slot, row)], "unplanned": [a], "late": [(a, p, off)], "closed": [(a, p, off)]}``."""
	post_ok = post_ok or (lambda _p: True)
	actual_ok = actual_ok or (lambda _a: True)
	d0 = now.date() - timedelta(days=days)
	since = now - timedelta(days=days)
	missing = []
	for r in rows:
		if not post_ok(r):
			continue
		day = facts_loader.post_day(r, moments)
		if not day or day < d0.isoformat():
			continue
		slot = _plan_dt(day, r.get("slot_time"))
		if slot + timedelta(minutes=missing_min) < now:
			missing.append((day, slot, r))
	missing.sort(key=lambda t: (t[1], t[2]["name"]))
	unplanned, matched = [], []
	for a in actuals:
		if not actual_ok(a):
			continue
		posted = parse_dt(a.get("posted_at"))
		if a.get("post"):
			matched.append((a, posted))
		elif actual_rules.is_unplanned(a) and posted and posted.date() >= d0:
			unplanned.append(a)
	late, closed = [], []
	for a, posted in matched:
		p = matched_posts.get(a["post"])
		if not p or not post_ok(p) or not posted:
			continue
		slot_day = facts_loader.post_day(p, moments)
		off = None
		if slot_day and p.get("slot_time"):
			off = int(round(abs((posted - _plan_dt(slot_day, p["slot_time"])).total_seconds()) / 60))
		if off is not None and off > late_min and posted.date() >= d0:
			late.append((a, p, off))
		if a.get("match") == "auto" and (parse_dt(a.get("synced_at")) or datetime.min) >= since:
			closed.append((a, p, off))
	return {"missing": missing, "unplanned": unplanned, "late": late, "closed": closed}


def drift(days=None) -> dict:
	n = _days(days)
	roles = actors.user_roles()
	post_ok, actual_ok = _actor_filter(roles, actors.person_for_user())
	now = load_mod.cairo_now()
	d0 = now.date() - timedelta(days=n)
	missing_min, late_min = _rule("drift_missing_min"), _rule("drift_late_min")
	rows = get_all(
		POST,
		filters=[
			["studio_channel", "is", "set"],
			["status", "in", list(post_rules.PLANNED_STATES)],
			["slot_time", ">=", (d0 - timedelta(days=60)).isoformat()],
		],
		fields=post_wire.POST_FIELDS,
	)
	moments = bulk("Studio Moment", [r.get("moment") for r in rows], ["name", "effective_date", "date"])
	actuals = get_all(ACTUAL, fields=post_wire.ACTUAL_FIELDS, order_by="posted_at desc")
	post_names = {a["post"] for a in actuals if a.get("post")}
	matched_posts = {r["name"]: r for r in get_all(POST, filters={"name": ["in", sorted(post_names)]}, fields=post_wire.POST_FIELDS)} if post_names else {}
	moments.update(bulk("Studio Moment", [r.get("moment") for r in matched_posts.values()], ["name", "effective_date", "date"]))
	found = classify(rows, actuals, matched_posts, moments, now, n, missing_min, late_min, post_ok, actual_ok)
	missing_rows, unplanned, late, closed = found["missing"], found["unplanned"], found["late"], found["closed"]

	loader = Loader()
	summaries = {r["name"]: s for r, s in zip(*_summaries(loader, [t[2] for t in missing_rows] + [t[1] for t in late] + [t[1] for t in closed]), strict=True)}
	out_missing = [post_wire.drift_item(summaries[r["name"]]) for _d, _s, r in missing_rows]
	out_late = [post_wire.drift_item(summaries[p["name"]], post_wire.actual(a), off) for a, p, off in late]
	out_closed = [post_wire.drift_item(summaries[p["name"]], post_wire.actual(a), off) for a, p, off in closed]
	out_unplanned = [post_wire.actual(a) for a in unplanned]
	return {
		"days": n,
		"missing": out_missing,
		"unplanned": out_unplanned,
		"late": out_late,
		"closed": out_closed,
		"counts": {"missing": len(out_missing), "unplanned": len(out_unplanned), "late": len(out_late), "closed": len(out_closed)},
	}


def _plan_dt(day, slot_time) -> datetime:
	"""The planned moment of a post: its day with the clock time of the slot."""
	slot = parse_dt(slot_time)
	clock = slot.time() if slot else datetime(2000, 1, 1, 12, 0).time()
	return datetime.combine(datetime.strptime(str(day), "%Y-%m-%d").date(), clock)


def _summaries(loader, rows):
	uniq = list({r["name"]: r for r in rows}.values())
	return uniq, loader.post_summaries(uniq)


# ------------------------------------------------------------------ the hand-poster's list


def ready_to_post(assignee=None, limit=None, after=None) -> dict:
	roles = actors.user_roles()
	loader = Loader()
	lead = actors.can_review(roles)
	me = loader.me
	if assignee and not lead and assignee != me:
		raise StudioNotPermittedError("You can only see your own list.")
	now = loader.now
	horizon = now + timedelta(minutes=_rule("ready_post_lead_min"))
	filters = [
		["posting_mode", "=", "By hand"],
		["studio_channel", "in", [*HAND_CHANNELS, "Feed reel"]],  # a Feed reel shares a trial reel by hand; _ready keeps only those
		["status", "in", ["Scheduled", "Checked"]],
		["slot_time", "<=", horizon.isoformat(sep=" ")],
	]
	story_lead = actors.STORY_LEAD in roles and not lead
	if story_lead:
		filters.append(["studio_channel", "=", "Story"])
	if assignee:
		filters.append(["assignee", "=", assignee])
	page = paging.page(POST, filters=filters, fields=post_wire.POST_FIELDS, limit=limit, after=after, order=("slot_time", "asc"))
	rows = page["items"]
	if not assignee:  # default: mine; the poster of an unassigned post is the Founder (statics, carousels) or the Story Lead (stories)
		rows = [r for r in rows if _is_mine(r, me, roles)]
	versions = bulk("Studio Version", [r.get("studio_version") for r in rows], ["name", "review_outcome", "kind", "piece"])
	rows = [r for r in rows if _ready(r, versions) and _due(r, now)]
	summaries = loader.post_summaries(rows)
	items = []
	for r, s in zip(rows, summaries, strict=True):
		version = versions.get(r.get("studio_version"))
		files, frames = files_and_frames(r, version, loader)
		slot = parse_dt(r.get("slot_time"))
		due = int((slot - now).total_seconds() // 60) if slot else 0
		items.append(post_wire.ready_post(s, files, frames, r, due, roles=loader.roles))
	return {"items": items, "next": page["next"]}


def _is_mine(row, me, roles) -> bool:
	if row.get("assignee"):
		return bool(me) and row["assignee"] == me
	story = row.get("studio_channel") == "Story"
	if actors.STORY_LEAD in roles and not actors.can_review(roles):
		return story
	return actors.is_founder(roles) and not story


def _due(row, now) -> bool:
	"""``post_rules.hand_post_due``: the one time rule (the list adds the lead time before the slot)."""
	return post_rules.hand_post_due(
		studio_channel=row.get("studio_channel"), slot_time=parse_dt(row.get("slot_time")), now=now, lead_min=_rule("ready_post_lead_min")
	)


def _ready(row, versions) -> bool:
	"""``post_rules.hand_post_ready``: the one definition the Today line and the reminders ask too."""
	return post_rules.hand_post_ready(
		status=row.get("status"), posting_mode=row.get("posting_mode"), studio_channel=row.get("studio_channel"),
		review_outcome=(versions.get(row.get("studio_version")) or {}).get("review_outcome"),
		post_how=row.get("post_how"), note=row.get("studio_note"),
	)  # fmt: skip


# ------------------------------------------------------------------ match and ignore


def _actual(actual_id) -> dict:
	rows = frappe.get_all(ACTUAL, filters={"name": actual_id}, fields=post_wire.ACTUAL_FIELDS, limit_page_length=1) if actual_id else []
	if not rows:
		raise StudioNotFoundError()
	return dict(rows[0])


def actual_match(actual_id, post_id) -> dict:
	a = _actual(actual_id)
	post = posting._row(post_id)
	if a.get("post") == post_id and a.get("match") in ("auto", "hand"):
		raise StudioAlreadyDoneError(current=post_wire.actual(a))
	if a.get("post") and a["post"] != post_id:
		raise StudioValidationError(f"This post is already matched to {a['post']}.", field="actual_id")
	channel, state = post.get("studio_channel"), posting._state(post)
	if not actual_rules.platform_fits_channel(a.get("platform"), channel):
		raise StudioValidationError(f"A {a.get('platform')} post cannot be matched to a {channel} slot.", field="post_id")
	effect = actual_rules.link_effect(state, channel, a.get("platform"))
	doc = frappe.get_doc(ACTUAL, actual_id)
	doc.set("post", post_id)
	doc.set("match", "hand")
	doc.set("score", None)
	doc.save(ignore_permissions=True)
	if effect == "publish":
		values = {
			"published_at": parse_dt(a.get("posted_at")) or load_mod.cairo_now(),
			"posted_by": a.get("platform"),
			"posted_how": "matched",
			"skip_reason": None,
		}
		if a.get("permalink") and not (post.get("ig_permalink") or post.get("fb_permalink")):
			values["fb_permalink" if a.get("platform") == "facebook" else "ig_permalink"] = a["permalink"]
		posting._save(post_id, values, state="Published")
		lifecycle.on_post_published(post_id)
	return post_wire.actual(_actual(actual_id))


def actual_ignore(actual_id) -> dict:
	a = _actual(actual_id)
	if a.get("match") == "ignored":
		raise StudioAlreadyDoneError(current=post_wire.actual(a))
	if a.get("post"):
		raise StudioValidationError("This post is matched to a planned post. It is not unplanned, so it cannot be ignored.", field="actual_id")
	doc = frappe.get_doc(ACTUAL, actual_id)
	doc.set("match", "ignored")
	doc.set("post", None)
	doc.save(ignore_permissions=True)
	return post_wire.actual(_actual(actual_id))
