"""Studio Campaign rules (CAMPAIGNS_SPEC, contract 1.22): one home per shoot topic, rounds, the default One-offs campaign.

A campaign is a launch, a tease, a shoot batch or a series season. Every new piece belongs to one. This module holds
the parts other services and the DocType controllers call (no API, no wire shapes; those are ``campaigns_api``):

* the title, built by the server from topic, kind and month, never typed;
* the controlled topic list (flavours, the series, ``Brand``, ``One-offs``);
* the default monthly One-offs campaign a piece gets when no campaign is given;
* ``last_activity`` (``touch``) and the automatic rounds (``on_sent_back``: a version of the campaign's current round that
  is sent back starts the next round, once);
* the derived status and ``no_date`` (pure functions, tested without a site).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import frappe

from jarz_social.services.studio import options
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.timefmt import now_iso, parse_dt

CAMPAIGN = "Studio Campaign"
KINDS = ("Launch", "Tease", "Shoot batch", "Series season", "Seasonal", "One-offs")
DATED_KINDS = ("Launch", "Tease")  # these need a launch with a date, or they are "On hold: no date"
AESTHETICS = "Aesthetics"  # brand look shoots (jars, light, styling), not tied to one flavour
BRAND = "Brand"
ONE_OFFS = "One-offs"
NOT_USED_REASON = "Campaign closed: not used"  # the park reason of close with mark_rest_not_used
STATUSES = ("Making", "In review", "Ready", "Live", "Done")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
EARLY_STAGES = ("Idea", "Script", "To shoot", "To edit")  # before In review: the piece is still being made
WAITING_STAGE = "In review"


# ---- title, month, topics ----------------------------------------------------------------------


def now() -> datetime:
	"""Cairo wall time now, naive (what Frappe stores)."""
	return parse_dt(now_iso())


def first_of_month(value=None) -> date:
	d = to_date(value) or now().date()
	return d.replace(day=1)


def build_title(topic: str, kind: str, month) -> str:
	"""``Carrot Cheesecake · Launch · Dec 2026``."""
	m = first_of_month(month)
	return f"{topic} · {kind} · {MONTHS[m.month - 1]} {m.year}"


def topics() -> list[str]:
	"""The controlled topic list: every flavour (live, paused, seasonal and coming), the series, ``Aesthetics``, ``Brand`` and ``One-offs``."""
	flavours = frappe.get_all(
		"Studio Flavour",
		filters={"archived": ["!=", 1]},
		fields=["flavour_name", "sort_order"],
		order_by="sort_order asc, flavour_name asc",
		limit_page_length=0,
	)
	out = [r["flavour_name"] for r in flavours if r.get("flavour_name")]
	out += list(options.SERIES) + [AESTHETICS, BRAND, ONE_OFFS]
	return list(dict.fromkeys(out))


def canonical_topic(topic) -> str:
	"""The topic as the list spells it (any capitalisation is accepted), or a VALIDATION error on ``topic``."""
	text = " ".join(str(topic or "").split())
	if not text:
		raise StudioValidationError("topic is needed.", field="topic")
	for t in topics():
		if t.lower() == text.lower():
			return t
	raise StudioValidationError(f"{text} is not a campaign topic. Pick one from the list.", field="topic")


def canonical_kind(kind) -> str:
	text = " ".join(str(kind or "").split())
	if not text:
		raise StudioValidationError("kind is needed.", field="kind")
	for k in KINDS:
		if k.lower() == text.lower():
			return k
	raise StudioValidationError("kind must be one of: " + ", ".join(KINDS) + ".", field="kind")


def validate_doc(doc) -> None:
	"""Studio Campaign controller: the title is always rebuilt (never typed); a launch must be a launch root."""
	doc.kind = canonical_kind(doc.kind)
	if blank(doc.topic):
		raise StudioValidationError("topic is needed.", field="topic")
	doc.month = first_of_month(doc.month)
	doc.title = build_title(doc.topic, doc.kind, doc.month)
	if doc.current_round in (None, 0):
		doc.current_round = 1
	if not blank(doc.launch):
		check_launch(doc.launch)


def check_launch(moment) -> None:
	row = frappe.db.get_value("Studio Moment", moment, ["kind", "parent_moment"], as_dict=True)
	if not row:
		raise StudioValidationError(f"{moment} is not a moment.", field="launch")
	if row.get("kind") != "launch" or row.get("parent_moment"):
		raise StudioValidationError("A campaign launch must be a launch moment, not a step of one.", field="launch")


# ---- derived: status and no_date (pure) ---------------------------------------------------------


def active_piece(piece: dict) -> bool:
	"""A piece that counts toward the campaign's status: not archived, not rejected, not parked."""
	return not (piece.get("archived") or piece.get("rejected") or piece.get("parked"))


def derive_status(closed: bool, pieces: list[dict]) -> str:
	"""``Done`` if closed; else ``In review`` when a piece's current version waits for the founder; else ``Making`` when a
	piece is still before In review; else ``Live`` when a piece is posted or in ads; else ``Ready`` (approved, nothing
	posted). ``pieces``: ``{stage, waiting, posted, in_ads, parked, rejected, archived}`` (a parked, rejected or archived
	piece is left out). A campaign with no piece in play is ``Making``."""
	if closed:
		return "Done"
	live = [p for p in pieces if active_piece(p)]
	if not live:
		return "Making"
	if any(p.get("waiting") for p in live):
		return "In review"
	if any(p.get("stage") in EARLY_STAGES for p in live):
		return "Making"
	if any(p.get("posted") or p.get("in_ads") for p in live):
		return "Live"
	return "Ready"


def derive_no_date(closed: bool, kind: str | None, launch: str | None, launch_date) -> bool:
	"""``On hold: no date``: the launch is set and has no date, or a Launch / Tease campaign has no launch at all."""
	if closed:
		return False
	if not blank(launch):
		return blank(launch_date)
	return kind in DATED_KINDS


# ---- the default campaign -----------------------------------------------------------------------


def open_campaign(topic: str, kind: str, month=None) -> str | None:
	"""The name of an open campaign for (topic, kind) (and the month when given), newest first, or None."""
	filters: dict = {"topic": topic, "kind": kind, "closed": ["!=", 1]}
	if month is not None:
		filters["month"] = first_of_month(month)
	rows = frappe.get_all(CAMPAIGN, filters=filters, fields=["name"], order_by="creation desc", limit_page_length=1)
	return rows[0]["name"] if rows else None


def default_campaign() -> str:
	"""The open ``One-offs · One-offs · <Mon YYYY>`` campaign of the current month; made on first use."""
	month = first_of_month()
	found = open_campaign(ONE_OFFS, ONE_OFFS, month)
	if found:
		return found
	doc = frappe.get_doc(
		{
			"doctype": CAMPAIGN, "topic": ONE_OFFS, "kind": ONE_OFFS, "month": month, "current_round": 1,
			"title": build_title(ONE_OFFS, ONE_OFFS, month), "last_activity": now(),
		}
	)  # fmt: skip
	doc.insert(ignore_permissions=True)
	return doc.name


def check_assignable(campaign: str) -> None:
	"""A piece may be put in a campaign that exists and is open."""
	row = frappe.db.get_value(CAMPAIGN, campaign, ["name", "closed", "title"], as_dict=True)
	if not row:
		raise StudioValidationError(f"{campaign} is not a campaign.", field="campaign")
	if row.get("closed"):
		raise StudioValidationError(f"{row.get('title') or campaign} is closed. Reopen it first, or pick another campaign.", field="campaign")


def resolve_for_new_piece(campaign=None) -> str:
	"""The campaign a new piece gets: the one given (it must exist and be open), else this month's One-offs."""
	name = str(campaign).strip() if not blank(campaign) else ""
	if name:
		check_assignable(name)
		return name
	return default_campaign()


def quiet_open(now_dt, days) -> list[dict]:
	"""Open campaigns whose ``last_activity`` is older than ``days`` days (Today's "Close it?" lines), quietest first."""
	cutoff = now_dt - timedelta(days=int(days))
	return frappe.get_all(
		CAMPAIGN,
		filters={"closed": ["!=", 1], "last_activity": ["<", cutoff]},
		fields=["name", "title", "topic", "kind", "last_activity"],
		order_by="last_activity asc",
		limit_page_length=0,
	)


# ---- activity and rounds -------------------------------------------------------------------------


def touch(*names) -> None:
	"""``last_activity`` of these campaigns is now. Never raises: activity is a note, not a rule."""
	stamp = now()
	for name in dict.fromkeys(n for n in names if n):
		try:
			frappe.db.set_value(CAMPAIGN, name, "last_activity", stamp, update_modified=False)
		except Exception:  # noqa: BLE001
			frappe.log_error(title="Studio campaign touch failed", message=str(name))


def campaign_of_piece(piece: str | None) -> str | None:
	if not piece:
		return None
	return frappe.db.get_value("Studio Piece", piece, "campaign") or None


def round_for_piece(piece: str | None) -> int | None:
	"""The ``current_round`` of the piece's campaign (stamped on a new version), or None when it has none."""
	name = campaign_of_piece(piece)
	if not name:
		return None
	return int(frappe.db.get_value(CAMPAIGN, name, "current_round") or 1)


def touch_for_piece(piece: str | None) -> None:
	touch(campaign_of_piece(piece))


def on_sent_back(version_name: str) -> int | None:
	"""A version was sent back (review outcome Fix). When it carries the campaign's current round, that round is over: the
	campaign's ``current_round`` goes up by one, once (a second send-back in the same round finds the round already
	moved on). Returns the new round, or None when nothing changed."""
	ver = frappe.db.get_value("Studio Version", version_name, ["piece", "round"], as_dict=True)
	if not ver or ver.get("round") in (None, ""):
		return None
	name = campaign_of_piece(ver.get("piece"))
	if not name:
		return None
	current = int(frappe.db.get_value(CAMPAIGN, name, "current_round") or 1)
	if int(ver["round"]) != current:
		touch(name)
		return None
	stamp = now()
	frappe.db.set_value(
		CAMPAIGN, name, {"current_round": current + 1, "round_bumped_at": stamp, "last_activity": stamp}, update_modified=False
	)
	return current + 1
