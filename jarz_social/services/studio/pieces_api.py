"""Logic behind the ``pieces`` endpoint group (API_CONTRACT 3.5): the board, lists, the piece page and the plain
writes (create, update, assign, park, unpark). The piece page asks the lifecycle for ``next_moves`` and the
machine gate for ``gate``; the stage rules themselves live in ``lifecycle.py`` and ``gate.py``.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import frappe

from jarz_social.services.studio import (
	actor,
	blocked_terms,
	campaigns,
	content,
	derived,
	lifecycle,
	lifecycle_facts,
	notify,
	paging,
	paid_cycle,
	requirements,
	tasks_api,
	words,
)
from jarz_social.services.studio import gate as gate_rules
from jarz_social.services.studio import hide, rejected
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioGateError,
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioStaleError,
	StudioValidationError,
)
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.lookups import bulk, child_rows
from jarz_social.services.studio.results_rules import read_opens_on
from jarz_social.services.studio.rules import get_rule, today_cairo
from jarz_social.services.studio import verdicts as verdict_rules
from jarz_social.services.studio.timefmt import parse_dt
from jarz_social.services.studio.wire import moments as moment_wire
from jarz_social.services.studio.wire import moves as moves_wire
from jarz_social.services.studio.wire.actions import MOVE_CALLERS
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.services.studio.wire import verdict as verdict_wire
from jarz_social.services.studio.wire import version as version_wire

PIECE = "Studio Piece"
PERSONAS = ("Household", "Self-treater")
SITUATIONS = (
	"Jars for the house",
	"One jar for me",
	"Guests are coming",
	"A gift to send",
	"Office lunch",
	"Other",
)
LAYERS = ("Hero", "Hub", "Hygiene")
ROUTES = ("Real shoot", "Flow 3D static", "AI video")
TEAMS = ("creators", "claude")
TEAM_KEYS = ("claude", "creators")
READ_CHANNELS = ("Feed reel", "Trial reel", "Trial reel → feed")
HISTORY_SHOWN = 20
VERDICT_FILTERS = ("RUN", "FIX", "DROP", "none")
MODES = ("organic", "paid")  # API_CONTRACT 1.13: the organic / paid switch; paid = reels, trial reels, statics, carousels
PAID_FORMATS = ("reel", "trial", "static", "carousel")
# The ``use`` filter of board and list (additive 1.14): ``paid`` = the use includes paid, ``feed`` = the use includes feed or
# trial, or one exact use. Narrows the whole list, not only the cards the app has loaded.
USE_GROUPS = {
	"paid": tuple(u for u in content.USES if "paid" in u.lower()),
	"feed": tuple(u for u in content.USES if "feed" in u.lower() or "trial" in u.lower()),
}


def _use_filter(use, mode=None):
	"""The ``use`` values a ``use`` filter allows (None when no filter asked), within ``mode`` paid when that is on too."""
	if use in (None, ""):
		return None
	key = str(use).strip()
	allowed = USE_GROUPS.get(key.lower())
	if allowed is None:
		exact = [u for u in content.USES if u.lower() == key.lower()]
		if not exact:
			raise StudioValidationError("use must be paid, feed or one of: " + ", ".join(content.USES) + ".", field="use")
		allowed = tuple(exact)
	if mode == "paid":
		allowed = tuple(u for u in allowed if u in USE_GROUPS["paid"])
	return list(allowed)
SORTS = ("recent", "rating")
DEFAULT_PER_STAGE, MAX_PER_STAGE = 20, 50

# What ``pieces.update`` may write, and the columns a script or copy change makes the script verdict stale for.
UPDATABLE = (
	"title", "title_ar", "use", "series", "persona", "situation", "layer", "level", "flavour_ids", "no_flavour",
	"launch_id", "route", "lane", "batch", "due_date", "own_text", "ad_copy", "note", "why", "script", "angle", "hook",
	"campaign", "idea_group", "hook_no",
)  # fmt: skip
SCRIPT_KEYS = {
	"length": "script_len", "opening": "script_opening", "screen_ar": "script_screen_ar",
	"screen_en": "script_screen_en", "block": "script_block", "holds": "script_holds", "notes": "script_notes",
}  # fmt: skip
STALE_FIELDS = ("own_text", "ad_copy", "script_len", "script_opening", "script_screen_ar", "script_screen_en",
	"script_block", "script_holds", "script_notes", "script_lines")  # fmt: skip


# ---- helpers ---------------------------------------------------------------------------------


def _one(name) -> dict:
	rows = frappe.get_all(PIECE, filters={"name": name}, fields=piece_wire.PIECE_FIELDS, limit_page_length=1)
	if not rows or rows[0].get("archived"):
		raise StudioNotFoundError()
	return rows[0]


def _open(row) -> dict:
	"""The piece row, refused when it is rejected (API_CONTRACT 1.13): a rejected piece takes no change."""
	if row.get("stage") == rejected.REJECTED:
		raise StudioGateError([rejected.problem()], message=words.plain(words.line("gate.rejected")))
	return row


def _need(value, field):
	if value is None or (isinstance(value, str) and not value.strip()):
		raise StudioValidationError(f"{field} is needed.", field=field)
	return value


def _choice(value, allowed, field):
	if value in (None, ""):
		return None
	if value not in allowed:
		raise StudioValidationError(f"{field} must be one of: " + ", ".join(allowed) + ".", field=field)
	return value


def _check_stale(row, base_modified, loader):
	if base_modified is None or row.get("modified") is None:
		return
	if parse_dt(row["modified"]).replace(microsecond=0) > parse_dt(base_modified).replace(microsecond=0):
		raise StudioStaleError(piece_full(row["name"], loader))


def next_moves(piece, who, facts) -> list[dict]:
	"""``[Move]``: each manual stage move ``who`` may make, with what stops it now (``lifecycle.allowed_moves`` and
	``lifecycle.move_problems``). Empty for a caller who cannot call ``pieces.move`` (F, L and C only)."""
	if not lifecycle._roles(who) & set(MOVE_CALLERS):
		return []
	return [
		moves_wire.move(piece["stage"], m, lifecycle.move_problems(piece, m["to"], who, facts))
		for m in lifecycle.allowed_moves(piece, who, facts)
		if m["action"] == "move"
	]


def move(piece_id, to, reason=None, skip_shoot_reason=None, base_modified=None) -> dict:
	"""A manual stage move (``lifecycle.move`` enforces the role, the gate and the reason a move back needs)."""
	loader = Loader()
	row = _one(piece_id)
	_check_stale(row, base_modified, loader)
	target = _need(to, "to")
	if target not in content.STAGES:
		raise StudioValidationError("to must be one of: " + ", ".join(content.STAGES) + ".", field="to")
	if row.get("stage") == target:
		raise StudioAlreadyDoneError(current=piece_full(piece_id, loader))
	needs = lifecycle.move_needs(row.get("stage"), target) if row.get("stage") in content.STAGES else ""
	lifecycle.move(
		piece_id, target, loader.actor, (skip_shoot_reason or reason) if needs == "skip_shoot_reason" else reason
	)
	return piece_full(piece_id, loader)


def gate_wire(result) -> dict | None:
	"""``GateResult`` from what ``gate.check`` answers (``version`` or ``version_id``; ``fails`` as texts or dicts)."""
	if not result:
		return None
	fails = []
	for f in result.get("fails") or []:
		fails.append(
			f
			if isinstance(f, str)
			else (f.get("label") or "") + (f": {f['detail']}" if f.get("detail") else "")
		)
	return {
		"ok": bool(result.get("ok")),
		"version_id": result.get("version_id") or result.get("version") or None,
		"caption_hash": result.get("caption_hash") or None,
		"checks": [
			{
				"key": c.get("key"),
				"label": c.get("label") or "",
				"ok": bool(c.get("ok")),
				"detail": c.get("detail") or None,
			}
			for c in result.get("checks") or []
		],
		"fails": fails,
	}


def _person_key(value, field):
	"""A person key that must exist (or ``claude`` for the owner team's sake is not a person: refuse)."""
	if not frappe.db.exists("Studio Person", value):
		raise StudioValidationError(f"{value} is not a person in the Studio.", field=field)
	return value


def _flavour_names(ids, field="flavour_ids") -> list[str]:
	if not isinstance(ids, list) or any(not isinstance(i, str) for i in ids):
		raise StudioValidationError("flavour_ids must be a list of flavour ids.", field=field)
	found = (
		{
			r["flavour_id"]: r["name"]
			for r in get_all(
				"Studio Flavour", filters={"flavour_id": ["in", ids]}, fields=["name", "flavour_id"]
			)
		}
		if ids
		else {}
	)
	missing = [i for i in ids if i not in found]
	if missing:
		raise StudioValidationError("Unknown flavour: " + ", ".join(missing) + ".", field=field)
	return list(dict.fromkeys(found[i] for i in ids))


def _date_or_none(value, field):
	if value in (None, ""):
		return None
	if isinstance(value, date):
		return value
	try:
		return date.fromisoformat(str(value)[:10])
	except ValueError:
		raise StudioValidationError(f"{field} must be a date like 2026-11-25.", field=field) from None


# ---- reads -----------------------------------------------------------------------------------


def history_of(name, loader: Loader, version_rows=None) -> list[dict]:
	"""``[HistoryItem]`` newest first: the tracked changes of the piece (stage, owner, due date, parking ...) and the
	founder's review of each of its versions (approved, sent back with the reason)."""
	items = piece_wire.history_items(
		get_all(
			"Version",
			filters={"ref_doctype": PIECE, "docname": name},
			fields=["name", "owner", "creation", "data"],
		),
		loader.people,
	)
	if version_rows is not None:  # the caller has this piece's versions already (VERSION_FIELDS)
		reviewed = [v for v in version_rows if v.get("review_outcome") in ("Approved", "Fix")]
	else:
		reviewed = get_all(
			"Studio Version",
			filters={"piece": name, "review_outcome": ["in", ["Approved", "Fix"]]},
			fields=["name", "version_no", "review_outcome", "review_reason", "reviewed_by", "reviewed_at", "modified"],
		)
	for v in reviewed:
		by = loader.people.user(v.get("reviewed_by")) if v.get("reviewed_by") else None
		if by is None:
			continue
		label = f"v{int(v.get('version_no') or 0)}"
		reason = (v.get("review_reason") or "").strip()
		if v["review_outcome"] == "Approved":
			text = words.line("hist.approved", name=by["full_name"], v=label)
		elif reason:
			text = words.line("hist.sent_back", name=by["full_name"], v=label, reason=reason)
		else:
			text = words.line("hist.sent_back_plain", name=by["full_name"], v=label)
		items.append(piece_wire.history_item(v.get("reviewed_at") or v.get("modified"), by, "version", None, v["name"], text))
	return sorted(items, key=_history_key, reverse=True)


def _history_key(item) -> tuple:
	return (item["at"] or "", item["field"] or "", item["new"] or "")


def history(piece_id, limit=None, after=None) -> dict:
	"""``Page<HistoryItem>``, newest first. The cursor is the last item's time plus its field and new value, so a
	change recorded between two pages cannot repeat or skip an item behind the cursor."""
	n = paging.clamp_limit(limit)
	loader = Loader()
	_one(piece_id)
	items = history_of(piece_id, loader)
	if after:
		at, tail = paging.decode_cursor(after)
		field, _, new = tail.partition("|")
		items = [i for i in items if _history_key(i) < (at, field, new)]
	page = items[:n]
	nxt = (
		paging.encode_cursor(page[-1]["at"], f"{page[-1]['field']}|{page[-1]['new'] or ''}")
		if len(items) > n and page
		else None
	)
	return {"items": page, "next": nxt}


def _variations(name) -> list[dict]:
	"""The pieces made as variations of this one (contract 1.15), newest first."""
	rows = get_all(PIECE, filters={"parent_piece": name}, fields=["name", "title", "stage", "format", "creation"], order_by="creation desc")
	return [{"id": r["name"], "title": r.get("title") or r["name"], "stage": r.get("stage"), "format": r.get("format")} for r in rows]


def piece_full(name, loader: Loader | None = None) -> dict:
	"""The full ``Piece`` for one piece id."""
	if loader is None:
		rule_service.preload()
		loader = Loader(memo=True)
	row = _one(name)
	# the piece's versions, posts and verdicts are read first, once, and every serializer below answers from them
	version_rows = get_all(
		"Studio Version",
		filters={"piece": name},
		fields=version_wire.VERSION_FIELDS,
		order_by="version_no desc",
	)
	# a version the retire_versions job hid and tagged Retired leaves the version pager (it is never deleted)
	version_rows = [
		v for v in version_rows
		if not (v.get("hidden") and derived.is_retired_by_tag(v.get("tags")) and v["name"] != row.get("current_version"))
	]  # fmt: skip
	version_names = [v["name"] for v in version_rows]
	loader.seed_bulk(PIECE, piece_wire.PIECE_FIELDS, [row])
	loader.seed_bulk("Studio Version", version_wire.VERSION_FIELDS, version_rows)
	loader.load_verdicts([name], version_names)
	loader.load_posts([name], version_names, [row.get("next_post")])
	versions = loader.versions(version_rows, piece_rows={name: row})
	base = loader.piece_summaries([row], with_paid=True)[0]
	facts = lifecycle_facts.load_facts_many([name], reader=loader)[name]
	lines = loader.child("Studio Script Line", PIECE, [name], piece_wire.SCRIPT_LINE_FIELDS).get(name, [])
	launch = None
	if row.get("launch"):
		m = bulk("Studio Moment", [row["launch"]], ["title", "kind", "effective_date"]).get(row["launch"])
		launch = moment_wire.moment_ref(m) if m else None
	post_rows = loader.posts_of(name)
	posts = loader.post_summaries(post_rows)
	verdict_rows = sorted(
		loader.verdict_rows(piece_names=[name]),
		key=lambda v: (str(v.get("judged_on") or ""), str(v.get("creation") or "")),
		reverse=True,
	)
	history = history_of(name, loader, version_rows)
	return piece_wire.piece(
		row,
		base=base,
		script_wire=piece_wire.script(row, lines),
		launch=launch,
		parked_by=loader.people.key(row.get("parked_by")),
		versions=versions,
		posts=posts,
		reads=_reads(post_rows, loader),
		ads=_ads(name, loader),
		shots=_shots(name),
		verdicts=loader.verdict_with_fixes(verdict_rows),
		gate=gate_wire(gate_rules.gate_report(facts.get("version"), facts)) if facts.get("version") else None,
		next_moves=next_moves(facts["piece"], loader.actor, facts),
		history=history[:HISTORY_SHOWN],
		history_total=len(history),
		variations=_variations(name),
	)


def _reads(post_rows, loader) -> list[dict]:
	"""The 72h read of each published reel post: filed, or due once its window opened."""
	posts = [
		p for p in post_rows if p.get("status") == "Published" and p.get("studio_channel") in READ_CHANNELS
	]
	if not posts:
		return []
	offset = int(get_rule("read_72h_offset"))
	filed = {
		r["social_post"]: r
		for r in get_all(
			"Post Results",
			filters={"social_post": ["in", [p["name"] for p in posts]], "age_bucket": "72h"},
			fields=post_wire.READ_FIELDS,
		)
	}
	today = today_cairo()
	out = []
	for p in posts:
		slot = p.get("published_at") or p.get("slot_time")
		opens = read_opens_on(parse_dt(slot).date(), offset)
		out.append(post_wire.read(p, filed.get(p["name"]), opens.isoformat(), opens <= today))
	return out


def _ads(piece, loader) -> list[dict]:
	rows = get_all(
		"Studio Ad",
		filters={"piece": piece, "archived": ["!=", 1]},
		fields=["name", "ad_name", "round", "state", "version"],
		order_by="creation desc",
	)
	if not rows:
		return []
	versions = bulk("Studio Version", [r.get("version") for r in rows], ["piece", "kind"])
	thumbs = loader.thumbs(list(versions.values()))
	return [piece_wire.ad_brief(r, thumbs.get(r.get("version"))) for r in rows]


def _shots(piece) -> list[dict]:
	links = get_all(
		"Studio Shot Piece", filters={"piece": piece}, fields=["parent"], parent_doctype="Studio Shot"
	)
	shots = bulk("Studio Shot", [lk["parent"] for lk in links], ["shoot", "what", "done", "archived"])
	live = [s for s in shots.values() if not s.get("archived")]
	shoots = bulk("Studio Shoot", [s.get("shoot") for s in live], ["title", "shoot_date"])
	live.sort(key=lambda s: (str(shoots.get(s.get("shoot"), {}).get("shoot_date") or "9999"), s["name"]))
	return [piece_wire.shot_brief(s, shoots.get(s.get("shoot"))) for s in live]


def get(piece_id) -> dict:
	return piece_full(piece_id)


# ---- lists -----------------------------------------------------------------------------------


def _people_filter(assignee) -> dict:
	if not assignee:
		return {}
	if assignee in TEAM_KEYS:
		return {"assignee_team": assignee}
	return {"assignee": assignee}


# Organic mode leaves Paid only pieces out of every stage but these two: they have no organic post, so the stage rule and the
# founder's Approve are the only things that move them, and a piece hidden there is stuck unseen.
ORGANIC_PAID_ONLY_STAGES = ("To edit", "In review")


def _mode(mode):
	if mode in (None, ""):
		return None
	if mode not in MODES:
		raise StudioValidationError("mode must be organic or paid.", field="mode")
	return mode


def _filters(assignee=None, format=None, persona=None, situation=None, layer=None, flavour_id=None,
             include_parked=True, parked_only=False, due_before=None, stage=None, batch=None, route=None,
             exclude_format=None, include_rejected=False, mode=None, use=None, campaign=None):  # fmt: skip
	"""Plain ``Studio Piece`` filters as a dict (used for lists, counts and the board). A rejected piece is left out
	unless ``stage`` asks for Rejected or ``include_rejected`` is set (API_CONTRACT 1.13); ``mode`` is the organic /
	paid switch (organic leaves out Paid only; paid keeps the pieces whose use includes paid, creatives only)."""
	f: dict = {"archived": ["!=", 1]}
	if _mode(mode) == "organic":
		# a Paid only piece (no organic post) stays visible at the stages where it waits for a person (ORGANIC_PAID_ONLY_STAGES)
		out = get_all(PIECE, filters={"use": "Paid only", "stage": ["not in", list(ORGANIC_PAID_ONLY_STAGES)]}, fields=["name"])
		if out:
			f["name"] = ["not in", sorted(r["name"] for r in out)]
	elif mode == "paid":
		f["use"] = ["like", "%paid%"]
		f["format"] = ["in", list(PAID_FORMATS)]
	wanted = _use_filter(use, mode)
	if wanted is not None:
		f["use"] = ["in", wanted or ["-"]]  # nothing allowed: matches no piece
	f.update(_people_filter(assignee))
	for key, value, allowed in (
		("format", format, content.FORMATS), ("persona", persona, PERSONAS),
		("situation", situation, SITUATIONS), ("layer", layer, LAYERS), ("route", route, ROUTES),
	):  # fmt: skip
		if value:
			f[key] = _choice(value, allowed, key)
	if exclude_format and not isinstance(f.get("format"), list) and "format" not in f:  # an explicit format wins over the hide switch
		f["format"] = ["not in", list(exclude_format)]
	if not blank(batch):
		f["batch"] = str(batch).strip()
	if not blank(campaign):
		f["campaign"] = str(campaign).strip()
	if stage:
		f["stage"] = _choice(stage, content.ALL_STAGES, "stage")
	elif not include_rejected:
		f["stage"] = ["!=", rejected.REJECTED]
	if parked_only:
		f["parked"] = ["is", "set"]
	elif not include_parked:
		f["parked"] = ["is", "not set"]
	if due_before:
		f["due_date"] = ["<", due_before]
	if flavour_id:
		linked = get_all(
			"Studio Piece Flavour", filters={"flavour": flavour_id}, fields=["parent"], parent_doctype=PIECE
		)
		ids = sorted({r["parent"] for r in linked}) or ["-"]
		if isinstance(f.get("name"), list):  # the organic switch already excludes some names
			dropped = set(f["name"][1])
			ids = [i for i in ids if i not in dropped] or ["-"]
		f["name"] = ["in", ids]
	return f


def _or_filters(q):
	text = str(q or "").strip()
	if not text:
		return None
	like = f"%{text}%"
	return [["title", "like", like], ["title_ar", "like", like], ["legacy_id", "like", like], ["name", "like", like]]


def _count(filters, or_filters) -> int:
	if not or_filters:
		return frappe.db.count(PIECE, filters)
	return len(
		frappe.get_all(PIECE, filters=filters, or_filters=or_filters, fields=["name"], limit_page_length=0)
	)


# ---- the filters that need what a piece's current version says (verdict, ready for ads, rating, week) -----------------


def _piece_week(day) -> date:
	"""The first day of the week ``day`` is in: the same week as "This week" (``derived.week_start``, Saturday), so a
	week filter and the This week screen on the same Pieces tab never disagree. The scorecard keeps its own Sunday
	week (a reporting week set in the paid rules)."""
	return derived.week_start(to_date(day))


class Derived:
	"""The asks a list may make beyond the stored piece columns: ``verdict`` / ``needs_verdict`` (the newest FINAL
	verdict of the current version), ``ready_for_ads`` and ``sort=rating`` (the current version's fields) and ``week``
	(the week of the piece's next post). ``active`` is False when none was asked: the list then pages in the database."""

	def __init__(self, verdict=None, needs_verdict=None, ready_for_ads=None, week=None, sort=None):
		self.verdict = None if blank(verdict) else str(verdict).strip()
		if self.verdict is not None and self.verdict not in VERDICT_FILTERS:
			raise StudioValidationError("verdict must be one of: " + ", ".join(VERDICT_FILTERS) + ".", field="verdict")
		self.needs_verdict = None if needs_verdict in (None, "") else bool(needs_verdict)
		self.ready_for_ads = None if ready_for_ads in (None, "") else bool(ready_for_ads)
		if blank(week):
			self.week = None
		else:
			try:
				self.week = _piece_week(week if isinstance(week, date) else date.fromisoformat(str(week)[:10]))
			except ValueError:
				raise StudioValidationError("week must be a date like 2026-11-22.", field="week") from None
		self.sort = "recent" if blank(sort) else str(sort).strip().lower()
		if self.sort not in SORTS:
			raise StudioValidationError("sort must be recent or rating.", field="sort")
		self.wants_verdict = self.verdict is not None or self.needs_verdict is not None
		self.wants_version = self.ready_for_ads is not None or self.sort == "rating"
		self.active = bool(
			self.wants_verdict or self.wants_version or self.week is not None or self.sort == "rating"
		)

	def facts(self, rows) -> dict[str, dict]:
		"""``{piece name: {"verdict", "ready", "rating", "week"}}`` for light piece rows (``name``, ``current_version``,
		``next_post``): one read each of the versions, their final verdicts and the next posts, only what was asked."""
		versions = (
			bulk("Studio Version", [r.get("current_version") for r in rows], ["ready_for_ads", "rating_avg", "rating_n"])
			if self.wants_version
			else {}
		)
		finals: dict[str, dict | None] = {}
		if self.wants_verdict:
			groups: dict[str, list] = {}
			names = sorted({r["current_version"] for r in rows if r.get("current_version")})
			for v in (
				get_all("Studio Verdict", filters={"version": ["in", names], "phase": "final"}, fields=["version", "verdict", "legacy_label", "judged_on", "creation"])
				if names
				else []
			):
				groups.setdefault(v["version"], []).append(v)
			finals = {k: verdict_rules.latest(v) for k, v in groups.items()}
		posts = bulk("Social Post", [r.get("next_post") for r in rows], ["slot_time"]) if self.week is not None else {}
		out = {}
		for r in rows:
			cv = r.get("current_version")
			v = versions.get(cv) or {}
			final = finals.get(cv)
			slot = parse_dt((posts.get(r.get("next_post")) or {}).get("slot_time")) if self.week is not None else None
			rating = v.get("rating_avg") if v.get("rating_n") else None
			out[r["name"]] = {
				"verdict": verdict_wire.label_of(final) if final else None,
				"ready": bool(v.get("ready_for_ads")),
				"rating": float(rating) if rating not in (None, "") else None,
				"week": _piece_week(slot.date()) if slot else None,
			}
		return out

	def keep(self, rows, facts) -> list[dict]:
		"""The rows that pass every filter asked, in the order given."""
		out = []
		for r in rows:
			f = facts[r["name"]]
			if self.verdict is not None and (f["verdict"] or "none") != self.verdict:
				continue
			if self.needs_verdict is not None and (f["verdict"] is None) != self.needs_verdict:
				continue
			if self.ready_for_ads is not None and f["ready"] != self.ready_for_ads:
				continue
			if self.week is not None and f["week"] != self.week:
				continue
			out.append(r)
		return out

	def order(self, rows, facts) -> list[dict]:
		"""Newest change first (the default), or best average rating first with the unrated last; ties by the default."""
		rows = sorted(rows, key=lambda r: (str(r.get("modified") or ""), r["name"]), reverse=True)
		if self.sort == "rating":
			rows.sort(key=lambda r: -(facts[r["name"]]["rating"] if facts[r["name"]]["rating"] is not None else -1.0))
		return rows


def board(assignee=None, format=None, persona=None, situation=None, layer=None, flavour_id=None, q=None,
          include_parked=False, limit_per_stage=None, batch=None, week=None, verdict=None, route=None,
          ready_for_ads=None, needs_verdict=None, sort=None, exclude_format=None, mode=None, use=None) -> dict:  # fmt: skip
	hidden = hide.parse(exclude_format)
	n = DEFAULT_PER_STAGE if limit_per_stage in (None, "") else int(limit_per_stage)
	if not 1 <= n <= MAX_PER_STAGE:
		raise StudioValidationError(
			f"limit_per_stage must be a number from 1 to {MAX_PER_STAGE}.", field="limit_per_stage"
		)
	rule_service.preload()
	loader = Loader(memo=True)
	ask = Derived(verdict, needs_verdict, ready_for_ads, week, sort)
	base = dict(
		assignee=assignee,
		format=format,
		persona=persona,
		situation=situation,
		layer=layer,
		flavour_id=flavour_id,
		batch=batch,
		route=route,
		exclude_format=hidden,
		mode=mode,
		use=use,
	)
	# one light read of every matching piece (stage, parked, modified), counted and cut into pages here, then one read of the
	# few columns' worth of rows the pages show: the same answer as a count and a page per stage, in two queries
	rows = get_all(
		PIECE,
		filters=_filters(**base, include_parked=True, include_rejected=True),
		or_filters=_or_filters(q),
		fields=["name", "stage", "parked", "modified", "current_version", "next_post"],
	)
	facts = ask.facts(rows) if ask.active else {}
	if ask.active:
		rows = ask.keep(rows, facts)
	rejected_count = sum(1 for r in rows if r.get("stage") == rejected.REJECTED)  # the folded "Rejected · N" group
	rows = [r for r in rows if r.get("stage") != rejected.REJECTED]
	parked_count = sum(1 for r in rows if not blank(r.get("parked")))
	live = [r for r in rows if include_parked or blank(r.get("parked"))]
	pages, total = {}, 0
	for stage in content.STAGES:
		mine = [r for r in live if r.get("stage") == stage]
		mine = ask.order(mine, facts)
		pages[stage] = mine
		total += len(mine)
	shown = {stage: mine[:n] for stage, mine in pages.items()}
	rows_by_name = bulk(PIECE, [r["name"] for mine in shown.values() for r in mine], piece_wire.PIECE_FIELDS)
	summaries = {
		w["id"]: w
		for w in loader.piece_summaries([rows_by_name[r["name"]] for mine in shown.values() for r in mine if r["name"] in rows_by_name])
	}
	columns = []
	for stage in content.STAGES:
		items = shown[stage]
		more = len(pages[stage]) > n
		columns.append(
			{
				"stage": stage,
				"count": len(pages[stage]),
				"items": [summaries[r["name"]] for r in items if r["name"] in summaries],
				"next": _board_cursor(ask, items) if more and items else None,
			}
		)
	return {"columns": columns, "total": total, "parked_count": parked_count, "rejected_count": rejected_count}


def _board_cursor(ask, items) -> str:
	"""The marker of a column's next page: the last row's modified time and name; with ``sort=rating`` the number of
	rows shown so far (a position, as the derived list pages read it)."""
	if ask.sort == "rating":
		return paging.encode_cursor(len(items), items[-1]["name"])
	return paging.encode_cursor(items[-1].get("modified"), items[-1]["name"])


def list_(
	stage=None, assignee=None, format=None, q=None, parked=None, due_before=None, limit=None, after=None,
	batch=None, situation=None, week=None, verdict=None, route=None, ready_for_ads=None, needs_verdict=None, sort=None,
	exclude_format=None, mode=None, use=None, campaign=None,
) -> dict:  # fmt: skip
	filters = _filters(
		assignee=assignee, format=format, stage=stage, parked_only=bool(parked), due_before=due_before,
		situation=situation, batch=batch, route=route, exclude_format=hide.parse(exclude_format), mode=mode, use=use,
		campaign=campaign,
	)  # fmt: skip
	ask = Derived(verdict, needs_verdict, ready_for_ads, week, sort)
	if not ask.active:
		page = paging.page(
			PIECE,
			filters=filters,
			fields=piece_wire.PIECE_FIELDS,
			limit=limit,
			after=after,
			or_filters=_or_filters(q),
		)
		return {"items": Loader().piece_summaries(page["items"]), "next": page["next"], "rejected_count": _rejected_count(filters, q)}
	return _derived_page(filters, q, ask, limit, after)


def _rejected_count(filters, q) -> int:
	"""How many rejected pieces the same filters would show: the number on the folded "Rejected · N" group. Not asked
	of a list that already is the rejected one."""
	if filters.get("stage") == rejected.REJECTED:
		return 0
	return _count({**filters, "stage": rejected.REJECTED}, _or_filters(q))


def _derived_page(filters, q, ask, limit, after) -> dict:
	"""A page of the pieces that pass the derived filters, ordered here and cut with a position marker (the shape the
	by-piece results use): the matching rows are read light, the page's rows whole."""
	n = paging.clamp_limit(limit)
	rows = get_all(
		PIECE, filters=filters, or_filters=_or_filters(q), fields=["name", "modified", "current_version", "next_post"]
	)
	facts = ask.facts(rows)
	names = [r["name"] for r in ask.order(ask.keep(rows, facts), facts)]
	start = 0
	if after:
		marker, last = paging.decode_cursor(after)
		try:
			start = names.index(last) + 1 if last in names else int(marker) + 1
		except (TypeError, ValueError):
			raise StudioValidationError("This page marker is not valid. Reload the list.", field="after") from None
	page = names[start : start + n]
	more = start + n < len(names)
	nxt = paging.encode_cursor(start + len(page) - 1, page[-1]) if more and page else None
	full = bulk(PIECE, page, piece_wire.PIECE_FIELDS)
	return {"items": Loader().piece_summaries([full[name] for name in page if name in full]), "next": nxt, "rejected_count": _rejected_count(filters, q)}


def _in_mode(rows, mode) -> list[dict]:
	"""``rows`` (pieces) the organic / paid switch keeps: organic leaves out Paid only; paid keeps creatives used for paid."""
	if mode == "organic":
		return [r for r in rows if r.get("use") != "Paid only" or r.get("stage") in ORGANIC_PAID_ONLY_STAGES]
	if mode == "paid":
		return [r for r in rows if "paid" in (r.get("use") or "").lower() and r.get("format") in PAID_FORMATS]
	return list(rows)


def _posts_in_mode(post_rows, mode) -> list[dict]:
	if not mode or not post_rows:
		return list(post_rows)
	pieces = bulk(PIECE, sorted({r.get("studio_piece") for r in post_rows if r.get("studio_piece")}), ["use", "format"])
	return [r for r in post_rows if _in_mode([pieces.get(r.get("studio_piece")) or {}], mode)]


def this_week(week_start=None, exclude_format=None, mode=None) -> dict:
	hidden = hide.parse(exclude_format)
	mode = _mode(mode)
	loader = Loader()
	start = derived.week_start(week_start) if week_start else derived.week_start(today_cairo())
	end = start + timedelta(days=6)
	lo, hi = start.isoformat(), end.isoformat()
	nxt = (end + timedelta(days=1)).isoformat()
	piece_rows = get_all(
		PIECE,
		filters={"archived": ["!=", 1], "parked": ["is", "not set"], "due_date": ["between", [lo, hi]]},
		fields=piece_wire.PIECE_FIELDS,
		order_by="due_date asc",
	)
	piece_rows = hide.keep_pieces([r for r in piece_rows if r.get("stage") != rejected.REJECTED], hidden)
	piece_rows = _in_mode(piece_rows, mode)
	post_rows = get_all(
		"Social Post",
		filters=[["studio_channel", "is", "set"], ["slot_time", ">=", lo], ["slot_time", "<", nxt]],
		fields=post_wire.POST_FIELDS,
		order_by="slot_time asc",
	)
	post_rows = hide.drop_rejected_posts(hide.keep_posts(post_rows, hidden))
	post_rows = _posts_in_mode(post_rows, mode)
	task_rows = get_all(
		"Studio Task",
		filters={"archived": ["!=", 1], "kind": "todo", "due": ["between", [lo, hi]]},
		fields=tasks_api.TASK_FIELDS,
		order_by="due asc",
	)
	shoot_rows = get_all(
		"Studio Shoot",
		filters={"archived": ["!=", 1], "shoot_date": ["between", [lo, hi]]},
		fields=["name", "assignee", "assignee_team"],
	)
	shoots = {s["name"]: s for s in shoot_rows}
	shot_rows = (
		get_all(
			"Studio Shot",
			filters={"shoot": ["in", list(shoots)], "archived": ["!=", 1]},
			fields=["name", "shoot", "what", "done"],
			order_by="sort_order asc",
		)
		if shoots
		else []
	)
	shoot_info = bulk("Studio Shoot", list(shoots), ["title", "shoot_date"])
	groups: dict[tuple, dict] = {}

	def group(person, team):
		key = (person or None, None if person else (team or None))
		return groups.setdefault(key, {"pieces": [], "posts": [], "tasks": [], "shots": []})

	for p, w in zip(piece_rows, loader.piece_summaries(piece_rows), strict=False):
		group(p.get("assignee"), p.get("assignee_team"))["pieces"].append(w)
	for p, w in zip(post_rows, loader.post_summaries(post_rows), strict=False):
		group(p.get("assignee"), p.get("assignee_team"))["posts"].append(w)
	for t, w in zip(task_rows, tasks_api.task_list(task_rows, loader.roles, loader.me), strict=False):
		group(t.get("assignee"), t.get("assignee_team"))["tasks"].append(w)
	for s in shot_rows:
		sh = shoots.get(s["shoot"], {})
		group(sh.get("assignee"), sh.get("assignee_team"))["shots"].append(
			piece_wire.shot_brief(s, shoot_info.get(s["shoot"]))
		)

	only_mine = actor.CREATOR in loader.roles and not actor.can_review(loader.roles)

	def order(key):
		person, team = key
		if person:
			return (0, loader.people.position(person), person)
		return (1, 0, team) if team else (2, 0, "")

	out = []
	for key in sorted(groups, key=order):
		person, team = key
		if only_mine and not (person and person == loader.me) and team != "creators":
			continue
		out.append(
			{
				"person": loader.people.key(person) if person else None,
				"team": team if not person else None,
				**groups[key],
			}
		)
	return {"week_start": lo, "week_end": hi, "groups": out}


READY_CAP = 200  # rows each section of the Ready view lists; its count is always the full number
NEXT_DAYS = 14


def ready(exclude_format=None, counts_only=False, mode=None) -> dict:
	"""The Ready view (API_CONTRACT 1.7): what is ready to use (stage Approved), what waits for the founder's tap
	(stage In review), both without parked or archived pieces, and the posts Scheduled in the next 14 days. Each section
	is ``{"count", "items"}``; ``counts_only`` leaves the items out (the one-line card on Today)."""
	hidden = hide.parse(exclude_format)
	mode = _mode(mode)
	loader = Loader(memo=True)

	def pieces(stage):
		rows = get_all(
			PIECE,
			filters={"stage": stage, "archived": ["!=", 1], "parked": ["is", "not set"]},
			fields=piece_wire.PIECE_FIELDS,
			order_by="modified desc",
		)
		return _in_mode(hide.keep_pieces(rows, hidden), mode)

	ready_rows, waiting_rows = pieces("Approved"), pieces("In review")
	start = today_cairo()
	end = start + timedelta(days=NEXT_DAYS + 1)
	post_rows = get_all(
		"Social Post",
		filters=[
			["studio_channel", "is", "set"], ["status", "=", "Scheduled"],
			["slot_time", ">=", start.isoformat()], ["slot_time", "<", end.isoformat()],
		],
		fields=post_wire.POST_FIELDS,
		order_by="slot_time asc",
	)  # fmt: skip
	post_rows = _posts_in_mode(hide.drop_rejected_posts(hide.keep_posts(post_rows, hidden)), mode)

	def section(rows, wire):
		return {"count": len(rows), "items": [] if counts_only else wire(rows[:READY_CAP])}

	return {
		"ready": section(ready_rows, loader.piece_summaries),
		"waiting": section(waiting_rows, loader.piece_summaries),
		"next14": section(post_rows, loader.post_summaries),
		"exclude_format": hidden,
		"from": start.isoformat(),
		"to": (end - timedelta(days=1)).isoformat(),
	}


# ---- writes ----------------------------------------------------------------------------------


def create(values: dict, extra: dict | None = None) -> dict:
	"""``values``: wire parameters the client sent (``title``, ``format`` ...). ``extra``: fields only a service sets
	(contract 1.15: ``origin``, ``parent_piece``, ``reference``, ``why_it_won``, ``angle``, ``hook``, ``flavours``)."""
	loader = Loader()
	title = str(_need(values.get("title"), "title")).strip()
	fmt = _choice(_need(values.get("format"), "format"), content.FORMATS, "format")
	use = _choice(values.get("use"), content.USES, "use")
	if not use:
		raise StudioValidationError(words.line("piece.use_required"), field="use")  # a piece says where it is used from the start
	level = values.get("level")
	for field, errs in (("use", content.conflicts_of(fmt, use)), ("level", content.level_errors(level))):
		if errs:
			raise StudioValidationError(errs[0], field=field)
	data = {
		"doctype": PIECE,
		"title": title,
		"title_ar": values.get("title_ar") or None,
		"format": fmt,
		"use": use,
		"persona": _choice(values.get("persona"), PERSONAS, "persona"),
		"situation": _choice(values.get("situation"), SITUATIONS, "situation"),
		"layer": _choice(values.get("layer"), LAYERS, "layer"),
		"level": int(level) if level else None,
		"series": values.get("series") or None,
		"no_flavour": 1 if values.get("no_flavour") else 0,
		"route": _choice(values.get("route"), ROUTES, "route"),
		"lane": values.get("lane") or None,
		"note": values.get("note") or None,
		"due_date": _date_or_none(values.get("due_date"), "due_date"),
		"stage": "Idea",
		"campaign": campaigns.resolve_for_new_piece(values.get("campaign")),  # CAMPAIGNS_SPEC: every new piece has a campaign
		"idea_group": (str(values["idea_group"]).strip() or None) if values.get("idea_group") else None,
		"hook_no": (str(values["hook_no"]).strip() or None) if values.get("hook_no") else None,
	}
	if values.get("flavour_ids"):
		data["flavours"] = [{"flavour": n} for n in _flavour_names(values["flavour_ids"])]
	team = _choice(values.get("assignee_team"), TEAMS, "assignee_team")
	if values.get("assignee"):
		data["assignee"] = _person_key(values["assignee"], "assignee")
	elif team:
		data["assignee_team"] = team
	elif actor.CREATOR in loader.roles and not actor.can_review(loader.roles) and loader.me:
		data["assignee"] = loader.me  # a creator's own piece stays theirs to edit
	data.update({k: v for k, v in (extra or {}).items() if v not in (None, "")})
	_refuse_blocked_title(data.get("title"), data.get("title_ar"))
	lacking = [m["field"] for m in requirements.blocking(data, "Idea", requirements.rows_or_default(), entering=True) if m["field"] != "caption"]
	if lacking:  # a Block row at Idea: the piece is born with it
		raise StudioValidationError(
			words.line("gate.requirement_missing", field=words.joined(words.term("reqfield", f) for f in lacking)), field=lacking[0]
		)
	doc = frappe.get_doc(data)
	doc.insert(ignore_permissions=True)
	campaigns.touch(doc.get("campaign"))
	return piece_full(doc.name, loader)


def update(piece_id, fields, base_modified=None) -> dict:
	if not isinstance(fields, dict) or not fields:
		raise StudioValidationError("fields must say what to change.", field="fields")
	unknown = sorted(set(fields) - set(UPDATABLE))
	if unknown:
		raise StudioValidationError(
			"These cannot be changed here: " + ", ".join(unknown) + ".", field="fields"
		)
	loader = Loader()
	row = _open(_one(piece_id))
	if actor.CREATOR in loader.roles and not actor.can_review(loader.roles) and not loader.is_mine(row):
		raise StudioNotPermittedError("You can only edit your own pieces.")
	if "campaign" in fields and actor.CREATOR in loader.roles and not actor.can_review(loader.roles):
		raise StudioNotPermittedError("Only the founder or the lead moves a piece to another campaign.")
	_check_stale(row, base_modified, loader)
	doc = frappe.get_doc(PIECE, piece_id)
	changed = set()
	before = _requirement_view(doc)

	def put(field, value):
		if (doc.get(field) or None) != (value or None):
			changed.add(field)
		doc.set(field, value)

	for f, v in fields.items():
		if f in ("title", "title_ar", "series", "lane", "batch", "own_text", "ad_copy", "note", "why"):
			if f == "title":
				_need(v, "fields")
			if f in ("title", "title_ar") and v:
				_refuse_blocked_title(v)
			put(f, (str(v).strip() or None) if v is not None else None)
		elif f == "use":
			use = _choice(v, content.USES, "use")
			if not use:
				raise StudioValidationError(words.line("piece.use_required"), field="use")  # an edit may change it, never blank it
			put(f, use)
		elif f == "persona":
			put(f, _choice(v, PERSONAS, "persona"))
		elif f == "situation":
			put(f, _choice(v, SITUATIONS, "situation"))
		elif f == "layer":
			put(f, _choice(v, LAYERS, "layer"))
		elif f == "route":
			put(f, _choice(v, ROUTES, "route"))
		elif f in ("angle", "hook", "idea_group", "hook_no"):
			put(f, (str(v).strip() or None) if v is not None else None)
		elif f == "campaign":
			if blank(v):
				raise StudioValidationError("A piece belongs to a campaign: pick one.", field="fields")
			if (doc.get("campaign") or None) != str(v).strip():
				campaigns.check_assignable(str(v).strip())
			put(f, str(v).strip())
		elif f == "level":
			errs = content.level_errors(v)
			if errs:
				raise StudioValidationError(errs[0], field="fields")
			put(f, int(v) if v not in (None, "") else None)
		elif f == "no_flavour":
			doc.set(f, 1 if v else 0)
		elif f == "flavour_ids":
			doc.set("flavours", [{"flavour": n} for n in _flavour_names(v or [])])
		elif f == "launch_id":
			if v and not frappe.db.exists("Studio Moment", v):
				raise StudioValidationError(f"{v} is not a moment.", field="fields")
			put("launch", v or None)
		elif f == "due_date":
			doc.set("due_date", _date_or_none(v, "fields"))
		elif f == "script":
			_apply_script(doc, v, changed)
	errors = content.conflicts_of(doc.get("format"), doc.get("use"))
	if errors:
		raise StudioValidationError(errors[0], field="fields")
	emptied = requirements.made_worse(before, _requirement_view(doc), doc.get("stage"), requirements.rows_or_default())
	if emptied:  # never make it worse: an edit may not blank what the stage requires, but may leave an old gap alone
		raise StudioValidationError(
			words.line("piece.requirement_blank", field=words.joined(words.term("reqfield", f) for f in emptied), stage=words.term("stage", doc.get("stage"))),
			field="fields",
		)
	if {"angle", "hook"} & set(fields):
		errors = paid_cycle.label_errors(doc.get("angle"), doc.get("hook"))
		if errors:
			raise StudioValidationError(errors[0], field="fields")
	doc.save(ignore_permissions=True)
	if changed & set(STALE_FIELDS):
		_mark_script_stale(piece_id)
	if "campaign" in changed:
		campaigns.touch(row.get("campaign"), doc.get("campaign"))  # the old and the new campaign
	return piece_full(piece_id, loader)


def _refuse_blocked_title(*texts) -> None:
	"""A title (or Arabic title) may not show Lotus or a delayed launch (``blocked_terms``)."""
	for t in texts:
		hit = blocked_terms.found(t)
		if hit:
			raise StudioValidationError(words.line("piece.title_blocked", term=hit.strip()), field="title")


def _requirement_view(doc) -> dict:
	"""The piece fields the requirements read, as plain values (``flavours`` as names)."""
	return {
		"title_ar": doc.get("title_ar"),
		"persona": doc.get("persona"),
		"situation": doc.get("situation"),
		"layer": doc.get("layer"),
		"level": doc.get("level"),
		"no_flavour": doc.get("no_flavour"),
		"flavours": [r.get("flavour") for r in doc.get("flavours") or []],
		"script_opening": doc.get("script_opening"),
		"script_lines": [{"line": r.get("line")} for r in doc.get("script_lines") or []],
		"format": doc.get("format"),
		"use": doc.get("use"),
		"stage": doc.get("stage"),
		"archived": doc.get("archived"),
		"parked": doc.get("parked"),
	}


def _apply_script(doc, script, changed):
	if not isinstance(script, dict):
		raise StudioValidationError("script must be an object.", field="fields")
	unknown = sorted(set(script) - set(SCRIPT_KEYS) - {"lines"})
	if unknown:
		raise StudioValidationError("Unknown script keys: " + ", ".join(unknown) + ".", field="fields")
	for key, field in SCRIPT_KEYS.items():
		if key not in script:
			continue
		v = script[key]
		if key == "holds":
			if v is not None and (not isinstance(v, list) or any(not isinstance(h, str) for h in v)):
				raise StudioValidationError("script.holds must be a list of text.", field="fields")
			v = json.dumps([h.strip() for h in v if h.strip()], ensure_ascii=False) if v else None
		else:
			v = (str(v).strip() or None) if v is not None else None
		if (doc.get(field) or None) != v:
			changed.add(field)
		doc.set(field, v)
	if "lines" in script:
		lines = script["lines"] or []
		if not isinstance(lines, list):
			raise StudioValidationError("script.lines must be a list.", field="fields")
		rows = []
		for ln in lines:
			if (
				not isinstance(ln, dict)
				or ln.get("lang") not in ("ar", "en", "broll")
				or not str(ln.get("line") or "").strip()
			):
				raise StudioValidationError(
					"Each script line needs a lang (ar, en or broll) and a line.", field="fields"
				)
			rows.append({"lang": ln["lang"], "t": ln.get("t") or None, "line": str(ln["line"]).strip()})
		before = [(r.get("lang"), r.get("t"), r.get("line")) for r in doc.get("script_lines") or []]
		if before != [(r["lang"], r["t"], r["line"]) for r in rows]:
			changed.add("script_lines")
		doc.set("script_lines", rows)


def _mark_script_stale(piece) -> None:
	"""A script or copy change: the script-phase verdicts of the piece go stale (``stale`` only ever goes 0 to 1)."""
	rows = get_all(
		"Studio Verdict", filters={"piece": piece, "phase": "script", "stale": ["!=", 1]}, fields=["name"]
	)
	for r in rows:
		frappe.db.set_value("Studio Verdict", r["name"], "stale", 1, update_modified=False)
	newest = verdict_newest(piece)
	if newest and newest.get("phase") == "script":
		frappe.db.set_value(PIECE, piece, "verdict_stale", 1, update_modified=False)


def verdict_newest(piece):
	from jarz_social.services.studio import verdicts

	return verdicts.latest(
		get_all("Studio Verdict", filters={"piece": piece}, fields=verdict_wire.VERDICT_FIELDS)
	)


def assign(piece_id, sent: dict, base_modified=None) -> dict:
	"""``sent``: only the parameters the client sent (``assignee``, ``assignee_team``, ``due_date``)."""
	if not sent:
		raise StudioValidationError("Say who it is for or give a due date.", field="assignee")
	loader = Loader()
	row = _open(_one(piece_id))
	_check_stale(row, base_modified, loader)
	doc = frappe.get_doc(PIECE, piece_id)
	who = None
	if "assignee" in sent:
		person = sent["assignee"]
		if person:
			_person_key(person, "assignee")
		doc.set("assignee", person or None)
		if person:
			doc.set("assignee_team", None)
			who = person
	if "assignee_team" in sent:
		team = _choice(sent["assignee_team"], TEAMS, "assignee_team")
		doc.set("assignee_team", team)
		if team:
			doc.set("assignee", None)
	if "due_date" in sent:
		doc.set("due_date", _date_or_none(sent["due_date"], "due_date"))
	doc.save(ignore_permissions=True)
	if who and who != loader.me:
		_notify_assigned(who, doc)
	return piece_full(piece_id, loader)


def _notify_assigned(person_key, doc) -> None:
	user = frappe.db.get_value("Studio Person", person_key, "user")
	if user:
		notify.notify(
			"assigned", [user], words.line("note.piece_yours", title=doc.title), words.line("note.piece_assigned_body"),
			doc=(PIECE, doc.name), route=f"/pieces/{doc.name}",
		)  # fmt: skip


def park_piece(piece_id, reason, loader: Loader | None = None) -> None:
	"""The park itself (no wire object back): ``park`` and ``campaigns.close`` (mark the rest Not used) both go through it."""
	text = _need(reason, "reason").strip()
	loader = loader or Loader()
	row = _open(_one(piece_id))
	if row.get("parked"):
		raise StudioAlreadyDoneError(current=piece_full(piece_id, loader))
	doc = frappe.get_doc(PIECE, piece_id)
	doc.parked, doc.parked_by, doc.parked_at = text, loader.me or loader.user, frappe.utils.now_datetime()
	doc.save(ignore_permissions=True)


def park(piece_id, reason) -> dict:
	loader = Loader()
	park_piece(piece_id, reason, loader)
	return piece_full(piece_id, loader)


def unpark(piece_id) -> dict:
	loader = Loader()
	row = _open(_one(piece_id))
	if not row.get("parked"):
		raise StudioAlreadyDoneError(current=piece_full(piece_id, loader))
	doc = frappe.get_doc(PIECE, piece_id)
	doc.parked, doc.parked_by, doc.parked_at = None, None, None
	doc.save(ignore_permissions=True)
	return piece_full(piece_id, loader)


def restore(piece_id, use=None, base_modified=None) -> dict:
	"""Bring an archived piece back (``archived`` 1 to 0) and, when ``use`` is given, set its use. The stage is not touched.

	Not an API method: the ``restore_archived`` data job calls it, so the Version log shows the caller's login and the
	stale check, the Rejected refusal and the format rule of ``pieces.update`` bind it too. A piece that is not archived
	only takes the use.
	"""
	rows = frappe.get_all(PIECE, filters={"name": piece_id}, fields=piece_wire.PIECE_FIELDS, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError()
	loader = Loader()
	row = _open(rows[0])
	_check_stale(row, base_modified, loader)
	doc = frappe.get_doc(PIECE, piece_id)
	if use not in (None, ""):
		doc.set("use", _choice(use, content.USES, "use"))
	errors = content.conflicts_of(doc.get("format"), doc.get("use"))
	if errors:
		raise StudioValidationError(errors[0], field="use")
	doc.set("archived", 0)
	doc.save(ignore_permissions=True)
	return piece_full(piece_id, loader)


def reject(piece_id, reason) -> dict:
	"""Founder or Lead (API_CONTRACT 1.13): the piece will never be used. A reason is required."""
	_one(piece_id)
	rejected.reject(piece_id, reason)
	return piece_full(piece_id, Loader())


def unreject(piece_id, reason) -> dict:
	"""Founder only, with a reason: the piece comes back (Idea, or In review when it has a version)."""
	_one(piece_id)
	rejected.unreject(piece_id, reason)
	return piece_full(piece_id, Loader())
