"""Logic behind the ``paid`` endpoint group (API_CONTRACT 3.12): overview, round_get, round_set, ad_set_state and
the queue (queue_add, queue_remove, queue_reorder). The API functions only check the role and call these.

Rules that need no database (``verdict_call``, ``read_due``, ``window_of``) are pure; the loaders read the plan
(Studio Round, Studio Ad) and the numbers (Social Ad Daily, summed here and never stored). The field-level rules
of the plan itself (states, one running ad per version, ``cbo_on``) stay in ``services/studio/paid.py``.

The WIN / AGAIN / RETIRE call is shown as a hint (``AdHint``) and never sets a state: the Founder does that.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

import frappe

from jarz_social.services.studio import rejected
from jarz_social.services.studio import actor, paid, words
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio import verdicts as verdict_rules
from jarz_social.services.studio.paid import AGAIN, RETIRE, RULE_KEYS, WIN, verdict_call  # noqa: F401  the one rule lives in paid.py
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioNotFoundError,
	StudioStaleError,
	StudioValidationError,
)
from jarz_social.services.studio.load import Loader, bulk, get_all
from jarz_social.services.studio.rules import get_rule, today_cairo
from jarz_social.services.studio.timefmt import iso_dt, parse_dt
from jarz_social.services.studio.wire import paid as wire
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import version as version_wire

ROUND = "Studio Round"
AD = "Studio Ad"
DAILY = "Social Ad Daily"
SIGNAL = "Studio Signal"
VERSION = "Studio Version"
PIECE = "Studio Piece"

# States the Founder may set with ad_set_state (Queued is only made by queue_add).
SETTABLE_STATES = tuple(s for s in paid.AD_STATES if s != paid.QUEUED)
READ_STATES = ("", "Testing", "One more round")  # states whose ads wait for a day-4 / day-7 read
ROUND_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,19}$")
SCALE_WINDOW_DAYS = 14  # the retire rule reads 14 days (paid-rules.md)
LAUNCH_LOOKAHEAD_DAYS = 7


# ====================================================================================== pure rules
def window_of(state, launch, d7, today) -> tuple[date, date] | None:
	"""The days the numbers of an ad cover: a test ad reads from the round's launch to day 7 (or today when
	day 7 is still ahead); an ad in scale reads its last 14 days. None before the round has started."""
	if launch is None:
		return None
	if (state or "") in paid.SCALE_STATES:
		return today - timedelta(days=SCALE_WINDOW_DAYS - 1), today
	end = min(today, d7) if d7 else today
	return (launch, end) if launch <= end else None


def read_due(state, state_set_at, d4, d7, today, in_round=True, archived=False) -> str | None:
	"""``d4`` / ``d7`` / None (DATA_MODEL 10): an ad in a round whose state is blank, Testing or One more round.
	d4 is due from the d4 date while no state was set yet; d7 from the d7 date while no state was set or the
	state was set before the d7 date. d7 wins when both are due."""
	if not in_round or archived or (state or "") not in READ_STATES or d4 is None or d7 is None:
		return None
	set_day = to_date(state_set_at)
	if today >= d7 and (set_day is None or set_day < d7):
		return "d7"
	if today >= d4 and set_day is None:
		return "d4"
	return None


# ====================================================================================== small loaders
def read_dates(launch) -> tuple[date | None, date | None]:
	"""d4 and d7: the launch date plus the rule offsets valid on the launch date (never stored)."""
	d = to_date(launch)
	if d is None:
		return None, None
	d4 = int(get_rule("read_d4_offset", d))
	d7 = int(get_rule("read_d7_offset", d))
	return d + timedelta(days=d4), d + timedelta(days=d7)


def _rules_on(on) -> dict:
	return {k: float(get_rule(k, on)) for k in RULE_KEYS}


def _round_row(code) -> dict:
	if blank(code):
		raise StudioNotFoundError()
	rows = get_all(ROUND, filters={"name": code}, fields=wire.ROUND_FIELDS)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def _ad_row(ad_id) -> dict:
	if blank(ad_id):
		raise StudioNotFoundError()
	rows = get_all(AD, filters={"name": ad_id}, fields=wire.AD_FIELDS)
	if not rows or rows[0].get("archived"):
		raise StudioNotFoundError()
	return rows[0]


def _queued_rows() -> list[dict]:
	rows = get_all(AD, filters={"state": paid.QUEUED, "archived": 0}, fields=wire.AD_FIELDS)
	return sorted(rows, key=lambda r: (r.get("queue_rank") or 10**9, str(r.get("creation") or ""), r["name"]))


def _compact_queue() -> None:
	"""Ranks run 1..n after an ad leaves or is removed (the rank is not an edit, so ``modified`` stays)."""
	for i, r in enumerate(_queued_rows(), 1):
		if r.get("queue_rank") != i:
			frappe.db.set_value(AD, r["name"], "queue_rank", i, update_modified=False)


# ====================================================================================== numbers and views
class _Plan:
	"""Everything the Ad wire needs for a batch of Studio Ad rows, each table read once."""

	def __init__(self, ad_rows, loader=None):
		self.loader = loader or Loader()
		self.today = today_cairo()
		self.rows = list(ad_rows)
		self.rounds = bulk(ROUND, [r.get("round") for r in self.rows], wire.ROUND_FIELDS)
		self.versions = bulk(VERSION, [r.get("version") for r in self.rows], version_wire.VERSION_FIELDS)
		piece_names = [
			r.get("piece") or self.versions.get(r.get("version"), {}).get("piece") for r in self.rows
		]
		self.pieces = bulk(PIECE, piece_names, piece_wire.PIECE_FIELDS)
		self.briefs = self.loader.version_briefs(
			list(self.versions.values()), {n: p.get("stage") for n, p in self.pieces.items()}
		)
		self._rules = None
		self._dates = {}
		self.totals = self._load_totals()

	@property
	def rules(self) -> dict:
		if self._rules is None:
			self._rules = _rules_on(self.today)
		return self._rules

	def dates_of(self, round_code):
		if round_code not in self._dates:
			rnd = self.rounds.get(round_code)
			self._dates[round_code] = read_dates(rnd.get("launch_date")) if rnd else (None, None)
		return self._dates[round_code]

	def window(self, row):
		rnd = self.rounds.get(row.get("round"))
		if not rnd or blank(row.get("social_ad")):
			return None
		return window_of(
			row.get("state"), to_date(rnd.get("launch_date")), self.dates_of(rnd["name"])[1], self.today
		)

	def _load_totals(self) -> dict:
		wins = {r["name"]: w for r in self.rows if (w := self.window(r))}
		if not wins:
			return {}
		ads = sorted({r["social_ad"] for r in self.rows if r["name"] in wins})
		lo = min(w[0] for w in wins.values())
		hi = max(w[1] for w in wins.values())
		daily = get_all(
			DAILY,
			filters={"social_ad": ["in", ads], "date": ["between", [lo, hi]]},
			fields=["social_ad", "date", "spend", "impressions", "reach", "clicks", "video_plays_3s", "purchases", "purchase_value"],
		)  # fmt: skip
		out = {}
		for r in self.rows:
			w = wins.get(r["name"])
			if not w:
				continue
			t = dict.fromkeys(
				("spend", "impressions", "reach", "clicks", "video_plays_3s", "purchases", "purchase_value"),
				0,
			)
			for d in daily:
				day = to_date(d.get("date"))
				if d.get("social_ad") == r["social_ad"] and day and w[0] <= day <= w[1]:
					for k in t:
						t[k] += float(d.get(k) or 0)
			out[r["name"]] = t
		return out

	def ad(self, row) -> dict:
		version = self.versions.get(row.get("version"))
		piece = self.pieces.get(row.get("piece") or (version or {}).get("piece"))
		brief = self.briefs.get(row.get("version"))
		d4, d7 = self.dates_of(row.get("round")) if row.get("round") else (None, None)
		w = self.window(row)
		nums = (
			wire.numbers(w[0], w[1], self.totals[row["name"]]) if w and row["name"] in self.totals else None
		)
		state = row.get("state") or ""
		due = read_due(state, row.get("state_set_at"), d4, d7, self.today, in_round=bool(row.get("round")))
		hint = None
		if nums and row.get("round"):
			_call, text, level = verdict_call(state, nums, d7, self.today, self.rules)
			hint = {"text": text, "level": level} if text else None
		return wire.ad(
			row,
			piece=version_wire.piece_ref(piece) if piece else None,
			version=brief,
			thumb=(brief or {}).get("thumb"),
			numbers_=nums,
			windows={"d4": _iso(d4), "d7": _iso(d7)},
			read_due=due,
			hint=hint,
			roles=self.loader.roles,
		)

	def call(self, row) -> str | None:
		"""WIN / AGAIN / RETIRE for one ad (None when the rules say nothing); the overview lists the retires."""
		w = self.window(row)
		if not w or not row.get("round") or row["name"] not in self.totals:
			return None
		nums = wire.numbers(w[0], w[1], self.totals[row["name"]])
		return verdict_call(row.get("state"), nums, self.dates_of(row["round"])[1], self.today, self.rules)[0]


def _iso(d):
	return d.isoformat() if d else None


def _ad_wire(ad_id, loader=None) -> dict:
	return _Plan([_ad_row(ad_id)], loader).ad(_ad_row(ad_id))


def _round_wire(row, loader=None) -> dict:
	loader = loader or Loader()
	ads = sorted(
		get_all(AD, filters={"round": row["name"], "archived": 0}, fields=wire.AD_FIELDS),
		key=lambda r: r["name"],
	)
	plan = _Plan(ads, loader)
	d4, d7 = read_dates(row.get("launch_date"))
	return wire.round_(
		row, d4, d7, loader.people.key(row.get("assignee")), [plan.ad(r) for r in ads], loader.roles
	)


def queue_wire(loader=None) -> dict:
	"""``PaidQueue``: the Queued ads in rank order."""
	loader = loader or Loader()
	rows = _queued_rows()
	versions = bulk(VERSION, [r.get("version") for r in rows], version_wire.VERSION_FIELDS)
	piece_of = {r["name"]: r.get("piece") or versions.get(r.get("version"), {}).get("piece") for r in rows}
	piece_rows = bulk(PIECE, list(piece_of.values()), piece_wire.PIECE_FIELDS)
	briefs = loader.version_briefs(
		list(versions.values()), {n: p.get("stage") for n, p in piece_rows.items()}
	)
	summaries = {s["id"]: s for s in loader.piece_summaries(list(piece_rows.values()))}
	items = []
	for r in rows:
		piece = summaries.get(piece_of[r["name"]])
		if piece is None or r.get("version") not in briefs:
			continue
		items.append(
			wire.queue_item(
				r,
				version=briefs[r["version"]],
				piece=piece,
				ready_for_ads=versions[r["version"]].get("ready_for_ads"),
				queued_by=loader.people.user(r.get("owner")),
				roles=loader.roles,
			)
		)
	return {"items": items}


# ====================================================================================== overview
def _day_name(d: date):
	return words.dow(d)


def overview() -> dict:
	rule_service.preload()
	loader = Loader(memo=True)
	today = today_cairo()
	rounds = sorted(
		get_all(ROUND, filters={"archived": 0}, fields=wire.ROUND_FIELDS),
		key=lambda r: (str(r.get("launch_date") or ""), r["name"]),
	)
	ads = get_all(AD, filters={"archived": 0}, fields=wire.AD_FIELDS)
	in_round = [a for a in ads if a.get("round")]
	plan = _Plan(in_round, loader)
	count = {}
	for a in in_round:
		count[a["round"]] = count.get(a["round"], 0) + 1
	briefs, dues = [], []
	for r in rounds:
		d4, d7 = read_dates(r.get("launch_date"))
		briefs.append(wire.round_brief(r, d4, d7, count.get(r["name"], 0)))
	for a in sorted(in_round, key=lambda r: r["name"]):
		d4, d7 = plan.dates_of(a["round"])
		code = a["round"]
		launch = to_date(plan.rounds[code]["launch_date"]) if code in plan.rounds else None
		due = read_due(a.get("state"), a.get("state_set_at"), d4, d7, today)
		if due:
			day = d7 if due == "d7" else d4
			dues.append(
				wire.due(
					f"read_{due}",
					words.line("paid.due_title", name=a["ad_name"], day=due[1]),
					words.line(
						"paid.due_note_today" if day == today else "paid.due_note_was",
						round=code, launched=_day_name(launch), day=due[1], was=_day_name(day),
					),
					day,
					"warn",
					f"/paid?round={code}",
					a["name"],
					code,
				)
			)
		if plan.call(a) == RETIRE:
			hint = plan.ad(a)["hint"]
			dues.append(
				wire.due(
					"retire",
					words.line("paid.retire_title", name=a["ad_name"]),
					hint["text"],
					today,
					"stop",
					f"/paid?round={code}",
					a["name"],
					code,
				)
			)
	queued = _queued_rows()
	versions = bulk(VERSION, [q.get("version") for q in queued], ["ready_for_ads"])
	ready = sum(1 for q in queued if versions.get(q.get("version"), {}).get("ready_for_ads"))
	for r in rounds:
		launch = to_date(r.get("launch_date"))
		if launch is None or not today <= launch <= today + timedelta(days=LAUNCH_LOOKAHEAD_DAYS):
			continue
		when = words.line("paid.launch_today") if launch == today else words.line(f"wdf.{launch.weekday()}")
		dues.append(
			wire.due(
				"round_launch",
				words.line("paid.launch_title", round=r["name"], when=when),
				words.line(
					"paid.launch_note", ads=words.count_ads(len(queued)), ready=ready, already=count.get(r["name"], 0)
				),
				launch,
				"warn" if launch == today else "info",
				f"/paid?round={r['name']}",
				None,
				r["name"],
			)
		)
	dues.sort(key=lambda d: (d["due_date"], {"stop": 0, "warn": 1, "info": 2}[d["level"]], d["title"]))
	signals = [
		wire.signal(s, loader.roles)
		for s in sorted(
			get_all(
				SIGNAL,
				filters={"section": "paid", "resolved": 0, "level": ["in", ["stop", "red"]]},
				fields=wire.SIGNAL_FIELDS,
			),
			key=lambda s: str(s.get("signal_date") or ""),
			reverse=True,
		)
	]
	synced = frappe.get_all(DAILY, fields=["modified"], order_by="modified desc", limit_page_length=1)
	as_of = (synced[0]["modified"] if synced else None) or loader.now
	return {
		"as_of": iso_dt(as_of),
		"rounds": briefs,
		"due": dues,
		"queue": queue_wire(loader)["items"],
		"stop_signs": signals,
	}


# ====================================================================================== rounds
def round_get(round_code) -> dict:
	return _round_wire(_round_row(round_code))


def round_set(round_code, launch_date, values: dict) -> dict:
	"""Create or move a round. ``values``: ``title`` and ``note`` only when sent (blank clears)."""
	code = (round_code or "").strip()
	if not code:
		raise StudioValidationError("Give the round a code, for example R4.", field="round_code")
	if not ROUND_CODE.match(code):
		raise StudioValidationError(
			"A round code is letters, numbers, - or _ (up to 20), for example R2b.", field="round_code"
		)
	if launch_date is None:
		raise StudioValidationError("A round needs a launch date.", field="launch_date")
	fields = {k: ((v or "").strip() or None) for k, v in values.items() if k in ("title", "note")}
	existing = frappe.db.exists(ROUND, code)
	if existing:
		doc = frappe.get_doc(ROUND, code)
		doc.launch_date = launch_date
		for k, v in fields.items():
			doc.set(k, v)
		doc.save(ignore_permissions=True)
	else:
		doc = frappe.get_doc(
			{
				"doctype": ROUND,
				"round_code": code,
				"launch_date": launch_date,
				"assignee": actor.person_for_user(),
				**fields,
			}
		)
		doc.insert(ignore_permissions=True)
	return _round_wire(_round_row(code))


# ====================================================================================== ads
def _clean_round(value, row) -> str | None:
	if value is None or str(value).strip() == "":
		return None
	code = str(value).strip()
	if not frappe.db.exists(ROUND, code):
		raise StudioValidationError(f"Round {code} does not exist. Create it first.", field="round_code")
	return code


def ad_set_state(ad_id, values: dict, base_modified=None) -> dict:
	"""Set an ad's state and round. ``values`` holds only what the client sent: ``round_code``, ``state``
	(``""`` clears to Not set), ``note``."""
	loader = Loader()
	row = _ad_row(ad_id)
	if base_modified is not None and row.get("modified") is not None:
		if parse_dt(row["modified"]).replace(microsecond=0) > parse_dt(base_modified).replace(microsecond=0):
			raise StudioStaleError(_ad_wire(ad_id, loader))
	old = row.get("state") or ""
	queued = old == paid.QUEUED
	new_round = _clean_round(values["round_code"], row) if "round_code" in values else row.get("round")
	if "state" in values:
		new_state = (values["state"] or "").strip()
		if new_state == paid.QUEUED:
			raise StudioValidationError("An ad is queued with queue_add, not set to Queued.", field="state")
		if new_state not in SETTABLE_STATES:
			raise StudioValidationError(
				"state must be Testing, Winner, One more round, Off, In scale or empty (Not set).",
				field="state",
			)
	elif queued and new_round:
		new_state = ""  # a round for a queued ad: it enters the round, not yet read
	else:
		new_state = old
	if queued and new_state != paid.QUEUED and not new_round:
		raise StudioValidationError(
			"An ad needs a round with a date before it leaves the queue.", field="round_code"
		)
	if new_state not in ("", paid.QUEUED) and not new_round:
		raise StudioValidationError(
			"An ad needs a round with a date before it gets a state.", field="round_code"
		)
	if new_round != row.get("round") and row.get("round") and not new_round and new_state:
		raise StudioValidationError("An ad with a state keeps its round.", field="round_code")
	launch = frappe.db.get_value(ROUND, new_round, "launch_date") if new_round else None
	if new_round and blank(launch):
		raise StudioValidationError(f"Round {new_round} has no launch date.", field="round_code")
	if new_state != old:
		others = frappe.get_all(AD, filters={"version": row.get("version"), "name": ["!=", row["name"]]}, pluck="state") if row.get("version") else []  # fmt: skip
		for err in paid.one_active_ad_errors(new_state, row.get("version"), others):
			raise StudioValidationError(err, field="state")
	today = today_cairo()
	updates = paid.state_change(
		old,
		new_state,
		new_round,
		launch,
		row.get("cbo_on"),
		today.isoformat(),
		loader.now,
		row.get("queue_rank"),
	)
	if queued and new_state == "":
		updates["state_set_at"] = None  # entering a round is not a read: the day-4 and day-7 reads stay due
	doc = frappe.get_doc(AD, ad_id)
	doc.round = new_round
	doc.state = new_state or None
	if "note" in values:
		doc.note = (values["note"] or "").strip() or None
	for k, v in updates.items():
		doc.set(k, v)
	doc.save(ignore_permissions=True)
	if queued and new_state != paid.QUEUED:
		_compact_queue()
	return _ad_wire(ad_id, loader)


# ====================================================================================== queue
def _not_ready_reason(version, final) -> str:
	"""Why a version is not ready for ads, in the order of the rule (derived.is_ready_for_ads)."""
	if version.get("kind") != "static":
		return f"Only a static can go to paid; this version is a {version.get('kind')}."
	if not final or final.get("verdict") != "RUN":
		return "The sell judge has not given this version a final RUN."
	if not version.get("rating_open"):
		return "The team rating on this version is closed."
	if version.get("hidden"):
		return "This version is hidden."
	return "This version is not ready for ads: it is already in a post or an ad, or its route or tags keep it out of paid."


def _next_name(base: str) -> str:
	name, n = base, 1
	while frappe.db.exists(AD, {"ad_name": name}):
		n += 1
		name = f"{base}-{n}"
	return name


def queue_add(version_id, note=None, any_format=False) -> dict:
	"""Queue a version for ads. ``any_format`` (contract 1.15, ``paid.creative_decide`` take): a reel, trial reel or carousel may
	join the queue too, and Ali's call replaces the static-only readiness test; the rejected and already-queued checks stay."""
	if blank(version_id):
		raise StudioValidationError("Say which version to queue.", field="version_id")
	rows = get_all(VERSION, filters={"name": version_id}, fields=version_wire.VERSION_FIELDS)
	if not rows:
		raise StudioNotFoundError()
	version = rows[0]
	rejected.refuse_if_rejected(version.get("piece"))  # no ad queue entry for a rejected piece
	loader = Loader()
	active = frappe.get_all(AD, filters={"version": version_id, "archived": 0, "state": ["in", list(paid.ACTIVE_STATES)]}, pluck="name")  # fmt: skip
	if active:
		raise StudioAlreadyDoneError(
			queue_wire(loader), "This version already has an ad that is queued or running."
		)
	if not any_format and not version.get("ready_for_ads"):
		finals = [v for v in loader.verdict_rows(version_names=[version_id]) if v.get("phase") == "final"]
		raise StudioValidationError(
			_not_ready_reason(version, verdict_rules.latest(finals) if finals else None), field="version_id"
		)
	rank = max([r.get("queue_rank") or 0 for r in _queued_rows()] + [0]) + 1
	doc = frappe.get_doc(
		{
			"doctype": AD,
			"ad_name": _next_name(version_id.lower()),
			"piece": version.get("piece"),
			"version": version_id,
			"state": paid.QUEUED,
			"queue_rank": rank,
			"queue_note": (note or "").strip() or None,
		}
	)
	doc.insert(ignore_permissions=True)
	return queue_wire(loader)


def queue_remove(ad_id) -> dict:
	row = _ad_row(ad_id)
	if (row.get("state") or "") != paid.QUEUED:
		raise StudioAlreadyDoneError(
			queue_wire(), "This ad has left the queue; remove it from its round instead."
		)
	frappe.delete_doc(AD, ad_id, ignore_permissions=True, force=True)
	_compact_queue()
	return queue_wire()


def queue_reorder(ad_ids) -> dict:
	if not isinstance(ad_ids, list) or any(not isinstance(a, str) for a in ad_ids):
		raise StudioValidationError(
			"ad_ids must be the list of queued ad ids in the new order.", field="ad_ids"
		)
	if len(set(ad_ids)) != len(ad_ids):
		raise StudioValidationError("An ad appears twice in the list.", field="ad_ids")
	queued = _queued_rows()
	if set(ad_ids) != {r["name"] for r in queued}:
		raise StudioValidationError(
			"The list must hold exactly the ads that are in the queue now.", field="ad_ids"
		)
	for i, name in enumerate(ad_ids, 1):
		if next(r for r in queued if r["name"] == name).get("queue_rank") != i:
			frappe.db.set_value(AD, name, "queue_rank", i, update_modified=False)
	return queue_wire()
