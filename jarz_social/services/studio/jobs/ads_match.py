"""Link each Studio Ad to the Meta ad it became (DATA_MODEL 8.2 ``ads.match``; the contract's ``Ad.social_ad_id``).

A Studio Ad is the plan side of an ad; its numbers are read from Social Ad Daily through ``Studio Ad.social_ad`` and
are never typed. Nothing set that link, so every ad's numbers read as empty. The old system matched by the ad's name or
its Meta ad id (``studio.py ad_known``); this job does the same after the daily Meta sync (06:15), by:

1. ``meta_ad_id``: the Studio Ad already holds the Meta id (``service.ad_plan_set``): link it to that Social Ad;
2. the ad name: the Studio Ad's name equals one Social Ad's name (case, spacing and edge blanks ignored) and no other
   unlinked Studio Ad has that name.

Several synced ads with the same name (a creative copied into more ad sets) are never guessed: the Studio Ad stays
unlinked, a warning goes to Today (``jobs-ads-match``) and the founder sets the Meta ad id in the plan. One Social Ad
belongs to one Studio Ad. A link that is already set is never changed; an archived Studio Ad is left alone. Writes only
the two fields ``social_ad`` and ``meta_ad_id`` (no controller, no notification), so it does not run in Shadow.

It also lists the Meta ads that run but are in no plan (``unplanned:{ad_id}``, see ``unplanned``): active, created within
the rule ``drift_days`` and with no Studio Ad by link, Meta id or name. The line goes to the founder and the lead and is
resolved on the next run once the ad is planned, linked, paused or older than the window.

The same job also keeps ``Social Ad.studio_piece`` (the Studio piece an ad is; ``piece_match`` says how it was found), see
``decide_pieces``. Only an empty link is filled, in this order: ``Studio Ad`` (the plan ad linked to this Meta ad), ``Name``
(the ad name starts with a piece's ``cx-NNN`` legacy id or ``PC-NNNNN`` name, whole token), ``Creative`` (the same Meta
creative, or the same Instagram or Facebook post, as an ad that already has a piece, when those ads agree) and ``Post``
(the ad boosts a Social Post that has a piece). A set link is never changed.

When no piece route finds anything, ``Social Ad.studio_asset`` (the Library file, ``Studio Asset``) is the fallback, see
``decide_assets``: the plan ad's ``legacy_media_id`` equal to a file's legacy id, then the same Meta creative or post as
an ad that already has a file. Never guessed from names.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import words
from jarz_social.services.studio.jobs import base

SRC = "jobs-ads-match"


PIECE_TOKEN = re.compile(r"^(cx-\d+|pc-\d+)(?![0-9a-z])", re.I)


def norm(name) -> str:
	return " ".join(str(name or "").split()).casefold()


def decide(studio_ads: Iterable[Mapping[str, Any]], social_ads: Iterable[Mapping[str, Any]]) -> dict:
	"""``{link: [{ad, social_ad, ad_id, how}], ambiguous: [{ad, ad_name, n}]}``.

	``studio_ads``: ``name, ad_name, meta_ad_id, social_ad, archived`` (all rows; linked ones reserve their Social Ad).
	``social_ads``: ``name, ad_id, ad_name``."""
	studio_ads = [dict(a) for a in studio_ads]
	social_ads = [dict(s) for s in social_ads]
	taken = {a["social_ad"] for a in studio_ads if a.get("social_ad")}
	free = [s for s in social_ads if s["name"] not in taken]
	todo = [a for a in studio_ads if not a.get("social_ad") and not a.get("archived")]
	by_id = {}
	for s in free:
		by_id.setdefault(str(s.get("ad_id") or s["name"]), s)
		by_id.setdefault(s["name"], s)
	out_link, ambiguous, used = [], [], set()
	left = []
	for a in sorted(todo, key=lambda r: r["name"]):
		mid = str(a.get("meta_ad_id") or "").strip()
		s = by_id.get(mid) if mid else None
		if s is not None and s["name"] not in used:
			used.add(s["name"])
			out_link.append({"ad": a["name"], "social_ad": s["name"], "ad_id": s.get("ad_id") or s["name"], "how": "meta_ad_id"})
		elif not mid:
			left.append(a)
	names: dict[str, list] = {}
	for a in left:
		if norm(a.get("ad_name")):
			names.setdefault(norm(a["ad_name"]), []).append(a)
	for key, group in names.items():
		cands = [s for s in free if norm(s.get("ad_name")) == key and s["name"] not in used]
		if not cands:
			continue
		if len(group) == 1 and len(cands) == 1:
			used.add(cands[0]["name"])
			out_link.append({"ad": group[0]["name"], "social_ad": cands[0]["name"], "ad_id": cands[0].get("ad_id") or cands[0]["name"], "how": "name"})
		else:
			for a in group:
				ambiguous.append({"ad": a["name"], "ad_name": a.get("ad_name"), "n": len(cands)})
	return {"link": out_link, "ambiguous": sorted(ambiguous, key=lambda r: r["ad"])}


def name_token(ad_name) -> str | None:
	"""The ``cx-NNN`` or ``PC-NNNNN`` an ad name starts with, lower case, or None (``cx-372-delivery`` is ``cx-372``, never
	``cx-3``; ``cx-3721`` is its own token)."""
	m = PIECE_TOKEN.match(str(ad_name or "").strip())
	return m.group(1).casefold() if m else None


def _tail(post_id) -> str:
	return str(post_id or "").split("_")[-1]


def decide_pieces(
	social_ads: Iterable[Mapping[str, Any]],
	studio_ads: Iterable[Mapping[str, Any]],
	pieces: Iterable[Mapping[str, Any]],
	posts: Iterable[Mapping[str, Any]],
	version_piece: Mapping[str, str] | None = None,
) -> list[dict]:
	"""``[{ad, piece, how}]`` for each Social Ad that has no ``studio_piece`` yet and whose piece is found; ``how`` is a
	``piece_match`` value (``Studio Ad``, ``Name``, ``Creative``, ``Post``). Never overwrites a set link.

	``social_ads``: ``name, ad_name, studio_piece, creative_id, instagram_media_id, fb_post_id, social_post``;
	``studio_ads``: ``social_ad, piece, version, archived``; ``pieces``: ``name, legacy_id``; ``posts``: ``name,
	studio_piece, ig_media_id, fb_post_id``; ``version_piece``: ``{Studio Version name: piece}`` for plan ads with only a
	version. Several pieces behind one legacy id, one creative or one post are never guessed."""
	social_ads = [dict(s) for s in social_ads]
	version_piece = version_piece or {}
	known = {p["name"] for p in pieces}
	by_legacy: dict[str, set] = {}
	for p in pieces:
		if p.get("legacy_id"):
			by_legacy.setdefault(str(p["legacy_id"]).strip().casefold(), set()).add(p["name"])
	plan: dict[str, set] = {}
	for a in studio_ads:
		if a.get("archived") or not a.get("social_ad"):
			continue
		piece = a.get("piece") or version_piece.get(a.get("version") or "")
		if piece in known:
			plan.setdefault(a["social_ad"], set()).add(piece)
	post_by_ig: dict[str, set] = {}
	post_by_fb: dict[str, set] = {}
	post_by_name: dict[str, set] = {}
	for p in posts:
		if p.get("studio_piece") not in known:
			continue
		post_by_name.setdefault(p["name"], set()).add(p["studio_piece"])
		if p.get("ig_media_id"):
			post_by_ig.setdefault(str(p["ig_media_id"]), set()).add(p["studio_piece"])
		if p.get("fb_post_id"):
			post_by_fb.setdefault(_tail(p["fb_post_id"]), set()).add(p["studio_piece"])

	out: dict[str, dict] = {}
	todo = [s for s in social_ads if not s.get("studio_piece")]

	def one(found):
		return next(iter(found)) if found and len(found) == 1 else None

	for s in todo:
		piece, how = one(plan.get(s["name"])), "Studio Ad"
		if piece is None:
			token = name_token(s.get("ad_name"))
			if token:
				piece, how = one(by_legacy.get(token) or ({token.upper()} & known)), "Name"
		if piece:
			out[s["name"]] = {"ad": s["name"], "piece": piece, "how": how}

	# the same creative as an ad that has a piece (set before, or found above), when those ads agree
	linked: dict[str, set] = {}
	for s in social_ads:
		piece = s.get("studio_piece") or (out.get(s["name"]) or {}).get("piece")
		if piece in known:
			for key in _creative_keys(s):
				linked.setdefault(key, set()).add(piece)
	for s in todo:
		if s["name"] in out:
			continue
		found = set()
		for key in _creative_keys(s):
			found |= linked.get(key, set())
		piece = one(found)
		if piece:
			out[s["name"]] = {"ad": s["name"], "piece": piece, "how": "Creative"}

	for s in todo:
		if s["name"] in out:
			continue
		found = set(post_by_name.get(s.get("social_post") or "", set()))
		if not found and s.get("instagram_media_id"):
			found = set(post_by_ig.get(str(s["instagram_media_id"]), set()))
		if not found and s.get("fb_post_id"):
			found = set(post_by_fb.get(_tail(s["fb_post_id"]), set()))
		piece = one(found)
		if piece:
			out[s["name"]] = {"ad": s["name"], "piece": piece, "how": "Post"}
	return sorted(out.values(), key=lambda r: r["ad"])


def _creative_keys(s: Mapping[str, Any]) -> list[str]:
	keys = []
	for field in ("creative_id", "instagram_media_id", "fb_post_id"):
		v = str(s.get(field) or "").strip()
		if v:
			keys.append(f"{field}:{_tail(v) if field == 'fb_post_id' else v}")
	return keys


def decide_assets(
	social_ads: Iterable[Mapping[str, Any]],
	studio_ads: Iterable[Mapping[str, Any]],
	assets: Iterable[Mapping[str, Any]],
) -> list[dict]:
	"""``[{ad, asset, how}]`` for each Social Ad that has neither a ``studio_piece`` nor a ``studio_asset`` and whose Library
	file is found. The fallback after every piece route: ``Studio Ad`` (the plan ad linked to this Meta ad holds the file's
	legacy id in ``legacy_media_id``) and ``Creative`` (the same Meta creative or post as an ad that already has a file and
	no piece, when those ads agree). Never guessed from names; never overwrites a set link.

	``social_ads``: ``name, studio_piece, studio_asset, creative_id, instagram_media_id, fb_post_id``; ``studio_ads``:
	``social_ad, legacy_media_id, archived``; ``assets``: ``name, legacy_id``."""
	social_ads = [dict(s) for s in social_ads]
	assets = [dict(a) for a in assets]
	known = {a["name"] for a in assets}
	by_legacy: dict[str, set] = {}
	for a in assets:
		if a.get("legacy_id"):
			by_legacy.setdefault(str(a["legacy_id"]).strip().casefold(), set()).add(a["name"])
	plan: dict[str, set] = {}
	for p in studio_ads:
		key = str(p.get("legacy_media_id") or "").strip().casefold()
		if p.get("archived") or not p.get("social_ad") or not key:
			continue
		plan.setdefault(p["social_ad"], set()).update(by_legacy.get(key, set()))
	todo = [s for s in social_ads if not s.get("studio_piece") and not s.get("studio_asset")]
	out: dict[str, dict] = {}

	def one(found):
		return next(iter(found)) if found and len(found) == 1 else None

	for s in todo:
		asset = one(plan.get(s["name"]))
		if asset:
			out[s["name"]] = {"ad": s["name"], "asset": asset, "how": "Studio Ad"}
	linked: dict[str, set] = {}
	for s in social_ads:
		asset = s.get("studio_asset") or (out.get(s["name"]) or {}).get("asset")
		if asset in known and not s.get("studio_piece"):
			for key in _creative_keys(s):
				linked.setdefault(key, set()).add(asset)
	for s in todo:
		if s["name"] in out:
			continue
		found = set()
		for key in _creative_keys(s):
			found |= linked.get(key, set())
		asset = one(found)
		if asset:
			out[s["name"]] = {"ad": s["name"], "asset": asset, "how": "Creative"}
	return sorted(out.values(), key=lambda r: r["ad"])


def unplanned(studio_ads: Iterable[Mapping[str, Any]], social_ads: Iterable[Mapping[str, Any]], today: date, window_days: int) -> list[dict]:
	"""The Meta ads that run but are in no plan (the old drift list's "unplanned" ad): ``Social Ad`` rows that are active,
	were created within ``window_days`` (the rule ``drift_days``, the window the old drift used) and have no Studio Ad, by
	``social_ad``, by ``meta_ad_id`` or by the ad's name (the name the matcher links by). An archived plan still counts as a
	plan. ``studio_ads``: ``name, ad_name, meta_ad_id, social_ad``; ``social_ads``: ``name, ad_id, ad_name,
	effective_status, created_time``. Returns ``[{ad, ad_id, ad_name, created}]``."""
	studio_ads = [dict(a) for a in studio_ads]
	linked = {str(a["social_ad"]) for a in studio_ads if a.get("social_ad")}
	meta_ids = {str(a["meta_ad_id"]).strip() for a in studio_ads if str(a.get("meta_ad_id") or "").strip()}
	names = {norm(a["ad_name"]) for a in studio_ads if norm(a.get("ad_name"))}
	since = today - timedelta(days=int(window_days))
	out = []
	for s in social_ads:
		if str(s.get("effective_status") or "").upper() != "ACTIVE":
			continue
		created = base.wall(s.get("created_time"))
		if created is None or created.date() < since:
			continue
		ad_id = str(s.get("ad_id") or s["name"])
		if s["name"] in linked or ad_id in meta_ids or s["name"] in meta_ids or (norm(s.get("ad_name")) and norm(s.get("ad_name")) in names):
			continue
		out.append({"ad": s["name"], "ad_id": ad_id, "ad_name": s.get("ad_name") or ad_id, "created": created.date()})
	return sorted(out, key=lambda r: (r["created"], r["ad"]))


def unplanned_rows(found: Iterable[Mapping[str, Any]]) -> list[dict]:
	"""A signal for each unplanned ad: the founder and the lead both see it (``today_rules.BOTH_MANAGERS_SRC``)."""
	return [
		{
			"key": f"unplanned:{u['ad_id']}",
			"section": "paid",
			"level": "warn",
			"text": words.line("sig.ads_unplanned", name=u["ad_name"], day=words.dm(u["created"])),
			"owner": "Abdelrahman",
			"ids": {"ad": u["ad"], "route": "/paid"},
		}
		for u in found
	]


def load() -> tuple[list[dict], list[dict]]:
	studio = [dict(r) for r in frappe.get_all("Studio Ad", fields=["name", "ad_name", "meta_ad_id", "social_ad", "archived"], limit_page_length=0)]
	social = [
		dict(r)
		for r in frappe.get_all("Social Ad", fields=["name", "ad_id", "ad_name", "effective_status", "created_time"], limit_page_length=0)
	]
	return studio, social


def load_piece_inputs() -> tuple[list[dict], list[dict], list[dict], list[dict], dict]:
	social = [
		dict(r)
		for r in frappe.get_all(
			"Social Ad",
			fields=["name", "ad_name", "studio_piece", "creative_id", "instagram_media_id", "fb_post_id", "social_post"],
			limit_page_length=0,
		)
	]
	plans = [dict(r) for r in frappe.get_all("Studio Ad", fields=["social_ad", "piece", "version", "archived"], limit_page_length=0)]
	pieces = [dict(r) for r in frappe.get_all("Studio Piece", fields=["name", "legacy_id"], limit_page_length=0)]
	posts = [dict(r) for r in frappe.get_all("Social Post", filters={"studio_piece": ["is", "set"]}, fields=["name", "studio_piece", "ig_media_id", "fb_post_id"], limit_page_length=0)]
	versions = {a["version"] for a in plans if a.get("version") and not a.get("piece")}
	vmap = {}
	if versions:
		vmap = {r["name"]: r["piece"] for r in frappe.get_all("Studio Version", filters={"name": ["in", sorted(versions)]}, fields=["name", "piece"], limit_page_length=0)}
	return social, plans, pieces, posts, vmap


def load_asset_inputs() -> tuple[list[dict], list[dict], list[dict]]:
	social = [
		dict(r)
		for r in frappe.get_all(
			"Social Ad",
			fields=["name", "studio_piece", "studio_asset", "creative_id", "instagram_media_id", "fb_post_id"],
			limit_page_length=0,
		)
	]
	plans = [dict(r) for r in frappe.get_all("Studio Ad", fields=["social_ad", "legacy_media_id", "archived"], limit_page_length=0)]
	assets = [dict(r) for r in frappe.get_all("Studio Asset", filters={"legacy_id": ["is", "set"]}, fields=["name", "legacy_id"], limit_page_length=0)]
	return social, plans, assets


def _apply_asset(link: Mapping[str, Any]) -> None:
	frappe.db.set_value("Social Ad", link["ad"], "studio_asset", link["asset"], update_modified=False)


def _apply_piece(link: Mapping[str, Any]) -> None:
	frappe.db.set_value("Social Ad", link["ad"], {"studio_piece": link["piece"], "piece_match": link["how"]}, update_modified=False)


def _apply(link: Mapping[str, Any]) -> None:
	values = {"social_ad": link["social_ad"]}
	if not frappe.db.get_value("Studio Ad", link["ad"], "meta_ad_id"):
		values["meta_ad_id"] = link["ad_id"]
	frappe.db.set_value("Studio Ad", link["ad"], values, update_modified=True)


def signal_rows(ambiguous: Iterable[Mapping[str, Any]]) -> list[dict]:
	return [
		{
			"key": f"ambiguous:{a['ad']}",
			"section": "paid",
			"level": "warn",
			"text": words.line("sig.ads_ambiguous", name=a["ad_name"] or a["ad"], count=a["n"]),
			"owner": "Abdelrahman",
			"ids": {"ad": a["ad"]},
		}
		for a in ambiguous
	]


def _run(ctx: base.Ctx) -> None:
	studio, social = load()
	found = decide(studio, social)
	for link in found["link"]:
		ctx.item(f"link {link['ad']}", _apply, link)
		ctx.count("linked")
		ctx.count(f"by_{link['how']}")
	ctx.count("ambiguous", len(found["ambiguous"]))
	for link in decide_pieces(*load_piece_inputs()):
		ctx.item(f"piece {link['ad']}", _apply_piece, link)
		ctx.count("piece_linked")
		ctx.count(f"piece_{link['how'].replace(' ', '_').lower()}")
	for link in decide_assets(*load_asset_inputs()):  # after the piece links are stored: a file is only the fallback
		ctx.item(f"asset {link['ad']}", _apply_asset, link)
		ctx.count("asset_linked")
		ctx.count(f"asset_{link['how'].replace(' ', '_').lower()}")
	# the plan as it stands after the links above: a freshly linked ad is planned
	linked_now = {link["social_ad"] for link in found["link"]}
	loose = unplanned(studio, [s for s in social if s["name"] not in linked_now], ctx.today, base.rule("drift_days", ctx.today))
	ctx.count("unplanned", len(loose))
	base.write_signals(SRC, signal_rows(found["ambiguous"]) + unplanned_rows(loose), ctx.today, ctx)
	base.resolve_earlier((SRC,), ctx.today)


SPEC = base.JobSpec("ads_match", "Studio ads linked to Meta ads", 1440, False, _run, "30 6 * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
