"""The calendar consistency checks R1 to R9 (DATA_MODEL 11), pure: plain dicts in, plain rows out, no ``frappe``.

Ported from the old Studio (``scripts/team-review/server/app/studio.py``: ``run_checks``, ``collect``,
``launch_of_flavour``, ``kw_hit``). ``calendar_facts.py`` loads the facts from the site; the parity script
feeds the recorded old state through the same function. Every number comes from ``facts["rules"]`` (the
Studio rules, read by the loader with ``get_rule``); a missing rule fails loudly.

``run_checks(facts)`` returns ``[{code, level, message, post, date, ...}]`` sorted blocks first, then by date,
code and key. ``level`` is ``block`` or ``warn``. ``key`` is stable for the same problem, so "what a write
added" is the set difference of two runs (``new_problems``).

Codes (each ports the old check of the same number):
  R1  a flavour named or shown before its launch (or with no launch date yet)
  R2  a paused flavour named or shown (unless a launch record brings it back on or before the date)
  R3  a HOLD or RETIRED claim in the words of the item or read from its file
  R4  a price on a file that is not in the catalogue
  R5  too many feed posts on one day (warn above ``check_feed_day_warn``, block from ``check_feed_day_block``)
  R6  the same piece twice in one channel family less than ``check_repeat_days`` apart (warn)
  R7  a file shows a date, or a date word, that does not fit its launch record
  R8  a file shows the other jar label than the launch's (warn)
  R9  a piece In review, Approved or Scheduled with no dated post and not parked

Facts (all dates ``YYYY-MM-DD`` strings, times ``HH:MM``):
  on, days, rules                  today, window length, rule values
  items   [{kind post|story, post, piece, date, time, channel, title, pinned, pinned_flavour, tease,
            shown_text[], assoc_text[], copy_text[], assoc_flavours[], shows[]}]
  shows   [{media, text_ar, text_en, flavours_named[], flavours_shown[], prices[], claims[], date_words[],
            date_ref, label, tease}]
  flavours  {id: {name, status, available_from, keywords[]}}      (not archived)
  launches  [{id, date, reveal_time, stage, label, name_rule, flavour_id, flavour, archived}]
  claims    [{id, status, label, keywords[]}]                      (HOLD and RETIRED only)
  prices    [numbers]; default_label  ``old`` or ``new``
  pieces    [{id, title, stage, parked, archived, has_dated_post}]
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

BLOCK, WARN = "block", "warn"
CODES = ("R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9")

# The numbers live in the Studio rules (jarz_studio/seed/rules.json): the window starts check_back_days back; more
# than check_feed_day_warn feed posts a day warns, check_feed_day_block or more is refused; the same piece in one
# family twice less than check_repeat_days apart warns.
RULE_KEYS = ("check_back_days", "check_feed_day_warn", "check_feed_day_block", "check_repeat_days")

FEED_CHANNELS = ("Feed reel", "Feed static", "Feed carousel")
FAMILY = {
	"Feed reel": "feed",
	"Feed static": "feed",
	"Feed carousel": "feed",
	"Trial reel": "trial",
	"Trial reel → feed": "trial",
	"TikTok": "tiktok",
}
# A date word on a launch creative -> how many days the launch is from the day the creative posts
# (tomorrow = the post is the day before).
DATE_WORD_DELTA = {
	"tomorrow": -1, "بكرة": -1, "بكره": -1, "غدا": -1, "غداً": -1, "bukra": -1,
	"today": 0, "النهارده": 0, "النهاردة": 0, "اليوم": 0, "tonight": 0, "الليلة": 0,
}  # fmt: skip
REVIEW_STAGES = ("In review", "Approved", "Scheduled")

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


# ------------------------------------------------------------------ small helpers


def nice(d) -> str:
	"""``Wed 25 Nov`` (fixed English names, whatever the server locale)."""
	try:
		t = datetime.strptime(str(d), "%Y-%m-%d")
		return f"{_DAYS[t.weekday()]} {t.day} {_MONTHS[t.month - 1]}"
	except (ValueError, TypeError):
		return d or "no date"


def dplus(d, n) -> str:
	return (datetime.strptime(str(d), "%Y-%m-%d") + timedelta(days=int(n))).strftime("%Y-%m-%d")


_RE: dict[str, re.Pattern] = {}


def _kw_re(kw: str) -> re.Pattern:
	r = _RE.get(kw)
	if r is None:
		if re.search(r"[a-z0-9]", kw, re.I):  # Latin keywords match as whole words
			r = re.compile(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", re.I)
		else:  # Arabic keywords match as substrings
			r = re.compile(re.escape(kw))
		_RE[kw] = r
	return r


def kw_hit(text, kws) -> bool:
	return bool(text) and any(_kw_re(k).search(text) for k in kws if k)


def _rules(facts) -> dict:
	rules = facts.get("rules") or {}
	missing = [k for k in RULE_KEYS if rules.get(k) in (None, "")]
	if missing:
		raise KeyError(f"The rules {', '.join(missing)} are not in the Studio rules.")
	return {k: rules[k] for k in RULE_KEYS}


def _day(value) -> str:
	return value.isoformat() if isinstance(value, (date, datetime)) else str(value or "")[:10]


# ------------------------------------------------------------------ the checks


def repeat_pairs(items, repeat_days: int) -> list[tuple]:
	"""THE R6 rule: the same piece twice in one channel family less than ``repeat_days`` days apart. The calendar
	check and the ``used_check`` job both call this; pure. ``items``: dicts with ``piece``, ``channel``, ``date``
	(``YYYY-MM-DD``) and any other keys; stories and items without a piece are skipped. Every consecutive pair of one
	piece in one family that is closer than ``repeat_days`` is returned as ``(family, earlier, later, gap_days)``,
	families in first-seen order."""
	fam: dict[tuple, list] = {}
	for it in items:
		if it.get("kind") == "story" or it.get("channel") == "Story" or not it.get("piece"):
			continue
		fam.setdefault((it["piece"], FAMILY.get(it.get("channel"), it.get("channel"))), []).append(it)
	out = []
	for (_pid, family), rows in fam.items():
		rows = sorted(rows, key=lambda x: x["date"])
		for a, b in zip(rows, rows[1:], strict=False):
			gap = (datetime.strptime(b["date"], "%Y-%m-%d") - datetime.strptime(a["date"], "%Y-%m-%d")).days
			if gap < repeat_days:
				out.append((family, a, b, gap))
	return out


def run_checks(facts) -> list[dict]:
	"""Every consistency problem in the window [on - check_back_days, on + days]. Pure read."""
	rules = _rules(facts)
	on = _day(facts.get("on"))
	d0, d1 = dplus(on, -int(rules["check_back_days"])), dplus(on, int(facts.get("days", 60)))
	items = [it for it in facts.get("items") or [] if it.get("date") and d0 <= it["date"] <= d1]
	flav = facts.get("flavours") or {}
	launches = list(facts.get("launches") or [])
	by_id = {m["id"]: m for m in launches}
	launched = {m["flavour_id"] for m in launches if m.get("flavour_id") and not m.get("archived")}
	watch = {
		fid: f.get("keywords") or []
		for fid, f in flav.items()
		if f.get("status") != "live" or fid in launched or f.get("available_from")
	}
	claims = [(c["id"], c["status"], c.get("label"), c.get("keywords") or []) for c in facts.get("claims") or []]
	prices = [float(p) for p in facts.get("prices") or []]
	default_label = facts.get("default_label") or "old"
	out: list[dict] = []
	seen: set[str] = set()

	def launch_of_flavour(fid):
		"""(date, reveal_time, launch id, label, name_rule, stage) of the earliest launch of a flavour; falls back
		to the flavour's own ``available_from``."""
		best = None
		for m in launches:
			if m.get("flavour_id") == fid and not m.get("archived") and m.get("date") and (not best or m["date"] < best["date"]):
				best = m
		if best:
			return best["date"], best.get("reveal_time") or "", best["id"], best.get("label") or "", bool(best.get("name_rule", True)), best.get("stage") or ""
		f = flav.get(fid) or {}
		return (f.get("available_from") or ""), "", None, "", True, ""

	def add(code, sev, it, msg, media="", extra="", launch_id=None, fid=None, key=None):
		key = key or "|".join([code, str(it.get("post") or it.get("piece") or ""), media or "", extra, it.get("date") or ""])
		if key in seen:
			return
		seen.add(key)
		out.append(
			{
				"code": code, "level": sev, "key": key, "message": msg, "post": it.get("post"), "date": it.get("date") or "",
				"kind": it.get("kind") or "post", "piece": it.get("piece"), "time": it.get("time") or "",
				"channel": it.get("channel") or "", "title": it.get("title") or "", "media": media or "",
				"launch": launch_id, "flavour": fid,
			}
		)  # fmt: skip

	def what(it):
		return ('The story "%s"' if it.get("kind") == "story" else 'The post "%s"') % (it.get("title") or it.get("post"))

	link_refs: dict[str, dict[str, list]] = {}
	for it in items:
		shown, assoc, copy = it.get("shown_text") or [], it.get("assoc_text") or [], it.get("copy_text") or []
		shows = it.get("shows") or []
		# which flavours does this item name or show?  (flavour id, how, file)
		refs = []
		for t in shown:
			refs += [(fid, "shows", "") for fid, kws in watch.items() if kw_hit(t, kws)]
		for t in assoc:
			refs += [(fid, "assoc", "") for fid, kws in watch.items() if kw_hit(t, kws)]
		refs += [(fid, "assoc", "") for fid in it.get("assoc_flavours") or []]
		for s in shows:
			tz = bool(s.get("tease")) or bool(it.get("tease"))
			how = "shows-tease" if tz else "shows"
			refs += [(fid, how, s["media"]) for fid in s.get("flavours_named") or [] if fid in flav]
			refs += [
				(fid, how, s["media"])
				for fid, kws in watch.items()
				if kw_hit(s.get("text_ar"), kws) or kw_hit(s.get("text_en"), kws)
			]
			if not tz:  # a tease may show the jar; only saying the name breaks it
				refs += [(fid, "shows", s["media"]) for fid in s.get("flavours_shown") or [] if fid in flav]
		# R1 not before launch, R2 paused
		for fid, how, media in refs:
			f = flav.get(fid)
			if not f:
				continue
			ld, reveal, lid, _lab, name_rule, stage = launch_of_flavour(fid)
			if f.get("status") in ("paused", "disabled") or stage == "paused":
				if ld and ld <= it["date"] and stage != "paused":
					continue  # a launch record brings it back on or before this date
				back = (" (back on " + nice(ld) + ")") if ld and ld > it["date"] else ""
				add(
					"R2", BLOCK, it,
					"%s names or shows %s, which is %s right now%s. Take it out, or add a launch record for its return first."
					% (what(it), f["name"], "disabled" if f.get("status") == "disabled" else "paused", back),
					media, fid, lid, fid,
				)  # fmt: skip
				continue
			if how == "assoc" and (it.get("tease") or it.get("pinned_flavour") == fid):
				continue  # only a link: a tease, or a post pinned to that flavour's own launch (it moves with the launch)
			if how == "shows-tease" and not name_rule:
				continue
			if not ld:
				if f.get("status") == "live":
					continue
				add(
					"R1", BLOCK, it,
					"%s names %s, which has no launch date yet. Give %s a launch record first, or take the name out."
					% (what(it), f["name"], f["name"]),
					media, fid, lid, fid,
				)  # fmt: skip
				continue
			feed_like = it.get("channel") in FEED_CHANNELS or it.get("kind") == "story"
			early = it["date"] < ld or (
				it["date"] == ld and reveal and it.get("time") and it["time"] < reveal and feed_like
			)
			if early:
				at = (" at " + it["time"]) if it["date"] == ld and it.get("time") else ""
				add(
					"R1", BLOCK, it,
					"%s names %s but is dated %s%s; %s launches %s%s. Move it to launch day%s or later, or make it a tease that does not say the flavour."
					% (
						what(it), f["name"], nice(it["date"]), at, f["name"], nice(ld),
						(" at " + reveal) if reveal else "", (" after " + reveal) if reveal else "",
					),
					media, fid, lid, fid,
				)  # fmt: skip
		# R3 HOLD and RETIRED claims
		blobs = [(b, "") for b in copy if b]
		blobs += [
			(" \n".join([s.get("text_ar") or "", s.get("text_en") or ""] + [str(x) for x in s.get("claims") or []]), s["media"])
			for s in shows
		]
		for blob, media in blobs:
			for cid, st, label, kws in claims:
				if kw_hit(blob, kws):
					add(
						"R3", BLOCK, it,
						'%s says something about "%s", which is %s in the facts registry. Take it out.'
						% (what(it), label, "retired" if st == "RETIRED" else "on HOLD"),
						media, cid,
					)  # fmt: skip
		# R4 prices
		for s in shows:
			for pr in s.get("prices") or []:
				try:
					v = float(pr)
				except (TypeError, ValueError):
					continue
				if prices and not any(abs(v - x) < 0.01 for x in prices):
					add(
						"R4", BLOCK, it,
						"%s shows the price %g EGP, which is not in the catalogue (%s). Fix the picture, or add the price to the catalogue."
						% (what(it), v, ", ".join("%g" % x for x in sorted(prices))),
						s["media"], "%g" % v,
					)  # fmt: skip
		# the launch this item is about: its pin, else the first launch of a flavour it names
		L = by_id.get(it.get("pinned")) if it.get("pinned") else None
		if not L:
			for fid in sorted({r[0] for r in refs if r[1] != "assoc"}):
				lid = launch_of_flavour(fid)[2]
				if lid and lid in by_id:
					L = by_id[lid]
					break
		for s in shows:
			if L and L.get("date"):
				if s.get("date_ref"):
					link_refs.setdefault(L["id"], {}).setdefault(s["date_ref"], []).append((it, s["media"]))
					if s["date_ref"] != L["date"]:
						add(
							"R7", BLOCK, it,
							"%s shows the date %s, but the %s launch record says %s. The picture has to be redone, or the launch moved."
							% (what(it), nice(s["date_ref"]), L.get("flavour") or "launch", nice(L["date"])),
							s["media"], "ref", L["id"], L.get("flavour_id"),
						)  # fmt: skip
				for w in s.get("date_words") or []:
					delta = DATE_WORD_DELTA.get(str(w).strip().lower())
					if delta is not None and it["date"] != dplus(L["date"], delta):
						add(
							"R7", BLOCK, it,
							'%s says "%s" but is dated %s; the %s launch is %s, so this wording belongs on %s.'
							% (what(it), w, nice(it["date"]), L.get("flavour") or "launch", nice(L["date"]), nice(dplus(L["date"], delta))),
							s["media"], "w:" + str(w), L["id"], L.get("flavour_id"),
						)  # fmt: skip
			if s.get("label") in ("old", "new"):
				want = (L.get("label") or default_label) if L else default_label
				if s["label"] != want:
					add(
						"R8", WARN, it,
						"%s shows the %s jar label; the current label is the %s one." % (what(it), s["label"], want),
						s["media"], s["label"], L["id"] if L else None,
					)  # fmt: skip
	for lid, by_ref in link_refs.items():
		if len(by_ref) > 1:
			parts = "; ".join(
				"%s on %s" % (nice(d), ", ".join(sorted({(x[0].get("title") or "")[:40] for x in v})))
				for d, v in sorted(by_ref.items())
			)
			it0, media0 = next(iter(by_ref.values()))[0]
			add(
				"R7", BLOCK, it0,
				"Pictures about the same launch show different dates (%s). They all have to match the launch record." % parts,
				media0, "conflict", lid, key="R7|conflict|" + lid,
			)  # fmt: skip
	# R5 feed cap, R6 the same piece twice via repeat_pairs (stories are neither: the old checks counted posts only)
	by_day: dict[str, list] = {}
	for it in items:
		if it.get("kind") == "story" or it.get("channel") == "Story":
			continue
		if it.get("channel") in FEED_CHANNELS:
			by_day.setdefault(it["date"], []).append(it)
	warn_above, block_from = int(rules["check_feed_day_warn"]), int(rules["check_feed_day_block"])
	for d, rows in by_day.items():
		if len(rows) > warn_above:
			sev = BLOCK if len(rows) >= block_from else WARN
			last = sorted(rows, key=lambda x: (x.get("time") or "", x.get("post") or ""))[-1]
			add(
				"R5", sev, last,
				"%d feed posts are planned on %s (%s). The feed runs 1 to 2 a day%s."
				% (
					len(rows), nice(d), ", ".join((x.get("title") or x.get("post") or "")[:30] for x in rows),
					"; move one" if sev == WARN else ", never more than %d; move at least %d" % (block_from - 1, len(rows) - (block_from - 1)),
				),
				key="R5|%s|%s" % (d, sev),
			)  # fmt: skip
	repeat_days = int(rules["check_repeat_days"])
	for family, a, b, gap in repeat_pairs(items, repeat_days):
		add(
			"R6", WARN, b,
			"%s is booked in the same channel (%s) on %s and again on %s, less than %d days apart. Use a different piece, or move one."
			% (what(b), family, nice(a["date"]), nice(b["date"]), repeat_days),
			"", a.get("post") or "",
		)  # fmt: skip
	# R9 a piece at In review or later has a post with a date, a time and a channel, or is parked on purpose
	for pc in facts.get("pieces") or []:
		if pc.get("archived") or pc.get("parked") or pc.get("stage") not in REVIEW_STAGES or pc.get("has_dated_post"):
			continue
		add(
			"R9", BLOCK,
			{"kind": "post", "post": None, "piece": pc["id"], "date": "", "time": "", "channel": "", "title": pc.get("title")},
			'The piece "%s" is at %s but has no post with a date, time and channel. Give it a slot, or park it with a reason.'
			% (pc.get("title"), pc.get("stage")),
			key="R9|" + pc["id"],
		)  # fmt: skip
	out.sort(key=lambda r: (r["level"] != BLOCK, r["date"], r["code"], r["key"]))
	return out


# ------------------------------------------------------------------ what a write adds


def new_problems(before, after) -> list[dict]:
	"""The rows of ``after`` whose key was not in ``before``: what one write added."""
	have = {r["key"] for r in before}
	return [r for r in after if r["key"] not in have]


def blocks(rows) -> list[dict]:
	return [r for r in rows if r["level"] == BLOCK]


def warns(rows) -> list[dict]:
	return [r for r in rows if r["level"] == WARN]


# ------------------------------------------------------------------ the date rule of a write (old flavour_date_problem)


def flavour_date_problems(flavours, on_date, pinned_flavours=()) -> list[str]:
	"""Plain sentences for each flavour of a piece that is not on sale on ``on_date`` (``YYYY-MM-DD``), unless the
	post is pinned to that flavour's own launch (``pinned_flavours``: ids). ``flavours``: dicts with ``id``,
	``name``, ``is_live`` (the answer of ``flavours.is_live`` for that day), ``status``, ``available_from``,
	``available_to``."""
	out = []
	for f in flavours or []:
		if f.get("is_live") or f.get("id") in set(pinned_flavours or ()):
			continue
		a, b = f.get("available_from") or "", f.get("available_to") or ""
		if a and on_date < a:
			when = "is out from " + a
		elif b and on_date > b:
			when = "was on sale until " + b
		elif f.get("status") == "paused":
			when = "is paused"
		else:
			when = "is %s with no date" % (f.get("status") or "not live")
		out.append(
			"%s %s, so this piece cannot post on %s unless it is pinned to the %s launch."
			% (f["name"], when, on_date, f["name"])
		)
	return out
