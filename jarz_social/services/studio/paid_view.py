"""``pieces.paid_view`` (API_CONTRACT 1.13, F and L, read only): Paid mode, the creatives for ads in four groups.

Creatives only: reels, trial reels, statics and carousels (no stories, no tasks). A rejected, archived or parked piece
is never in it. Each piece lands in the FIRST group that fits:

1. ``in_ads``: a linked Social Ad (``Social Ad.studio_piece``, found the way ``paid.results`` finds it) spent in the last
   7 days; the item carries the 7-day figures (spend, purchases, cost per purchase) of all its ads.
2. ``ran_before``: a linked ad spent since 1 Nov (``since``) but none in the last 7 days; totals since then and the
   outcome (``scaled`` when the same creative also has an ad in the WIN campaign, else ``stopped``).
3. ``needs_fix``: the newest FINAL sell verdict of the current version is FIX.
4. ``ready``: Approved or later (Approved, Scheduled, Posted, Read), newest final verdict RUN, not already in ads.

Groups 3 and 4 hold pieces whose use includes paid ("Feed + paid", "Trial + paid", "Paid only"). A piece that ran in
paid is shown in groups 1 and 2 whatever its use says (it did run). The read count is flat: the same handful of
tables whatever the number of pieces or ads (no query per piece).
"""

from __future__ import annotations

from datetime import date, timedelta

from jarz_social.services.studio import derived, hide, paid_results, pieces_api, rejected
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.common import to_date
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.rules import today_cairo
from jarz_social.services.studio.wire import piece as piece_wire

READY_STAGES = ("Approved", "Scheduled", "Posted", "Read")
GROUPS = ("ready", "in_ads", "ran_before", "needs_fix")
CAP = 200  # rows each group lists; its count is always the full number


def uses_paid(use) -> bool:
	"""True when the piece's use says paid: Feed + paid, Trial + paid, Paid only."""
	return "paid" in (use or "").lower()


def classify(
	*, week_spend: float, period_spend: float, verdict: str | None, stage: str | None, paid_use: bool,
	ad_decision: str | None = None,
) -> str | None:
	"""The group of one piece, or None (it is in none). Pure: the first group that fits.

	Contract 1.15: a piece Ali refused or sent back for an edit is not For ads (``ready`` and ``needs_fix``); it is still
	shown in ``in_ads`` and ``ran_before`` when an ad of it spent."""
	if week_spend > 0:
		return "in_ads"
	if period_spend > 0:
		return "ran_before"
	if not paid_use or ad_decision in derived.OUT_OF_ADS:
		return None
	if verdict == "FIX":
		return "needs_fix"
	if verdict == "RUN" and stage in READY_STAGES:
		return "ready"
	return None


def _blank() -> dict:
	return {"ads": 0, "week": paid_results._blank_sums(), "period": paid_results._blank_sums(), "scaled": False, "last": None}


def ad_activity(loader: Loader, today) -> tuple[dict[str, dict], date, date]:
	"""``(per_piece, since, week_start)``: what the linked ads of each piece did, summed per piece (the same reads as
	``paid.results``). ``per_piece[piece]`` is ``{"ads", "week", "period", "scaled", "last"}`` (``week``: the last 7 days,
	``period``: since 1 Nov); a piece whose ads never spent is not in it. Shared by ``pieces.paid_view`` and the Library
	usage flags, so "in ads" means the same in both."""
	since = paid_results.DEFAULT_SINCE
	week_start = today - timedelta(days=paid_results.WEEK_DAYS - 1)
	lo = min(since, week_start)

	# ---- the ads and what each did (the same reads as paid.results), summed per piece
	daily, _newest = paid_results._daily_by_ad(lo, today, since, week_start)
	life = paid_results._lifetime_only(loader, since, set(daily))
	rows = loader.bulk(paid_results.SOCIAL_AD, [*daily, *life], paid_results.AD_FIELDS)
	rows.update(life)
	win_rows = [
		r for r in get_all(paid_results.SOCIAL_AD, filters={"campaign_name": ["like", "WIN%"]}, fields=paid_results.AD_FIELDS)
		if paid_results.campaign_kind(r.get("campaign_name")) == "winners"
	]
	creatives = paid_results._Creatives(loader, list({**{r["name"]: r for r in win_rows}, **rows}.values()))
	win_keys: set = set()
	for r in win_rows:
		win_keys |= paid_results.creative_key_set(
			r.get("ad_name"), r.get("social_post"), creatives.piece_of(r["name"]), creatives.asset_id_of(r["name"])
		)
	per_piece: dict[str, dict] = {}
	for name, r in rows.items():
		piece = creatives.piece_of(name)
		if not piece:
			continue
		e = daily.get(name)
		if e is None:  # lifetime fallback: no daily rows, so only the totals since 1 Nov
			sums = paid_results._blank_sums()
			sums.update(spend=float(r.get("spend") or 0), purchases=float(r.get("purchases") or 0), value=float(r.get("purchase_value") or 0))
			e = {"period": sums, "week": paid_results._blank_sums(), "first": None, "last": to_date(r.get("last_spend_date"))}
		acc = per_piece.setdefault(piece, _blank())
		if e["period"]["spend"] <= 0 and e["week"]["spend"] <= 0:
			continue
		acc["ads"] += 1
		for k in paid_results.SUMS:
			acc["week"][k] += e["week"][k]
			acc["period"][k] += e["period"][k]
		own = paid_results.creative_key_set(r.get("ad_name"), r.get("social_post"), piece, creatives.asset_id_of(name))
		acc["scaled"] = acc["scaled"] or paid_results.campaign_kind(r.get("campaign_name")) == "winners" or bool(own & win_keys)
		last = e.get("last") or to_date(r.get("last_spend_date"))
		if last and (acc["last"] is None or last > acc["last"]):
			acc["last"] = last
	return per_piece, since, week_start


def paid_view(exclude_format=None) -> dict:
	hidden = hide.parse(exclude_format)
	rule_service.preload()
	loader = Loader(memo=True)
	today = today_cairo()
	per_piece, since, week_start = ad_activity(loader, today)

	# ---- the candidate pieces: creatives that are not archived and not rejected, used for paid or linked to an ad
	pieces = get_all(
		pieces_api.PIECE,
		filters={"archived": ["!=", 1], "stage": ["!=", rejected.REJECTED], "format": ["in", list(pieces_api.PAID_FORMATS)]},
		fields=piece_wire.PIECE_FIELDS,
		order_by="modified desc",
	)
	pieces = [p for p in pieces if uses_paid(p.get("use")) or p["name"] in per_piece]
	pieces = hide.keep_pieces(pieces, hidden)
	facts = pieces_api.Derived(needs_verdict=False).facts(pieces)

	buckets: dict[str, list] = {g: [] for g in GROUPS}
	for p in pieces:
		acc = per_piece.get(p["name"]) or _blank()
		verdict = facts[p["name"]]["verdict"]
		if p.get("parked") and not (acc["week"]["spend"] > 0 or acc["period"]["spend"] > 0):
			continue
		group = classify(
			week_spend=acc["week"]["spend"], period_spend=acc["period"]["spend"], verdict=verdict,
			stage=p.get("stage"), paid_use=uses_paid(p.get("use")), ad_decision=p.get("ad_decision"),
		)
		if group:
			buckets[group].append((p, acc, verdict))

	buckets["in_ads"].sort(key=lambda t: -t[1]["week"]["spend"])
	buckets["ran_before"].sort(key=lambda t: -t[1]["period"]["spend"])
	shown = {g: items[:CAP] for g, items in buckets.items()}
	summaries = {
		w["id"]: w
		for w in loader.piece_summaries(
			list({p["name"]: p for items in shown.values() for p, _a, _v in items}.values()), with_paid=True
		)
	}

	def item(group, p, acc, verdict):
		sums = acc["week"] if group == "in_ads" else acc["period"] if group == "ran_before" else None
		return {
			"piece": summaries[p["name"]],
			"verdict": verdict,
			"ads": acc["ads"],
			"figures": paid_results.figures(sums["spend"], sums["purchases"], sums["value"]) if sums else None,
			"outcome": ("scaled" if acc["scaled"] else "stopped") if group == "ran_before" else None,
			"last_spend": acc["last"].isoformat() if acc["last"] and group in ("in_ads", "ran_before") else None,
		}

	out = {
		"since": since.isoformat(),
		"week_start": week_start.isoformat(),
		"until": today.isoformat(),
		"exclude_format": hidden,
	}
	for g in GROUPS:
		out[g] = {"count": len(buckets[g]), "items": [item(g, p, a, v) for p, a, v in shown[g]]}
	return out
