"""The paid cycle (API_CONTRACT 1.15): Ali's call on a ready creative, the results on the creative, link health and
what is winning.

    make or remake -> ready for paid -> Ali's call (take, refuse, ask for an edit) -> is it in paid -> how it did
    -> what to make next

* ``decide`` (``paid.creative_decide``): take, refuse or ask for an edit on a piece that is in For ads. The call is stored on
  the piece (``ad_decision`` and its reason, who, when), so the piece's own history keeps every earlier call.
* ``results_for`` (``paid_result`` on a piece): what every Meta ad linked to the piece did, with a verdict read from the
  live rule table (``rules.py`` keys ``winner_min_purchases``, ``winner_max_cpp``, ``again_max_cpp``,
  ``one_more_max_spend``). Purchases and cost per purchase decide; hold, watch time and CTR are not in it.
* ``link_health`` (``results.link_health``): how many of the ads that ran carry a piece, and the names of those that do not.
* ``winning`` (``results.winning``): the pieces grouped by angle, hook, format, flavour, persona or origin over the last
  30, 60 or 90 days, cheapest cost per purchase first.

The link from an ad to its piece is the stored ``Social Ad.studio_piece`` (the piece id found in the ad name by the ads
match job and the Meta sync; the other routes of ``paid.results`` write into the same field). The numbers come from the
Meta sync tables (``Social Ad``, ``Social Ad Daily``) and are summed here, never stored. Every read here is flat: a fixed
handful of queries whatever the number of pieces or ads.
"""

from __future__ import annotations

from datetime import date, timedelta

import frappe

from jarz_social.services.studio import actor, derived, paid, words
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.errors import (
	StudioNotForAdsError,
	StudioNotFoundError,
	StudioReasonRequiredError,
	StudioValidationError,
)
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.rules import get_rule, today_cairo

PIECE = "Studio Piece"
SOCIAL_AD = "Social Ad"
DAILY = "Social Ad Daily"
DECISION = "Studio Decision"

WEEK_DAYS = 7  # "in ads now": a linked ad spent in the last 7 days (the same line as ``pieces.paid_view``)
MIN_REASON = 5
LINK_DAYS = 60  # link_health looks at the ads that spent in this many days
UNLINKED_CAP = 200  # names listed; ``ads_total - ads_linked`` is always the full number
TOP = 3  # thumbnails a winning group shows

DECISIONS = {"take": "taken", "refuse": "refused", "ask_edit": "edit_asked"}
READY_STAGES = ("Approved", "Scheduled", "Posted", "Read")  # ``paid_view.READY_STAGES``: a creative that is approved or later
PAID_FORMATS = ("reel", "trial", "static", "carousel")
VERDICTS = ("winner", "one_more", "off", "too_early")
RULE_KEYS = ("winner_min_purchases", "winner_max_cpp", "again_max_cpp", "one_more_max_spend")
BY = ("angle", "hook", "format", "flavour", "persona", "origin")
DAYS = (30, 60, 90)
DEFAULT_DAYS = 60
ORIGINS = ("new", "variation", "remake")

# The labels a piece can carry (``angle`` and ``hook``), from the content-creator rulebook (``references/hooks.md``: the 12 hook
# types) and the ad-creative skill (the hook angles of the four families and the five moments).
HOOK_TYPES = (
	"The question they already have", "The moment they recognise", "Sound first", "The visual interrupt",
	"The customer's own words", "The bold statement", "The curiosity gap", "The flipped assumption", "The number",
	"The reveal", "This-or-that", "The founder's opener",
)  # fmt: skip
ANGLES = (
	"The cost decision", "The refusal", "The standard", "The format comparison", "The last-minute host",
	"The group at the office", "The occasion gift", "The solo reward", "The freezer backup", "The customer's words",
	"The seasonal moment",
)  # fmt: skip

AD_FIELDS = ["name", "ad_name", "studio_piece", "first_spend_date", "last_spend_date", "spend", "purchases", "purchase_value"]
DAILY_FIELDS = ["social_ad", "date", "spend", "purchases", "purchase_value"]


# ====================================================================================== pure rules
def _egp(value) -> str:
	return f"{int(round(value)):,}"


def rules_on(on=None) -> dict:
	"""The four rule numbers the verdict reads, on a day (the live rule table; nothing is hard-coded)."""
	return {k: float(get_rule(k, on)) for k in RULE_KEYS}


def verdict_of(spend: float, purchases: float, rules: dict) -> tuple[str, str]:
	"""``(verdict, line)`` for the totals of a creative.

	* ``winner``: at least ``winner_min_purchases`` purchases at ``winner_max_cpp`` or less (the day-7 winner line).
	* ``too_early``: not a winner and under ``one_more_max_spend`` spent: not tested yet.
	* ``one_more``: tested, at least one purchase at ``again_max_cpp`` or less (the one-more-round line).
	* ``off``: tested and above that line, or with no purchase.
	Edges follow paid-rules.md: "at least" and "or less" include the number."""
	spend, buys = float(spend or 0), float(purchases or 0)
	cpa = spend / buys if buys > 0 else None
	if cpa is not None and buys >= rules["winner_min_purchases"] and cpa <= rules["winner_max_cpp"]:
		return "winner", words.line("paid.cycle.winner", buys=int(rules["winner_min_purchases"]), cpp=_egp(rules["winner_max_cpp"]))
	if spend < rules["one_more_max_spend"]:
		return "too_early", words.line("paid.cycle.too_early", x=_egp(rules["one_more_max_spend"]))
	if cpa is not None and cpa <= rules["again_max_cpp"]:
		return "one_more", words.line("paid.cycle.one_more", cpp=_egp(rules["again_max_cpp"]))
	return "off", words.line("paid.cycle.off", cpp=_egp(rules["again_max_cpp"]))


def cost_per_purchase(spend, purchases) -> int | None:
	purchases = float(purchases or 0)
	return int(round(float(spend or 0) / purchases)) if purchases > 0 else None


def result_wire(acc: dict | None, rules: dict) -> dict | None:
	"""``PaidResult`` from one piece's totals (``ad_totals``); None while no linked ad ever spent."""
	if not acc or float(acc.get("spend") or 0) <= 0:
		return None
	verdict, line = verdict_of(acc["spend"], acc["purchases"], rules)
	return {
		"ads_count": int(acc["ads"]),
		"spend": int(round(acc["spend"])),
		"purchases": int(round(acc["purchases"])),
		"cost_per_purchase": cost_per_purchase(acc["spend"], acc["purchases"]),
		"first_ran": acc["first"].isoformat() if acc.get("first") else None,
		"last_ran": acc["last"].isoformat() if acc.get("last") else None,
		"in_ads_now": float(acc.get("week_spend") or 0) > 0,
		"verdict": verdict,
		"verdict_line": line,
	}


# ====================================================================================== the numbers
def _blank() -> dict:
	return {"ads": 0, "spend": 0.0, "purchases": 0.0, "value": 0.0, "first": None, "last": None, "week_spend": 0.0}


def ad_totals(piece_names=None, since: date | None = None, today: date | None = None) -> dict[str, dict]:
	"""``{piece: {"ads", "spend", "purchases", "value", "first", "last", "week_spend"}}`` over the Meta ads linked to a piece.

	``piece_names``: only these pieces (None: every piece with a linked ad). ``since``: only the days from then on (None: every
	day the Meta sync holds). ``ads`` counts the linked ads that spent in the window; ``first`` and ``last`` are the first and
	last day with spend; ``week_spend`` is the spend of the last 7 days (an ad is "in ads now" when it is above zero). An ad with
	no daily row at all falls back to its lifetime totals, as ``paid.results`` does. A piece whose ads never spent is not in it."""
	today = today or today_cairo()
	filters = {"studio_piece": ["in", sorted(piece_names)]} if piece_names is not None else {"studio_piece": ["is", "set"]}
	if piece_names is not None and not piece_names:
		return {}
	ads = get_all(SOCIAL_AD, filters=filters, fields=AD_FIELDS)
	if not ads:
		return {}
	week_start = today - timedelta(days=WEEK_DAYS - 1)
	day_filter = {"social_ad": ["in", [a["name"] for a in ads]]}
	if since is not None:
		day_filter["date"] = [">=", since]
	per_ad: dict[str, dict] = {}
	for r in get_all(DAILY, filters=day_filter, fields=DAILY_FIELDS):
		day = to_date(r.get("date"))
		if day is None:
			continue
		e = per_ad.setdefault(r["social_ad"], {"spend": 0.0, "purchases": 0.0, "value": 0.0, "first": None, "last": None, "week": 0.0})
		spend = float(r.get("spend") or 0)
		e["spend"] += spend
		e["purchases"] += float(r.get("purchases") or 0)
		e["value"] += float(r.get("purchase_value") or 0)
		if spend > 0:
			e["first"] = day if e["first"] is None or day < e["first"] else e["first"]
			e["last"] = day if e["last"] is None or day > e["last"] else e["last"]
		if day >= week_start:
			e["week"] += spend
	out: dict[str, dict] = {}
	for ad in ads:
		e = per_ad.get(ad["name"])
		if e is None:  # no daily row in the window: the lifetime totals, only when the ad spent inside the window
			last = to_date(ad.get("last_spend_date"))
			if float(ad.get("spend") or 0) <= 0 or (since is not None and (last is None or last < since)):
				continue
			e = {
				"spend": float(ad.get("spend") or 0), "purchases": float(ad.get("purchases") or 0),
				"value": float(ad.get("purchase_value") or 0), "first": to_date(ad.get("first_spend_date")), "last": last,
				"week": float(ad.get("spend") or 0) if last and last >= week_start else 0.0,
			}  # fmt: skip
		if e["spend"] <= 0:
			continue
		acc = out.setdefault(ad["studio_piece"], _blank())
		acc["ads"] += 1
		acc["spend"] += e["spend"]
		acc["purchases"] += e["purchases"]
		acc["value"] += e["value"]
		acc["week_spend"] += e["week"]
		if e["first"] and (acc["first"] is None or e["first"] < acc["first"]):
			acc["first"] = e["first"]
		if e["last"] and (acc["last"] is None or e["last"] > acc["last"]):
			acc["last"] = e["last"]
	return out


def results_for(piece_names) -> dict[str, dict | None]:
	"""``{piece: PaidResult | None}`` for the given pieces (None = never ran). Three reads, whatever the number of pieces."""
	names = sorted({n for n in piece_names if n})
	if not names:
		return {}
	rule_service.preload()
	today = today_cairo()
	rules = rules_on(today)
	totals = ad_totals(names, None, today)
	return {n: result_wire(totals.get(n), rules) for n in names}


# ====================================================================================== link health
def link_health(days=None) -> dict:
	"""``{ads_total, ads_linked, unlinked}``: the Meta ads that spent in the last ``days`` (60) and how many carry a piece.

	``unlinked`` lists the ad names that miss a piece id in their name (the ads match job could not find one), biggest spend
	first, at most 200; ``ads_total - ads_linked`` is the full number."""
	n = LINK_DAYS if blank(days) else days
	if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= 365:
		raise StudioValidationError("days must be a whole number from 1 to 365.", field="days")
	today = today_cairo()
	since = today - timedelta(days=n)
	spent: dict[str, float] = {}
	for r in get_all(DAILY, filters={"date": [">=", since], "spend": [">", 0]}, fields=["social_ad", "spend"]):
		if r.get("social_ad"):
			spent[r["social_ad"]] = spent.get(r["social_ad"], 0.0) + float(r.get("spend") or 0)
	if not spent:
		return {"ads_total": 0, "ads_linked": 0, "unlinked": []}
	rows = get_all(SOCIAL_AD, filters={"name": ["in", sorted(spent)]}, fields=["name", "ad_name", "studio_piece"])
	linked = [r for r in rows if not blank(r.get("studio_piece"))]
	missing = sorted((r for r in rows if blank(r.get("studio_piece"))), key=lambda r: (-spent.get(r["name"], 0.0), str(r.get("ad_name") or r["name"])))
	return {
		"ads_total": len(rows),
		"ads_linked": len(linked),
		"unlinked": [str(r.get("ad_name") or r["name"]) for r in missing[:UNLINKED_CAP]],
	}


# ====================================================================================== what is winning
def _choice(value, allowed, field, default=None):
	if blank(value):
		return default
	if value not in allowed:
		raise StudioValidationError(f"{field} must be one of: " + ", ".join(str(a) for a in allowed) + ".", field=field)
	return value


def _flavour_groups(names) -> dict[str, list[tuple[str, str]]]:
	"""``{piece: [(flavour_id, flavour_name)]}`` for the pieces."""
	if not names:
		return {}
	links = get_all("Studio Piece Flavour", filters={"parent": ["in", sorted(names)]}, fields=["parent", "flavour"], parent_doctype=PIECE)
	if not links:
		return {}
	flavours = {
		f["name"]: f
		for f in get_all("Studio Flavour", filters={"name": ["in", sorted({ln["flavour"] for ln in links})]}, fields=["name", "flavour_id", "flavour_name"])
	}
	out: dict[str, list[tuple[str, str]]] = {}
	for ln in links:
		f = flavours.get(ln["flavour"])
		if f:
			out.setdefault(ln["parent"], []).append((f.get("flavour_id") or f["name"], f.get("flavour_name") or f["name"]))
	return out


def group_keys(piece: dict, by: str, flavours: dict) -> list[tuple[str, str]]:
	"""The ``(key, label)`` groups one piece belongs to; a piece with no value is in ``none``."""
	none = [("none", str(words.line("winning.none")))]
	if by == "flavour":
		return flavours.get(piece["name"]) or none
	if by == "origin":
		value = piece.get("origin") or "new"
		labels = {
			"new": words.line("winning.origin.new"),
			"variation": words.line("winning.origin.variation"),
			"remake": words.line("winning.origin.remake"),
		}
		return [(value, str(labels.get(value, value)))]
	value = piece.get(by)
	if blank(value):
		return none
	if by == "format":
		from jarz_social.services.studio import results

		return [(str(value), results.FORMAT_LABELS.get(value, value))]
	return [(str(value), str(value))]


def winning(days=None, by=None) -> dict:
	"""``{days, by, since, until, groups}``: the groups with ad spend in the window, cheapest cost per purchase first.

	A group holds ``pieces`` (with spend in the window), ``spend``, ``purchases``, ``cost_per_purchase``, ``winners`` (pieces whose
	numbers of the window pass the winner rule) and ``top_pieces``: up to 3 pieces with purchases, cheapest first."""
	n = _choice(days, DAYS, "days", DEFAULT_DAYS)
	by = _choice(by, BY, "by", "angle")
	rule_service.preload()
	today = today_cairo()
	since = today - timedelta(days=int(n))
	rules = rules_on(today)
	totals = {p: a for p, a in ad_totals(None, since, today).items() if a["spend"] > 0}
	rows = {r["name"]: r for r in get_all(PIECE, filters={"name": ["in", sorted(totals)]}, fields=["name", "title", "format", "persona", "origin", "angle", "hook"])} if totals else {}
	flavours = _flavour_groups(list(rows)) if by == "flavour" else {}
	groups: dict[str, dict] = {}
	for name, acc in totals.items():
		piece = rows.get(name)
		if piece is None:
			continue
		verdict, _line = verdict_of(acc["spend"], acc["purchases"], rules)
		for key, label in group_keys(piece, by, flavours):
			g = groups.setdefault(key, {"key": key, "label": label, "pieces": 0, "spend": 0.0, "purchases": 0.0, "winners": 0, "members": []})
			g["pieces"] += 1
			g["spend"] += acc["spend"]
			g["purchases"] += acc["purchases"]
			g["winners"] += 1 if verdict == "winner" else 0
			g["members"].append((name, acc))
	ordered = sorted(
		groups.values(),
		key=lambda g: (cost_per_purchase(g["spend"], g["purchases"]) is None, cost_per_purchase(g["spend"], g["purchases"]) or 0, -g["spend"], g["key"]),
	)
	tops = {}
	for g in ordered:
		picked = sorted(
			((n, a) for n, a in g["members"] if a["purchases"] > 0),
			key=lambda t: (t[1]["spend"] / t[1]["purchases"], -t[1]["purchases"], t[0]),
		)[:TOP]
		tops[g["key"]] = picked
	thumbs = _thumbs(sorted({n for picked in tops.values() for n, _a in picked}))
	out = []
	for g in ordered:
		out.append(
			{
				"key": g["key"],
				"label": g["label"],
				"pieces": g["pieces"],
				"spend": int(round(g["spend"])),
				"purchases": int(round(g["purchases"])),
				"cost_per_purchase": cost_per_purchase(g["spend"], g["purchases"]),
				"winners": g["winners"],
				"top_pieces": [
					{
						"piece_id": n,
						"title": (rows.get(n) or {}).get("title") or n,
						"thumb": thumbs.get(n),
						"cost_per_purchase": cost_per_purchase(a["spend"], a["purchases"]),
					}
					for n, a in tops[g["key"]]
				],
			}
		)
	return {"days": int(n), "by": by, "since": since.isoformat(), "until": today.isoformat(), "groups": out}


def _thumbs(names) -> dict[str, str | None]:
	"""``{piece: picture url}`` of the current version of each piece (one flat read)."""
	if not names:
		return {}
	from jarz_social.services.studio.wire import piece as piece_wire

	loader = Loader(memo=True)
	rows = get_all(PIECE, filters={"name": ["in", list(names)]}, fields=piece_wire.PIECE_FIELDS)
	out = {}
	for s in loader.piece_summaries(rows):
		pic = s.get("picture") or {}
		out[s["id"]] = pic.get("thumb_url") or pic.get("poster_url")
	return out


# ====================================================================================== Ali's call
def is_for_ads(piece: dict) -> bool:
	"""True when the piece is in For ads: approved or later, its use includes paid, a creative format (no story), not archived and
	not Rejected (a Rejected piece is stage Rejected, so the stage test covers it)."""
	return bool(
		piece.get("stage") in READY_STAGES
		and "paid" in str(piece.get("use") or "").lower()
		and piece.get("format") in PAID_FORMATS
		and not piece.get("archived")
	)


def _reason(value) -> str | None:
	return (str(value).strip() or None) if value is not None else None


def decide(piece_id, decision, reason=None) -> dict:
	"""``paid.creative_decide``: ``take``, ``refuse`` or ``ask_edit`` on a piece in For ads. Returns the fresh ``Piece``.

	* ``take``: the piece's current version joins the paid queue (every format), ``ad_decision = taken``.
	* ``refuse``: ``ad_decision = refused`` with the reason, who and when; the piece leaves For ads (its use and stage are
	  unchanged) and the founder gets one Decisions line, unless he made the call himself.
	* ``ask_edit``: the current version is sent back with the reason as the fix note; the piece goes to To edit and waits on
	  its maker, leaving For ads until a new version is approved (``close_edit_request``).
	A new call replaces the old one; the earlier ones stay in the piece's history (the tracked field changes)."""
	from jarz_social.services.studio import approval, lifecycle, paid_api, pieces_api

	if blank(piece_id):
		raise StudioValidationError("Say which piece.", field="piece_id")
	kind = DECISIONS.get(str(decision or "").strip())
	if kind is None:
		raise StudioValidationError("decision must be take, refuse or ask_edit.", field="decision")
	rows = get_all(PIECE, filters={"name": piece_id}, fields=["name", "title", "stage", "use", "format", "archived", "current_version"])
	if not rows:
		raise StudioNotFoundError()
	piece = rows[0]
	if not is_for_ads(piece):
		raise StudioNotForAdsError(
			"This piece is not in For ads: it must be approved, its use must include paid, and it must not be rejected or archived."
		)
	note = _reason(reason)
	if kind != "taken" and (note is None or len(note) < MIN_REASON):
		raise StudioReasonRequiredError(f"Say why, in at least {MIN_REASON} characters.")
	version = piece.get("current_version")
	loader = Loader()
	if kind == "taken":
		if not version:
			raise StudioNotForAdsError("This piece has no current version to take into ads.")
		paid_api.queue_add(version, note, any_format=True)
	elif kind == "edit_asked":
		if not version:
			raise StudioNotForAdsError("This piece has no current version to send back.")
		approval.fix(version, loader.actor, note, ask_ads=True)
	values = {
		"ad_decision": kind,
		"ad_decision_reason": note,
		"ad_decision_by": loader.me,
		"ad_decision_at": frappe.utils.now_datetime(),
		"ad_decision_version": version,
	}
	lifecycle._write_piece(piece_id, values)
	if kind == "refused":
		_tell_founder(piece, note, loader)
	return pieces_api.piece_full(piece_id, Loader())


def _tell_founder(piece: dict, reason: str, loader: Loader) -> None:
	"""One Decisions line for the founder: "<who> refused <title>: <reason>" (info only: he answers "Got it" to dismiss it)."""
	from jarz_social.services.studio import decisions

	if actor.is_founder(loader.roles):
		return  # he made the call himself
	me = loader.people.key(loader.me) if loader.me else None
	who = (me or {}).get("full_name") or frappe.session.user
	title = piece.get("title") or piece["name"]
	at = frappe.utils.now_datetime()
	doc = frappe.get_doc(
		{
			"doctype": DECISION,
			"dedupe_key": f"ad-refused:{piece['name']}:{at.isoformat()}",
			"question": str(words.line("paid.refused_line", name=who, title=title, reason=reason))[:500],
			"context": str(words.line("paid.refused_context", title=title, piece=piece["name"])),
			"answer_kind": "Option",
			"status": "Open",
			"raised_by": "claude",
			"waiting_since": at,
			"options": [
				{"label": str(words.line("paid.refused_got_it")), "recommended": 1},
				{"label": str(words.line("paid.refused_talk"))},
			],
		}
	)
	doc.insert(ignore_permissions=True)
	decisions.on_created(doc)


def close_edit_request(piece_name: str, approved_version: str) -> bool:
	"""A new approved version returns the piece to Ready: the edit request is closed (the call is cleared, its history stays in the
	piece's tracked changes). Approving the same version the request was made on does not close it. True when it closed."""
	from jarz_social.services.studio import lifecycle

	row = frappe.db.get_value(PIECE, piece_name, ["ad_decision", "ad_decision_version"], as_dict=True)
	if not row or row.get("ad_decision") != "edit_asked" or row.get("ad_decision_version") == approved_version:
		return False
	lifecycle._write_piece(
		piece_name,
		{"ad_decision": None, "ad_decision_reason": None, "ad_decision_by": None, "ad_decision_at": None, "ad_decision_version": None},
	)
	return True


# ====================================================================================== labels
def label_errors(angle=None, hook=None) -> list[str]:
	"""Refusals for a piece's ``angle`` and ``hook`` labels: each is blank or one of the lists above."""
	out = []
	if not blank(angle) and angle not in ANGLES:
		out.append("angle must be one of: " + ", ".join(ANGLES) + ".")
	if not blank(hook) and hook not in HOOK_TYPES:
		out.append("hook must be one of: " + ", ".join(HOOK_TYPES) + ".")
	return out
