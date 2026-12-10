"""``paid.results`` (API_CONTRACT 3.12, contract 1.9): what ran in paid and what it did, read-only.

The ads come from the Meta sync (``Social Ad``, one row per ad, and ``Social Ad Daily``, one row per ad per day), not
from the plan (``Studio Round`` / ``Studio Ad``). Period figures are summed from the daily rows; an ad with no daily
row at all falls back to its lifetime totals and says so (``from_lifetime``).

Creative of an ad (``PaidCreative``): the Studio piece it is, found through, in this order, the piece stored on the ad
(``Social Ad.studio_piece``, kept by the ads match job and the 2026-12 map patch; ``matched_by`` is how it was found:
``map``, ``name``, ``creative``, ``post`` or ``plan``), the Social Post link (``social_post.studio_piece``), the plan (a
``Studio Ad`` whose ``social_ad`` is this ad) and the same Instagram media on a Social Post (``instagram_media_id`` =
``ig_media_id``); then the piece's picture, else the Meta thumbnail.

An ad with no piece but a Library file (``Social Ad.studio_asset``) gets ``asset`` (id, title, kind, picture) and
``matched_by`` ``asset``; the picture order is the piece version, the file's picture (``thumb_source`` ``asset``), then
the Meta thumbnail.

Outcome: Scaled when the same creative also has an ad in the WIN campaign (same piece, same Social Post, or the same
ad name, which is what Meta keeps when an ad is copied into WIN); else Stopped; else No purchases yet; else Running.
Each call reads a fixed handful of tables: no query per ad.
"""

from __future__ import annotations

from datetime import date, timedelta

import frappe

from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.rules import get_rule, today_cairo
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import version as version_wire

SOCIAL_AD = "Social Ad"
DAILY = "Social Ad Daily"
POST = "Social Post"
STUDIO_AD = "Studio Ad"
PIECE = "Studio Piece"
VERSION = "Studio Version"
ASSET = "Studio Asset"
ASSET_FIELDS = ["title", "kind", "media"]

DEFAULT_SINCE = date(2026, 11, 1)
WEEK_DAYS = 7
RUNNING_STATUSES = ("ACTIVE", "WITH_ISSUES", "IN_PROCESS", "PENDING_REVIEW")
NO_CAMPAIGN = "No campaign"
STORED_HOW = {"Map": "map", "Name": "name", "Creative": "creative", "Post": "post", "Studio Ad": "plan"}  # Social Ad.piece_match -> matched_by

AD_FIELDS = [
	"name", "ad_name", "effective_status", "status", "social_post", "instagram_media_id", "first_spend_date",
	"last_spend_date", "campaign_name", "campaign_status", "creative_type", "thumbnail_url", "spend", "purchases",
	"purchase_value", "hook_rate", "hold_rate", "studio_piece", "piece_match", "studio_asset",
]  # fmt: skip
DAILY_FIELDS = ["social_ad", "date", "spend", "impressions", "video_plays_3s", "thruplays", "purchases", "purchase_value"]
SUMS = ("spend", "impressions", "plays", "thru", "purchases", "value")


# ====================================================================================== pure helpers
def campaign_kind(name) -> str:
	"""winners = the WIN campaign, test = a TEST / Test Round campaign, other = the rest."""
	n = (name or "").strip().lower()
	if n.startswith("win"):
		return "winners"
	if "test" in n:
		return "test"
	return "other"


def is_running(effective_status) -> bool:
	return (effective_status or "").upper() in RUNNING_STATUSES


def creative_key_set(ad_name, post, piece, asset=None) -> set[str]:
	"""Everything that says two ads carry the same creative."""
	keys = set()
	if piece:
		keys.add(f"piece:{piece}")
	if asset:
		keys.add(f"asset:{asset}")
	if post:
		keys.add(f"post:{post}")
	name = (ad_name or "").strip().lower()
	if name:
		keys.add(f"name:{name}")
	return keys


def outcome_of(scaled: bool, running: bool, purchases: int) -> str:
	if scaled:
		return "scaled"
	if not running:
		return "stopped"
	return "running" if purchases > 0 else "no_purchases"


def line_of(cpa, winner_line) -> str | None:
	if cpa is None or winner_line is None:
		return None
	return "within" if cpa <= winner_line else "above"


def figures(spend, purchases, value) -> dict:
	spend, purchases, value = float(spend or 0), int(round(float(purchases or 0))), float(value or 0)
	return {
		"spend": int(round(spend)),
		"purchases": purchases,
		"purchase_value": int(round(value)),
		"cpa": int(round(spend / purchases)) if purchases > 0 else None,
		"roas": round(value / spend, 2) if spend > 0 else None,
	}


def _blank_sums() -> dict:
	return dict.fromkeys(SUMS, 0.0)


def _add(into: dict, d: dict) -> None:
	into["spend"] += float(d.get("spend") or 0)
	into["impressions"] += float(d.get("impressions") or 0)
	into["plays"] += float(d.get("video_plays_3s") or 0)
	into["thru"] += float(d.get("thruplays") or 0)
	into["purchases"] += float(d.get("purchases") or 0)
	into["value"] += float(d.get("purchase_value") or 0)


def _pct(num, den):
	return round(num / den * 100, 1) if den and num is not None and den > 0 and num >= 0 else None


def _iso(d):
	return d.isoformat() if d else None


# ====================================================================================== loading
def _daily_by_ad(lo: date, hi: date, since: date, week_start: date):
	"""Per ad: period sums, week sums, first and last day with spend in the period, the newest day with a row."""
	rows = get_all(DAILY, filters={"date": ["between", [lo, hi]]}, fields=DAILY_FIELDS)
	out, newest = {}, None
	for r in rows:
		day = to_date(r.get("date"))
		ad = r.get("social_ad")
		if not ad or day is None:
			continue
		e = out.setdefault(ad, {"period": _blank_sums(), "week": _blank_sums(), "first": None, "last": None})
		newest = day if newest is None or day > newest else newest
		if day >= since:
			_add(e["period"], r)
			if float(r.get("spend") or 0) > 0:
				e["first"] = day if e["first"] is None or day < e["first"] else e["first"]
				e["last"] = day if e["last"] is None or day > e["last"] else e["last"]
		if day >= week_start:
			_add(e["week"], r)
	return out, newest


def _lifetime_only(loader: Loader, since: date, have_daily: set) -> dict:
	"""Ads that spent since ``since`` but have no daily row at all: ``{name: Social Ad row}``."""
	cands = get_all(SOCIAL_AD, filters={"last_spend_date": [">=", since], "spend": [">", 0]}, fields=AD_FIELDS)
	cands = [c for c in cands if c["name"] not in have_daily]
	if not cands:
		return {}
	names = [c["name"] for c in cands]
	seen = {r["social_ad"] for r in get_all(DAILY, filters={"social_ad": ["in", names]}, fields=["social_ad"])}
	return {c["name"]: c for c in cands if c["name"] not in seen}


class _Creatives:
	"""Studio piece, version and picture of a set of Social Ad rows, each table read once."""

	def __init__(self, loader: Loader, rows: list[dict]):
		self.loader = loader
		names = [r["name"] for r in rows]
		posts = loader.bulk(POST, [r.get("social_post") for r in rows], ["studio_piece", "studio_version", "ig_media_id"])
		plan = {}
		planned = get_all(STUDIO_AD, filters={"social_ad": ["in", names], "archived": 0}, fields=["name", "social_ad", "piece", "version"]) if names else []
		for p in planned:
			plan.setdefault(p["social_ad"], p)
		by_ig = {}
		need_ig = [r["instagram_media_id"] for r in rows if not blank(r.get("instagram_media_id"))]
		if need_ig:
			for p in get_all(POST, filters={"ig_media_id": ["in", sorted(set(need_ig))]}, fields=["name", "studio_piece", "studio_version", "ig_media_id"]):
				if p.get("studio_piece"):
					by_ig.setdefault(p["ig_media_id"], p)
		picks = {}
		for r in rows:
			post = posts.get(r.get("social_post")) or {}
			pa = plan.get(r["name"]) or {}
			ig = by_ig.get(r.get("instagram_media_id")) or {}
			stored = r.get("studio_piece")
			planned_v = pa.get("version") if pa.get("piece") == stored else None
			posted_v = post.get("studio_version") if post.get("studio_piece") == stored else None
			picks[r["name"]] = (
				(STORED_HOW.get(r.get("piece_match"), "map"), stored, posted_v or planned_v),
				("post", post.get("studio_piece"), post.get("studio_version")),
				("plan", pa.get("piece"), pa.get("version")),
				("media", ig.get("studio_piece"), ig.get("studio_version")),
			)
		self.versions = loader.bulk(VERSION, [v for ps in picks.values() for _m, _p, v in ps], version_wire.VERSION_FIELDS)
		self.match = {}
		for n, ps in picks.items():
			self.match[n] = ("none", None, None)
			for how, piece, version in ps:
				piece = piece or (self.versions.get(version) or {}).get("piece")
				if piece:
					self.match[n] = (how, piece, version)
					break
		self.pieces = loader.bulk(PIECE, [m[1] for m in self.match.values()], piece_wire.PIECE_FIELDS)
		ran = {}
		for n, (_how, piece, version) in self.match.items():
			row = self.pieces.get(piece)
			if row is None:
				continue
			ran[n] = version if version in self.versions else row.get("current_version")
		more = loader.bulk(VERSION, list(ran.values()), version_wire.VERSION_FIELDS)
		self.versions.update(more)
		self.ran = ran
		shown = [self.versions[v] for v in dict.fromkeys(ran.values()) if v in self.versions]
		self.thumbs = loader.thumbs(shown) if shown else {}
		# the Library file of an ad that has no piece (Social Ad.studio_asset): its row and its picture
		wanted = {r["name"]: r["studio_asset"] for r in rows if r.get("studio_asset") and self.pieces.get(self.match[r["name"]][1]) is None}
		self.asset_of = wanted
		self.assets = loader.bulk(ASSET, list(wanted.values()), ASSET_FIELDS) if wanted else {}
		self.asset_media = loader.media([a.get("media") for a in self.assets.values()]) if self.assets else {}

	def piece_of(self, ad_name):
		piece = self.match.get(ad_name, ("none", None, None))[1]
		return piece if piece in self.pieces else None

	def asset_id_of(self, ad_name):
		asset = self.asset_of.get(ad_name)
		return asset if asset in self.assets else None

	def creative(self, row) -> dict:
		how, piece, _v = self.match.get(row["name"], ("none", None, None))
		prow = self.pieces.get(piece)
		arow = None if prow is not None else self.assets.get(self.asset_of.get(row["name"]))
		thumb_url = None
		if prow is not None:
			media = self.thumbs.get(self.ran.get(row["name"])) or {}
			thumb_url = media.get("thumb_url") or media.get("poster_url")
		asset_thumb = None
		if arow is not None:
			media = self.asset_media.get(arow.get("media")) or {}
			asset_thumb = media.get("thumb_url") or media.get("poster_url")
		if prow is not None and thumb_url:
			source = "studio"
		elif arow is not None and asset_thumb:
			thumb_url, source = asset_thumb, "asset"
		elif not blank(row.get("thumbnail_url")):
			thumb_url, source = row["thumbnail_url"], "meta"
		else:
			thumb_url, source = None, "none"
		return {
			"piece": version_wire.piece_ref(prow) if prow is not None else None,
			"asset": {"id": arow["name"], "title": arow.get("title") or "", "kind": arow.get("kind"), "thumb_url": asset_thumb} if arow is not None else None,
			"matched_by": how if prow is not None else ("asset" if arow is not None else "none"),
			"thumb_url": thumb_url,
			"thumb_source": source,
		}


# ====================================================================================== the endpoint
def results(since=None, campaign=None) -> dict:
	rule_service.preload()
	loader = Loader(memo=True)
	today = today_cairo()
	since = to_date(since) or DEFAULT_SINCE
	week_start = today - timedelta(days=WEEK_DAYS - 1)
	lo = min(since, week_start)
	winner_line = _winner_line(today)

	daily, newest = _daily_by_ad(lo, today, since, week_start)
	life = _lifetime_only(loader, since, set(daily))
	rows = loader.bulk(SOCIAL_AD, [*daily, *life], AD_FIELDS)
	rows.update(life)
	if not blank(campaign):
		rows = {n: r for n, r in rows.items() if (r.get("campaign_name") or NO_CAMPAIGN) == campaign}

	win_rows = [r for r in get_all(SOCIAL_AD, filters={"campaign_name": ["like", "WIN%"]}, fields=AD_FIELDS) if campaign_kind(r.get("campaign_name")) == "winners"]
	creatives = _Creatives(loader, list({**{r["name"]: r for r in win_rows}, **rows}.values()))
	win_keys = set()
	for r in win_rows:
		win_keys |= creative_key_set(r.get("ad_name"), r.get("social_post"), creatives.piece_of(r["name"]), creatives.asset_id_of(r["name"]))

	by_campaign: dict[str, list] = {}
	total_p, total_w = _blank_sums(), _blank_sums()
	for name, r in rows.items():
		e = daily.get(name)
		if e is None:  # lifetime fallback: no daily row to split by day
			sums = _blank_sums()
			sums.update(spend=float(r.get("spend") or 0), purchases=float(r.get("purchases") or 0), value=float(r.get("purchase_value") or 0))
			e = {"period": sums, "week": _blank_sums(), "first": None, "last": None}
		for k in SUMS:
			total_w[k] += e["week"][k]
		if e["period"]["spend"] <= 0:
			continue
		for k in SUMS:
			total_p[k] += e["period"][k]
		by_campaign.setdefault(r.get("campaign_name") or NO_CAMPAIGN, []).append((r, e, name not in daily))

	campaigns = []
	for cname, items in by_campaign.items():
		ads = []
		for r, e, lifetime in items:
			p = e["period"]
			fig = figures(p["spend"], p["purchases"], p["value"])
			own = creative_key_set(r.get("ad_name"), r.get("social_post"), creatives.piece_of(r["name"]), creatives.asset_id_of(r["name"]))
			scaled = campaign_kind(cname) == "winners" or bool(own & win_keys)
			running = is_running(r.get("effective_status"))
			hook = _pct(p["plays"], p["impressions"]) if not lifetime else _life(r.get("hook_rate"))
			hold = _pct(p["thru"], p["plays"]) if not lifetime else _life(r.get("hold_rate"))
			ads.append(
				{
					"id": r["name"],
					"name": r.get("ad_name") or r["name"],
					"creative": creatives.creative(r),
					"creative_type": r.get("creative_type") or None,
					"run": "running" if running else "stopped",
					"outcome": outcome_of(scaled, running, fig["purchases"]),
					"first_spend": _iso(to_date(r.get("first_spend_date")) or e["first"]),
					"last_spend": _iso(to_date(r.get("last_spend_date")) or e["last"]),
					"figures": fig,
					"from_lifetime": lifetime,
					"hook3": hook,
					"hold": hold,
					"line": line_of(fig["cpa"], winner_line),
				}
			)
		ads.sort(key=lambda a: (-a["figures"]["spend"], a["name"]))
		spend = sum(float(i[1]["period"]["spend"]) for i in items)
		purchases = sum(float(i[1]["period"]["purchases"]) for i in items)
		value = sum(float(i[1]["period"]["value"]) for i in items)
		last = max((a["last_spend"] for a in ads if a["last_spend"]), default=None)
		status = {(i[0].get("campaign_status") or "").upper() for i in items} - {""}
		campaigns.append(
			{
				"name": cname,
				"kind": campaign_kind(cname),
				"run": ("running" if "ACTIVE" in status else "stopped") if status else ("running" if any(a["run"] == "running" for a in ads) else "stopped"),
				"last_spend": last,
				"figures": figures(spend, purchases, value),
				"ads": ads,
			}
		)
	campaigns.sort(key=lambda c: (c["last_spend"] or "", c["figures"]["spend"]), reverse=True)
	return {
		"since": since.isoformat(),
		"until": today.isoformat(),
		"data_until": _iso(newest),
		"week_start": week_start.isoformat(),
		"winner_line": winner_line,
		"totals": figures(total_p["spend"], total_p["purchases"], total_p["value"]),
		"week": figures(total_w["spend"], total_w["purchases"], total_w["value"]),
		"campaigns": campaigns,
	}


def _winner_line(today):
	try:
		return int(round(float(get_rule("winner_max_cpp", today))))
	except frappe.ValidationError:  # a missing rule only turns the within/above mark off
		return None


def _life(v):
	v = float(v or 0)
	return round(v, 1) if v > 0 else None
