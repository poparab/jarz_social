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
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import words
from jarz_social.services.studio.jobs import base

SRC = "jobs-ads-match"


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
	# the plan as it stands after the links above: a freshly linked ad is planned
	linked_now = {link["social_ad"] for link in found["link"]}
	loose = unplanned(studio, [s for s in social if s["name"] not in linked_now], ctx.today, base.rule("drift_days", ctx.today))
	ctx.count("unplanned", len(loose))
	base.write_signals(SRC, signal_rows(found["ambiguous"]) + unplanned_rows(loose), ctx.today, ctx)
	base.resolve_earlier((SRC,), ctx.today)


SPEC = base.JobSpec("ads_match", "Studio ads linked to Meta ads", 1440, False, _run, "30 6 * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
