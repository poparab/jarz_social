"""Logic behind the ``campaigns`` endpoint group (CAMPAIGNS_SPEC section 3, contract 1.22).

The API functions only check the role and call these. A campaign's status, ``no_date`` and totals are derived on every
read from its pieces (never stored); ``last_activity`` and ``current_round`` are the two stored facts the rest of the
Studio keeps up to date (``campaigns.touch`` and ``campaigns.on_sent_back``).
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import campaigns, derived, paging, pieces_api, usage
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioNotFoundError,
	StudioValidationError,
)
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.lookups import bulk, child_rows
from jarz_social.services.studio.staleness import check_stale
from jarz_social.services.studio.wire import campaign as wire
from jarz_social.services.studio.wire import flavours as flavour_wire
from jarz_social.services.studio.wire import moments as moment_wire
from jarz_social.services.studio.wire import piece as piece_wire

CAMPAIGN = campaigns.CAMPAIGN
PIECE = "Studio Piece"
STATES = ("active", "done", "all")
LIGHT_PIECE_FIELDS = [
	"name", "title", "stage", "use", "format", "parked", "rejected_reason", "current_version", "campaign", "idea_group",
	"hook_no", "ad_decision", "creation",
]  # fmt: skip
VERSION_COLUMNS = ["name", "kind", "creation", "review_outcome", "is_current", "round", "version_no"]
UPDATABLE = ("topic", "flavour", "launch", "owner", "drive_folder", "note", "shoots")
COVER_CANDIDATES = 3  # the newest versions of a campaign looked at for a picture


# ---- reads ---------------------------------------------------------------------------------


def topics() -> dict:
	return {"topics": campaigns.topics(), "kinds": list(campaigns.KINDS)}


def _row_of(campaign_id) -> dict:
	rows = get_all(CAMPAIGN, filters={"name": campaign_id}, fields=wire.CAMPAIGN_FIELDS)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def _piece_facts(piece_rows, loader: Loader) -> dict[str, dict]:
	"""``{piece: {stage, waiting, posted, in_ads, approved, marked, rejected, parked, ver}}``: what the totals and the
	status read about each piece. ``ver`` is the current version's row (or None)."""
	if not piece_rows:
		return {}
	versions = loader.bulk("Studio Version", [r.get("current_version") for r in piece_rows], VERSION_COLUMNS)
	found = usage.load(piece_rows, loader)
	out = {}
	for r in piece_rows:
		ver = versions.get(r.get("current_version"))
		flags = found[r["name"]]["flags"]
		stage = r.get("stage")
		is_current = bool(ver and ver.get("is_current"))
		out[r["name"]] = {
			"stage": stage,
			"waiting": stage == campaigns.WAITING_STAGE and is_current and blank(ver.get("review_outcome")),
			"posted": bool(flags.get("posted")) or stage in ("Posted", "Read"),
			"in_ads": bool(flags.get("in_ads")),
			"approved": stage in derived.APPROVED_STAGES or bool(is_current and ver.get("review_outcome") == "Approved"),
			"not_used_flag": bool(flags.get("not_used")),
			"marked": r.get("parked") == campaigns.NOT_USED_REASON,
			"rejected": bool(r.get("rejected_reason")) or stage == "Rejected",
			"parked": r.get("parked"),
			"archived": False,
			"idea_group": r.get("idea_group"),
			"ver": ver,
		}
	return out


def _totals(facts_of_campaign: list[dict]) -> dict:
	"""``pieces`` are the ones in play (not rejected, not marked Not used); ``not_used`` is those marked plus the ones the
	Library calls Not used (approved, never used, past ``library_not_used_days``)."""
	play = [f for f in facts_of_campaign if not f["rejected"] and not f["marked"]]
	live = [f for f in play if not f["parked"]]
	return {
		"pieces": len(play),
		"approved": sum(1 for f in play if f["approved"]),
		"waiting": sum(1 for f in live if f["waiting"]),
		"posted": sum(1 for f in play if f["posted"]),
		"in_ads": sum(1 for f in play if f["in_ads"]),
		"not_used": sum(1 for f in facts_of_campaign if f["marked"] and not f["rejected"]) + sum(1 for f in play if f["not_used_flag"]),
		"idea_groups": len({f["idea_group"] for f in play if not blank(f.get("idea_group"))}),
	}


def _rows(campaign_rows: list[dict], loader: Loader, piece_rows=None, facts=None) -> list[dict]:
	"""``[CampaignRow]`` for campaign rows, in order. One read of the pieces, the versions, the flags and the pictures for
	the whole page."""
	names = [c["name"] for c in campaign_rows]
	if piece_rows is None:
		piece_rows = (
			get_all(PIECE, filters={"campaign": ["in", names], "archived": ["!=", 1]}, fields=LIGHT_PIECE_FIELDS, order_by="creation asc")
			if names
			else []
		)
	facts = facts if facts is not None else _piece_facts(piece_rows, loader)
	by_campaign: dict[str, list[dict]] = {n: [] for n in names}
	for r in piece_rows:
		by_campaign.setdefault(r.get("campaign"), []).append(r)
	flavours = bulk("Studio Flavour", [c.get("flavour") for c in campaign_rows], ["name", "flavour_id", "flavour_name"])
	moments = bulk("Studio Moment", [c.get("launch") for c in campaign_rows], ["name", "title", "kind", "effective_date", "date"])
	covers = _covers(by_campaign, facts, loader)
	out = []
	for c in campaign_rows:
		mine = [facts[r["name"]] for r in by_campaign.get(c["name"], []) if r["name"] in facts]
		closed = bool(c.get("closed"))
		moment = moments.get(c.get("launch"))
		launch_date = (moment.get("effective_date") or moment.get("date")) if moment else None
		launch_ref = {**moment_wire.moment_ref(moment), "effective_date": wire.iso_date(launch_date)} if moment else None
		out.append(
			wire.row(
				c,
				status=campaigns.derive_status(closed, mine),
				no_date=campaigns.derive_no_date(closed, c.get("kind"), c.get("launch"), launch_date),
				totals=_totals(mine),
				flavour=flavour_wire.flavour_ref(flavours.get(c.get("flavour"))),
				launch=launch_ref,
				launch_date=launch_date,
				owner=loader.people.key(c.get("campaign_owner")),
				cover_thumb=covers.get(c["name"]),
			)
		)
	return out


def _covers(by_campaign, facts, loader: Loader) -> dict[str, dict | None]:
	"""``{campaign: Media}``: the picture of the newest version among its pieces in play that has one."""
	picked: dict[str, list[dict]] = {}
	for name, rows in by_campaign.items():
		vers = [
			facts[r["name"]]["ver"]
			for r in rows
			if r["name"] in facts and facts[r["name"]]["ver"] and not facts[r["name"]]["rejected"] and not facts[r["name"]]["marked"]
		]
		vers.sort(key=lambda v: str(v.get("creation") or ""), reverse=True)
		picked[name] = vers[:COVER_CANDIDATES]
	thumbs = loader.thumbs([v for vs in picked.values() for v in vs]) if any(picked.values()) else {}
	return {name: next((thumbs.get(v["name"]) for v in vs if thumbs.get(v["name"])), None) for name, vs in picked.items()}


def _state(value) -> str:
	state = (str(value).strip().lower() if not blank(value) else "active")
	if state not in STATES:
		raise StudioValidationError("state must be active, done or all.", field="state")
	return state


def list_(state=None, kind=None, q=None, cursor=None, limit=None) -> dict:
	state = _state(state)
	filters: dict = {}
	if state == "active":
		filters["closed"] = ["!=", 1]
	elif state == "done":
		filters["closed"] = 1
	if not blank(kind):
		filters["kind"] = campaigns.canonical_kind(kind)
	text = str(q or "").strip()
	or_filters = [["title", "like", f"%{text}%"], ["topic", "like", f"%{text}%"]] if text else None
	page = paging.page(
		CAMPAIGN, filters=filters, fields=wire.CAMPAIGN_FIELDS, limit=limit, after=cursor, order=("last_activity", "desc"), or_filters=or_filters
	)
	loader = Loader(memo=True)
	return {"items": _rows(page["items"], loader), "next_cursor": page["next"]}


def _shoots(campaign_name) -> list[dict]:
	rows = child_rows("Studio Campaign Shoot", CAMPAIGN, [campaign_name], ["shoot"]).get(campaign_name, [])
	shoots = bulk("Studio Shoot", [r["shoot"] for r in rows], ["name", "title", "shoot_date"])
	return [wire.shoot_ref(shoots[r["shoot"]]) for r in rows if r["shoot"] in shoots]


def _pieces(campaign_name, loader: Loader) -> tuple[list[dict], list[dict], dict]:
	"""``(CampaignPiece list, full piece rows, facts)`` of a campaign: every piece that is not archived, grouped by idea."""
	rows = get_all(PIECE, filters={"campaign": campaign_name, "archived": ["!=", 1]}, fields=piece_wire.PIECE_FIELDS, order_by="creation asc")
	facts = _piece_facts(rows, loader)
	summaries = loader.piece_summaries(rows, with_paid=False)
	out = [
		wire.piece(s, waiting=facts[s["id"]]["waiting"], posted=facts[s["id"]]["posted"], in_ads=facts[s["id"]]["in_ads"])
		for s in summaries
	]
	order = {r["name"]: i for i, r in enumerate(rows)}
	out.sort(key=lambda p: (p["idea_group"] is None, str(p["idea_group"] or "").lower(), str(p["hook"] or ""), order.get(p["id"], 0)))
	return out, rows, facts


def _wire_of(campaign_id, loader: Loader | None = None) -> dict:
	loader = loader or Loader()
	c = _row_of(campaign_id)
	pieces, rows, facts = _pieces(campaign_id, loader)
	row = _rows([c], loader, piece_rows=rows, facts=facts)[0]
	return wire.campaign(row, c=c, shoots=_shoots(campaign_id), pieces=pieces)


def get(campaign_id) -> dict:
	if blank(campaign_id):
		raise StudioValidationError("campaign_id is needed.", field="campaign_id")
	return _wire_of(str(campaign_id).strip())


# ---- writes --------------------------------------------------------------------------------


def _person(key, field="owner"):
	if blank(key):
		return None
	key = str(key).strip()
	if not frappe.db.exists("Studio Person", key):
		raise StudioValidationError(f"{key} is not on the team.", field=field)
	return key


def _flavour(name, field="flavour"):
	if blank(name):
		return None
	name = str(name).strip()
	if not frappe.db.exists("Studio Flavour", name):
		raise StudioValidationError(f"{name} is not a flavour.", field=field)
	return name


def _launch(moment, field="launch"):
	if blank(moment):
		return None
	moment = str(moment).strip()
	campaigns.check_launch(moment)
	return moment


def _shoot_rows(ids, field="shoots"):
	if ids is None:
		return []
	if not isinstance(ids, (list, tuple)):
		raise StudioValidationError("shoots must be a list of shoot ids.", field=field)
	out = []
	for i in dict.fromkeys(str(x).strip() for x in ids if not blank(x)):
		if not frappe.db.exists("Studio Shoot", i):
			raise StudioValidationError(f"{i} is not a shoot.", field=field)
		out.append({"shoot": i})
	return out


def _text(value) -> str | None:
	return (str(value).strip() or None) if value is not None else None


def create(topic, kind, flavour=None, launch=None, owner=None, drive_folder=None, note=None, month=None, confirm_new=False) -> dict:
	"""A new campaign, or ``{"similar": [CampaignRow]}`` (nothing created) when an open one with the same topic and kind
	exists and ``confirm_new`` is not set."""
	topic = campaigns.canonical_topic(topic)
	kind = campaigns.canonical_kind(kind)
	loader = Loader()
	if not confirm_new:
		same = get_all(CAMPAIGN, filters={"topic": topic, "kind": kind, "closed": ["!=", 1]}, fields=wire.CAMPAIGN_FIELDS, order_by="last_activity desc")
		if same:
			return {"similar": _rows(same, loader)}
	if flavour is None or blank(flavour):  # a flavour topic names its flavour
		match = frappe.get_all("Studio Flavour", filters={"flavour_name": topic}, fields=["name"], limit_page_length=1)
		flavour = match[0]["name"] if match else None
	first = campaigns.first_of_month(month)
	doc = frappe.get_doc(
		{
			"doctype": CAMPAIGN,
			"topic": topic,
			"kind": kind,
			"month": first,
			"title": campaigns.build_title(topic, kind, first),
			"flavour": _flavour(flavour),
			"launch": _launch(launch),
			"campaign_owner": _person(owner),
			"drive_folder": _text(drive_folder),
			"note": _text(note),
			"current_round": 1,
			"last_activity": campaigns.now(),
		}
	)
	doc.insert(ignore_permissions=True)
	return _wire_of(doc.name, loader)


def update(campaign_id, fields, base_modified=None) -> dict:
	if blank(campaign_id):
		raise StudioValidationError("campaign_id is needed.", field="campaign_id")
	if not isinstance(fields, dict) or not fields:
		raise StudioValidationError("fields must say what to change.", field="fields")
	unknown = sorted(set(fields) - set(UPDATABLE))
	if unknown:
		raise StudioValidationError("These cannot be changed here: " + ", ".join(unknown) + ".", field="fields")
	loader = Loader()
	row = _row_of(str(campaign_id).strip())
	check_stale(row.get("modified"), base_modified, lambda: _wire_of(row["name"], loader))
	doc = frappe.get_doc(CAMPAIGN, row["name"])
	for f, v in fields.items():
		if f == "topic":  # a rename: the controller rebuilds the title from the new topic
			doc.set("topic", campaigns.canonical_topic(v))
			doc.set("title", campaigns.build_title(doc.topic, doc.kind, doc.month))
		elif f == "flavour":
			doc.set("flavour", _flavour(v, "fields"))
		elif f == "launch":
			doc.set("launch", _launch(v, "fields"))
		elif f == "owner":
			doc.set("campaign_owner", _person(v, "fields"))
		elif f in ("drive_folder", "note"):
			doc.set(f, _text(v))
		elif f == "shoots":
			doc.set("shoots", _shoot_rows(v, "fields"))
	doc.set("last_activity", campaigns.now())
	doc.save(ignore_permissions=True)
	return _wire_of(row["name"], loader)


def _mark_rest_not_used(campaign_name, loader: Loader) -> list[str]:
	"""Park (reason ``Campaign closed: not used``) every piece of the campaign that is not posted, not scheduled, not in ads,
	not rejected and not already parked. Goes through the park path (``pieces_api.park_piece``)."""
	rows = get_all(PIECE, filters={"campaign": campaign_name, "archived": ["!=", 1]}, fields=LIGHT_PIECE_FIELDS, order_by="creation asc")
	facts = _piece_facts(rows, loader)
	parked = []
	for r in rows:
		f = facts[r["name"]]
		if f["rejected"] or r.get("parked") or f["posted"] or f["in_ads"] or r.get("stage") in ("Scheduled", "Posted", "Read"):
			continue
		pieces_api.park_piece(r["name"], campaigns.NOT_USED_REASON, loader)
		parked.append(r["name"])
	return parked


def close(campaign_id, mark_rest_not_used=False) -> dict:
	if blank(campaign_id):
		raise StudioValidationError("campaign_id is needed.", field="campaign_id")
	loader = Loader()
	row = _row_of(str(campaign_id).strip())
	if row.get("closed"):
		raise StudioAlreadyDoneError(current=_wire_of(row["name"], loader))
	if mark_rest_not_used:
		_mark_rest_not_used(row["name"], loader)
	doc = frappe.get_doc(CAMPAIGN, row["name"])
	stamp = campaigns.now()
	doc.set("closed", 1)
	doc.set("closed_on", stamp)
	doc.set("closed_by", loader.me if loader.me and frappe.db.exists("Studio Person", loader.me) else None)
	doc.set("last_activity", stamp)
	doc.save(ignore_permissions=True)
	return _wire_of(row["name"], loader)


def reopen(campaign_id) -> dict:
	if blank(campaign_id):
		raise StudioValidationError("campaign_id is needed.", field="campaign_id")
	loader = Loader()
	row = _row_of(str(campaign_id).strip())
	if not row.get("closed"):
		raise StudioAlreadyDoneError(current=_wire_of(row["name"], loader))
	doc = frappe.get_doc(CAMPAIGN, row["name"])
	doc.set("closed", 0)
	doc.set("closed_on", None)
	doc.set("closed_by", None)
	doc.set("last_activity", campaigns.now())
	doc.save(ignore_permissions=True)
	return _wire_of(row["name"], loader)
