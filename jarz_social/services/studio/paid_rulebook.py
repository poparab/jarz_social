"""The media buyer's daily rulebook, as pure functions (the port of ``scripts/today/daily_run.py``, Abdelrahman's rules).

No ``frappe`` import and no clock: every function takes the rule values (``R``, one value per rule key), plain rows and
today's Cairo date, and returns decisions or lines. ``jobs/paid_rules.py`` loads the rows and writes the signals; this
module only decides. It never changes a budget, pauses an ad or calls Meta: it only words what a person should do.

Rows (all plain dicts, dates as ``date``):

* ``campaigns``: ``id, name, status, budget (EGP a day, 0 when the budget is on the ad sets), created``
* ``adsets``: ``id, name, campaign_id, status, budget, min_spend, learning, start, created``
* ``ads``: ``id, name, adset_id, campaign_id, status``
* ``daily``: ``ad_id, adset_id, campaign_id, date, spend, imp, clicks, p (purchases), atc, chat, v3, plays``
* ``account_spend``: ``{date: spend}`` of the whole account; ``orders``: ``{date: website orders}`` or ``None``
* ``freq7``: ``{ad_id: 7-day frequency}`` or ``None`` when the sync does not hold it
* ``stock``: ``[{name, in_stock}]`` or ``None`` when the server cannot read stock
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterable, Mapping

from jarz_social.services.studio import words

OWNER = "Abdelrahman"  # the founder runs the media buying (the old script's owner)
TEST_HINT = "TEST"  # the ABO test campaign: its name starts with TEST
CBO_HINT = "25.03"  # the old ABO campaign, never touched
WIN_HINT = "WIN"  # the winners campaign "WIN - scale"
ACTIVE = "ACTIVE"
PACK_STATUSES = ("ACTIVE", "PAUSED", "CAMPAIGN_PAUSED")

# Every rule key the rulebook reads (``jobs/paid_rules.py`` loads exactly these).
RULE_KEYS = (
	"test_adset_budget", "test_ads_per_adset", "test_round_weekday", "fast_pass_min_purchases", "fast_pass_max_cpp",
	"winner_min_purchases", "winner_max_cpp", "again_max_cpp", "one_more_max_spend", "cpp_line_30d", "early_cut_x_line",
	"step_gap_days", "step_down_window_days", "step_big_max_cpp", "step_big_pct", "step_mid_max_cpp", "step_pct",
	"step_hold_max_cpp", "step_down_pct", "win_cap_daily", "old_cbo_budget", "check_extra_cost_max",
	"hold_extra_cost_max", "retire_cpp", "retire_min_spend", "retire_decay_cpp", "freq_warn_7d", "read_d4_offset",
	"read_d7_offset", "drift_days",
	# numbers the old script had written into its code, now rules (same values)
	"base_daily_spend", "base_daily_orders", "hook_min_rate_pct", "hook_min_impressions", "ctr_min_pct",
	"ctr_min_impressions", "decay_fall_parts", "decay_min_impressions", "decay_min_age_days", "step_back_extra_pct",
	"budget_round_step", "retire_window_days", "decay_window_days", "paid_lookback_days",
)


class Rules(dict):
	"""The rule values; ``R.x`` reads a key (a missing one raises, so a gap never passes quietly)."""

	def __getattr__(self, k):
		try:
			return self[k]
		except KeyError:
			raise AttributeError(f"Unknown rule {k}") from None


# ------------------------------------------------------------------ small numbers


def f(x, d=0.0) -> float:
	try:
		return float(x)
	except (TypeError, ValueError):
		return d


def metrics(rows: Iterable[Mapping[str, Any]]) -> dict:
	"""Totals of daily rows, as the old ``metrics(sums(rows))``: spend and cost per purchase are whole EGP."""
	t = dict(spend=0.0, imp=0.0, clicks=0.0, p=0.0, atc=0.0, chat=0.0, v3=0.0, plays=0.0)
	for r in rows:
		t["spend"] += f(r.get("spend"))
		t["imp"] += f(r.get("imp"))
		t["clicks"] += f(r.get("clicks"))
		t["p"] += f(r.get("p"))
		t["atc"] += f(r.get("atc"))
		t["chat"] += f(r.get("chat"))
		t["v3"] += f(r.get("v3"))
		t["plays"] += f(r.get("plays"))
	return dict(
		spend=round(t["spend"]), imp=int(t["imp"]), purchases=int(t["p"]), atc=int(t["atc"]), chats=int(t["chat"]),
		cpa=round(t["spend"] / t["p"]) if t["p"] else None,
		cpm=round(t["spend"] / t["imp"] * 1000) if t["imp"] else None,
		hook=round(t["v3"] / t["imp"] * 100, 1) if t["imp"] and t["plays"] else None,
		ctr=round(t["clicks"] / t["imp"] * 100, 2) if t["imp"] else None,
		is_video=t["plays"] > 0, raw_spend=t["spend"], raw_p=t["p"],
	)


def pick(rows, ad_id=None, set_id=None, since=None, until=None):
	out = []
	for r in rows:
		d = r["date"]
		if (ad_id and r["ad_id"] != ad_id) or (set_id and r["adset_id"] != set_id):
			continue
		if (since and d < since) or (until and d > until):
			continue
		out.append(r)
	return out


# ------------------------------------------------------------------ test rounds


def early_cut_spend(R) -> float:
	return R.early_cut_x_line * R.cpp_line_30d


def read_day(R) -> int:
	"""The calendar day a round is read: launch day is day 1, so launch + 7 is day 8."""
	return int(R.read_d7_offset) + 1


def test_verdict(R, day, rd, purchases, spend) -> str:
	"""One test ad in a round: ``winner``, ``cut``, ``again``, ``off`` or ``wait`` (the old ``rules.test_verdict``)."""
	c = round(spend / purchases) if purchases else None
	if purchases == 0 and spend >= early_cut_spend(R):
		return "cut"
	if day >= 4 and purchases >= R.fast_pass_min_purchases and c <= R.fast_pass_max_cpp:
		return "winner"
	if day < rd:
		return "wait"
	if purchases >= R.winner_min_purchases and c <= R.winner_max_cpp:
		return "winner"
	if spend < R.one_more_max_spend:
		return "again"
	if purchases >= 1 and c <= R.again_max_cpp:
		return "again"
	return "off"


def pack_verdict(R, day, rd, purchases, spend) -> str:
	"""Today's verdict; before the read, the verdict the read would give, where a day-7 winner still shows as ``again``
	(only a day-4 fast pass is a winner at once). ``cut`` shows as ``off``."""
	vd = test_verdict(R, day, rd, purchases, spend)
	if vd == "wait":
		vd = test_verdict(R, rd, rd, purchases, spend)
		vd = "again" if vd == "winner" else vd
	return "off" if vd == "cut" else vd


def test_check(R, day, rd, m) -> str | None:
	"""What a day-4-to-read look says about one ACTIVE test ad: ``pause`` (spent the early-cut line, no purchase), or a
	diagnostic only (``hook``, ``ctr``), or ``None``. Plain ads are paused only on the spend check."""
	if not (R.read_d4_offset + 1 <= day <= rd):
		return None
	if m["purchases"] == 0 and m["spend"] >= early_cut_spend(R):
		return "pause"
	if m["is_video"] and m["imp"] >= R.hook_min_impressions and m["hook"] is not None and m["hook"] < R.hook_min_rate_pct:
		return "hook"
	if (
		not m["is_video"] and m["imp"] >= R.ctr_min_impressions and m["ctr"] is not None and m["ctr"] < R.ctr_min_pct
		and m["atc"] == 0 and m["chats"] == 0
	):
		return "ctr"
	return None


# ------------------------------------------------------------------ retire and frequency


def decay_of(R, rows, yday: date):
	"""``(key, first7, last7)`` when an ad's hook rate (video) or link CTR fell by a third against its own first 7 days,
	else ``None``. Only ads old enough to compare (first spend at least ``decay_min_age_days`` before yesterday)."""
	spent = [r for r in rows if f(r.get("spend")) > 0]
	if not spent:
		return None
	first = min(r["date"] for r in spent)
	if (yday - first).days < R.decay_min_age_days:
		return None
	w = int(R.decay_window_days)
	f7 = metrics([r for r in rows if r["date"] <= first + timedelta(days=w - 1)])
	l7 = metrics([r for r in rows if r["date"] >= yday - timedelta(days=w - 1)])
	key = "hook" if f7["is_video"] else "ctr"
	parts = R.decay_fall_parts
	if (
		f7[key] and l7[key] is not None and f7["imp"] >= R.decay_min_impressions and l7["imp"] >= R.decay_min_impressions
		and l7[key] <= f7[key] * (parts - 1) / parts
	):
		return (key, f7[key], l7[key])
	return None


def retire_check(R, m14, m7, decay) -> str | None:
	"""A live ad of the CBOs: ``retire_cpp`` (too costly over enough spend), ``retire_none`` (spent, no purchase),
	``retire_decay`` (hook or CTR down a third together with a high 7-day cost per purchase), ``decay`` (the fall alone,
	a diagnostic) or ``None``."""
	if m14["spend"] >= R.retire_min_spend and m14["cpa"] and m14["cpa"] > R.retire_cpp:
		return "retire_cpp"
	if m14["spend"] >= R.retire_min_spend and m14["purchases"] == 0:
		return "retire_none"
	if decay:
		if m7["cpa"] and m7["cpa"] > R.retire_decay_cpp:
			return "retire_decay"
		return "decay"
	return None


def freq_flag(R, freq) -> bool:
	return f(freq) > R.freq_warn_7d


# ------------------------------------------------------------------ the budget


def step_tier(R, cpp3) -> int:
	"""WIN's step from its last days' Meta cost per purchase: percent (+ up, - back, 0 hold)."""
	if cpp3 is None:
		return 0
	if cpp3 <= R.step_big_max_cpp:
		return int(R.step_big_pct)
	if cpp3 <= R.step_mid_max_cpp:
		return int(R.step_pct)
	if cpp3 <= R.step_hold_max_cpp:
		return 0
	return -int(R.step_down_pct)


def extra_cost(R, s_last, o_last, days=3):
	"""Cost per extra order against the baseline, or ``None`` when there are no extra orders."""
	ex_orders = o_last / days - R.base_daily_orders
	return (s_last / days - R.base_daily_spend) / ex_orders if ex_orders > 0 else None


def budget_decision(R, *, budget, is_win, ex_cost, meta_cpa, step_age, round_live) -> dict:
	"""The CBO's step today. ``kind``: ``up``, ``back``, ``hold``; ``on_hold``: the campaign takes no steps (the old CBO);
	``rec``: the budget to set (whole ``budget_round_step``); ``would_be``: what the checks alone say."""
	conds = {
		"extra_cost": ex_cost is not None and ex_cost <= R.check_extra_cost_max,
		"round": bool(round_live),
		"step_gap": step_age is None or step_age >= R.step_gap_days,
	}
	tier = step_tier(R, meta_cpa)
	if ex_cost is not None and ex_cost > R.hold_extra_cost_max:
		kind, pct, new = "back", int(R.step_back_extra_pct), budget * (1 - R.step_back_extra_pct / 100)
	elif tier < 0:
		kind, pct, new = "back", -tier, budget * (1 + tier / 100)
	elif tier > 0 and all(conds.values()):
		kind, pct, new = "up", tier, budget * (1 + tier / 100)
	else:
		kind, pct, new = "hold", 0, budget
	would_be = (kind, pct)
	on_hold = not is_win  # the old CBO takes no steps
	if on_hold:
		kind, pct, new = "hold", 0, budget
	elif new > R.win_cap_daily:
		new = R.win_cap_daily  # cap until the founder reviews
	step = R.budget_round_step
	new = round(new / step) * step
	return {"kind": kind, "pct": pct, "rec": new, "would_be": would_be, "on_hold": on_hold, "conds": conds, "tier": tier}


# ------------------------------------------------------------------ structure of the account


def pick_campaigns(campaigns: Iterable[Mapping[str, Any]]) -> dict:
	"""``{abo, main, test, others}`` as the old ``pull_structure``: the campaign with the budget on it that is not TEST
	and not 25.03 is the CBO; a WIN one wins, else the newest; ``main`` is ``None`` when none has a budget."""
	camps = [c for c in campaigns if c.get("status") in ("ACTIVE", "PAUSED")]
	abo = [c for c in camps if CBO_HINT in c["name"]]
	test = [c for c in camps if c["name"].strip().upper().startswith(TEST_HINT) and not c.get("budget")]
	cbo = [
		c for c in camps
		if c.get("budget") and c["status"] == ACTIVE and CBO_HINT not in c["name"] and not c["name"].strip().upper().startswith(TEST_HINT)
	]
	cbo.sort(key=lambda c: c.get("created") or date.min, reverse=True)
	win = [c for c in cbo if c["name"].strip().upper().startswith(WIN_HINT)]
	main = (win[0] if win else cbo[0]) if cbo else None
	return {
		"abo": abo[0] if abo else None, "main": main, "test": test[0] if test else None,
		"others": [c for c in cbo if main and c["id"] != main["id"]],
	}


# ------------------------------------------------------------------ lines


def row(key, text, level, section, ids=None) -> dict:
	return {"key": key, "section": section, "level": level, "text": text, "owner": OWNER, "ids": {"route": "/paid", **(ids or {})}}


def _names(items) -> Any:
	return words.joined(items, sep="; ")


def _item(name, purchases, cpa):
	if cpa:
		return words.line("pr.item_cpa", name=name, purchases=words.count_purchases(purchases), cpa=cpa)
	return words.line("pr.item", name=name, purchases=words.count_purchases(purchases))


def _verdict_line(kind, pct):
	if kind == "up":
		return words.line("pr.v_up", pct=pct)
	if kind == "back":
		return words.line("pr.v_back", pct=pct)
	return words.line("pr.v_hold")


def _label(key):
	return words.line("pr.hook_rate") if key == "hook" else words.line("pr.link_ctr")


def _learning_label(status):
	return {
		"LEARNING": words.line("pr.l_learning"), "SUCCESS": words.line("pr.l_success"), "FAIL": words.line("pr.l_limited"),
	}.get(status) or words.line("pr.l_none")


def decide(today: date, R, facts: Mapping[str, Any], slot: str = "08") -> dict:
	"""Every line of the day plus a summary. ``slot``: ``08`` writes it all; ``20`` keeps the paid lines to the
	test pauses and the day-7 reads and writes no budget line (the old evening run)."""
	R = R if isinstance(R, Rules) else Rules(R)
	yday = today - timedelta(days=1)
	daily = list(facts.get("daily") or [])
	camps = list(facts.get("campaigns") or [])
	adsets = {a["id"]: a for a in facts.get("adsets") or []}
	ads = list(facts.get("ads") or [])
	freq7 = facts.get("freq7")
	paid: list[dict] = []
	signals: list[dict] = []
	summary: dict[str, Any] = {"date": str(today), "slot": slot}
	structured = bool(facts.get("structure"))

	if facts.get("stale"):
		signals.append(row("sig:stale", words.line("pr.stale", what=words.joined(facts["stale"], sep=", ")), "warn", "signals"))

	pick_ = pick_campaigns(camps) if structured else {"abo": None, "main": None, "test": None, "others": []}
	main, test, abo = pick_["main"], pick_["test"], pick_["abo"]
	cbo_ids = {c["id"] for c in ([main] if main else []) + pick_["others"]}
	test_id = test["id"] if test else None
	cbo_adsets = [a for a in adsets.values() if a["campaign_id"] in cbo_ids]
	t_adsets = [a for a in adsets.values() if test_id and a["campaign_id"] == test_id]
	cbo_ads = [a for a in ads if a["campaign_id"] in cbo_ids]
	t_ads = [a for a in ads if test_id and a["campaign_id"] == test_id]
	abo_ads = [a for a in ads if abo and a["campaign_id"] == abo["id"]]
	by_set: dict[str, list] = {}
	for a in cbo_ads + t_ads:
		by_set.setdefault(a["adset_id"], []).append(a)

	if not structured:
		signals.append(row("sig:structure-na", words.line("pr.structure_na"), "info", "signals"))
	elif main is None:
		signals.append(row("sig:no-cbo", words.line("pr.no_cbo"), "warn", "signals"))

	# ---- test round
	packs: dict[str, dict] = {}
	for s in t_adsets:
		if s["status"] not in PACK_STATUSES:
			continue
		sd = s.get("start") or s.get("created")
		if sd is None:
			continue
		packs[s["id"]] = {"id": s["id"], "name": s["name"], "start": sd, "day": (today - sd).days + 1, "status": s["status"]}
	rd = read_day(R)
	summary["packs"] = [{"name": p["name"], "day": p["day"]} for p in packs.values()]

	for s in cbo_adsets:
		mn = f(s.get("min_spend"))
		if mn > 0 and s["status"] == ACTIVE:
			signals.append(row(f"min:{s['id']}", words.line("pr.min", name=s["name"], min=words.egp(mn)), "warn", "signals", {"adset": s["id"]}))

	for p in packs.values():
		verdicts: dict[str, list] = {"winner": [], "again": [], "off": []}
		for x in by_set.get(p["id"], []):
			m = metrics(pick(daily, ad_id=x["id"], since=p["start"]))
			vd = pack_verdict(R, p["day"], rd, m["purchases"], m["spend"])
			if x["status"] != ACTIVE:
				continue
			verdicts[vd].append(_item(x["name"], m["purchases"], m["cpa"]))
			chk = test_check(R, p["day"], rd, m)
			if chk == "pause":
				paid.append(row(f"pause:{x['id']}", words.line("pr.pause", name=x["name"], spend=words.egp(m["spend"])), "stop", "paid", {"ad": x["id"]}))
			elif chk == "hook":
				signals.append(row(f"hook:{x['id']}", words.line("pr.hook", name=x["name"], rate=m["hook"], imp=m["imp"]), "info", "signals", {"ad": x["id"]}))
			elif chk == "ctr":
				signals.append(row(f"ctr:{x['id']}", words.line("pr.ctr", name=x["name"], ctr=m["ctr"], imp=m["imp"]), "info", "signals", {"ad": x["id"]}))
		if p["day"] >= rd and p["status"] == ACTIVE:
			parts = []
			if verdicts["winner"]:
				parts.append(words.line("pr.d7_winner", list=_names(verdicts["winner"])))
			if verdicts["again"]:
				parts.append(words.line("pr.d7_again", list=_names(verdicts["again"])))
			if verdicts["off"]:
				parts.append(words.line("pr.d7_off", list=_names(verdicts["off"])))
			v = words.joined(parts, sep=" | ") if parts else words.line("pr.d7_none")
			paid.append(row(f"day7:{p['id']}", words.line("pr.day7", name=p["name"], verdict=v), "warn", "paid", {"adset": p["id"]}))

	if today.weekday() == R.test_round_weekday:
		paid.append(row(
			"sat:round",
			words.line("pr.sat_round", day=words.term("wdf", today.weekday()), budget=words.egp(R.test_adset_budget), ads=words.count_ads(R.test_ads_per_adset)),
			"warn", "paid",
		))

	# ---- learning, every active ad set of the CBOs and the test campaign
	for s in cbo_adsets + t_adsets:
		if s["status"] != ACTIVE:
			continue
		label = _learning_label(s.get("learning"))
		lvl = "warn" if s.get("learning") == "FAIL" else "info"
		signals.append(row(f"learn:{s['id']}", words.line("pr.learn", name=s["name"], label=label), lvl, "signals", {"adset": s["id"]}))

	# ---- live ads of the CBOs: retire rules, none protected
	freq_missing = False
	live = []
	w14 = int(R.retire_window_days)
	w7 = int(R.decay_window_days)
	for x in cbo_ads:
		if x["status"] != ACTIVE:
			continue
		rows = pick(daily, ad_id=x["id"])
		if not rows:
			continue
		m14 = metrics([r for r in rows if today - timedelta(days=w14) <= r["date"] <= yday])
		m7 = metrics([r for r in rows if today - timedelta(days=w7) <= r["date"] <= yday])
		decay = decay_of(R, rows, yday)
		live.append({"id": x["id"], "name": x["name"], "spend14": m14["spend"], "purchases14": m14["purchases"], "cpa14": m14["cpa"]})
		res = retire_check(R, m14, m7, decay)
		ids = {"ad": x["id"]}
		if res == "retire_cpp":
			paid.append(row(f"retire:{x['id']}", words.line("pr.retire_cpp", name=x["name"], cpa=m14["cpa"], spend=words.egp(m14["spend"]), limit=words.egp(R.retire_cpp), minimum=words.egp(R.retire_min_spend), days=words.count_days(w14)), "stop", "paid", ids))
		elif res == "retire_none":
			paid.append(row(f"retire:{x['id']}", words.line("pr.retire_none", name=x["name"], spend=words.egp(m14["spend"]), days=words.count_days(w14)), "stop", "paid", ids))
		elif res == "retire_decay":
			paid.append(row(f"retire:{x['id']}", words.line("pr.retire_decay", name=x["name"], label=_label(decay[0]), a=decay[1], b=decay[2], cpa=m7["cpa"], limit=words.egp(R.retire_decay_cpp), days=words.count_days(w7)), "stop", "paid", ids))
		elif res == "decay":
			signals.append(row(f"decay:{x['id']}", words.line("pr.decay", name=x["name"], label=_label(decay[0]), a=decay[1], b=decay[2], limit=words.egp(R.retire_decay_cpp), days=words.count_days(w7)), "info", "signals", ids))
		if freq7 is None:
			freq_missing = True
		elif x["id"] in freq7 and freq_flag(R, freq7[x["id"]]):
			signals.append(row(f"freq:{x['id']}", words.line("pr.freq", name=x["name"], freq=f(freq7[x["id"]])), "warn", "signals", ids))
	if freq7 is not None:
		for x in abo_ads:
			fr = freq7.get(x["id"])
			spent = sum(f(r.get("spend")) for r in pick(daily, ad_id=x["id"], since=today - timedelta(days=w7), until=yday))
			if fr is not None and freq_flag(R, fr) and spent > 0:
				signals.append(row(f"freq:{x['id']}", words.line("pr.freq_abo", name=x["name"], freq=f(fr)), "info", "signals", {"ad": x["id"]}))
	else:
		freq_missing = True
	if freq_missing:
		signals.append(row("sig:freq-na", words.line("pr.freq_na"), "info", "signals"))
	summary["live_ads"] = sorted(live, key=lambda e: -e["spend14"])[:12]

	# ---- the extra-cost read (account spend and website orders)
	win3 = int(R.step_down_window_days)
	acct = facts.get("account_spend") or {}
	orders = facts.get("orders")

	def dsum(src, offs):
		return sum(f(src.get(o_day, 0)) for o_day in (today - timedelta(days=o) for o in offs))

	last_offs = range(1, win3 + 1)
	prev_offs = range(win3 + 1, 2 * win3 + 1)
	s_last, s_prev = dsum(acct, last_offs), dsum(acct, prev_offs)
	o_last = int(dsum(orders or {}, last_offs))
	o_prev = int(dsum(orders or {}, prev_offs))
	ex = extra_cost(R, s_last, o_last, win3) if orders is not None else None
	if orders is None:
		signals.append(row("sig:extra-cost", words.line("pr.extra_na"), "warn", "signals"))
	elif ex is None:
		signals.append(row("sig:extra-cost", words.line("pr.extra_none", last=o_last, prev=o_prev, spend_prev=words.egp(s_prev), spend_last=words.egp(s_last), days=words.count_days(win3)), "warn", "signals"))
	elif ex > R.hold_extra_cost_max:
		signals.append(row("sig:extra-cost", words.line("pr.extra_back", cost=words.egp(ex), limit=words.egp(R.hold_extra_cost_max)), "stop", "signals"))
	elif ex > R.check_extra_cost_max:
		signals.append(row("sig:extra-cost", words.line("pr.extra_hold", cost=words.egp(ex), limit=words.egp(R.check_extra_cost_max)), "warn", "signals"))
	else:
		signals.append(row("sig:extra-cost", words.line("pr.extra_ok", cost=words.egp(ex), limit=words.egp(R.check_extra_cost_max)), "ok", "signals"))

	# ---- stock
	stock = facts.get("stock")
	if stock is None:
		signals.append(row("sig:mango", words.line("pr.mango_na"), "info", "signals"))
	else:
		mango_live = [
			x["name"] for x in cbo_ads
			if x["status"] == ACTIVE and "mango" in (x["name"] + (adsets.get(x["adset_id"]) or {}).get("name", "")).lower()
		]
		out = [p["name"] for p in stock if not p.get("in_stock")]
		if out and mango_live:
			signals.append(row("sig:mango", words.line("pr.mango_out_live", names=", ".join(out), n=len(mango_live)), "stop", "signals"))
		elif out:
			signals.append(row("sig:mango", words.line("pr.mango_out", names=", ".join(out)), "info", "signals"))

	# ---- the test campaign itself
	if structured:
		if test is None:
			signals.append(row("sig:no-test-campaign", words.line("pr.no_test_campaign"), "warn", "signals"))
		elif not any(p["status"] == ACTIVE for p in packs.values()):
			signals.append(row("sig:no-round", words.line("pr.no_round", day=words.term("wdf", R.test_round_weekday)), "warn", "signals"))

	# ---- the budget line
	budget_lines: list[dict] = []
	if main is not None:
		cb = metrics([r for r in daily if r["campaign_id"] == main["id"] and today - timedelta(days=win3) <= r["date"] <= yday])
		meta_cpa = cb["raw_spend"] / cb["raw_p"] if cb["raw_p"] else None
		budget = f(main["budget"])
		round_live = any(p["status"] == ACTIVE and p["day"] <= rd for p in packs.values())
		step_age = (today - facts["last_step"]).days if facts.get("last_step") else None
		is_win = main["name"].strip().upper().startswith(WIN_HINT)
		d = budget_decision(R, budget=budget, is_win=is_win, ex_cost=ex, meta_cpa=meta_cpa, step_age=step_age, round_live=round_live)
		rec = d["rec"]
		verdict = _verdict_line(d["kind"], d["pct"])
		would = _verdict_line(*d["would_be"])
		ex_part = words.line("pr.w_extra", cost=words.egp(ex)) if ex is not None else words.line("pr.w_noextra")
		cpa_part = words.line("pr.w_cpa", cpa=words.egp(meta_cpa)) if meta_cpa else words.line("pr.w_nocpa", days=words.count_days(win3))
		if d["on_hold"]:
			why = words.joined([words.line("pr.w_old_cbo", would=would), ex_part, cpa_part], sep=", ")
		elif d["kind"] == "hold":
			parts = [ex_part, cpa_part]
			miss = []
			if not d["conds"]["extra_cost"]:
				miss.append(words.line("pr.c_extra", limit=words.egp(R.check_extra_cost_max)))
			if not d["conds"]["round"]:
				miss.append(words.line("pr.c_round"))
			if not d["conds"]["step_gap"]:
				miss.append(words.line("pr.c_step", days=words.count_days(R.step_gap_days)))
			why = words.joined(parts, sep=", ")
			if miss and (ex is None or ex <= R.hold_extra_cost_max):
				why = words.joined([why, words.line("pr.w_notmet", list=words.joined(miss, sep=", "))], sep="; ")
		else:
			why = words.joined([ex_part, cpa_part] if ex is not None else [words.line("pr.w_noextra"), cpa_part], sep=", ")
		tail = words.line("pr.budget_why", verdict=verdict, why=why, s_last=words.egp(s_last), s_prev=words.egp(s_prev), o_last=o_last, o_prev=o_prev, days=words.count_days(win3))
		now = words.egp(budget)
		if d["on_hold"]:
			at = R.old_cbo_budget
			note = words.line("pr.hold_ok") if abs(budget - at) < R.budget_round_step else words.line("pr.hold_off", at=words.egp(at))
			main_line = words.line("pr.hold_old", name=main["name"], at=words.egp(at), now=now, note=note)
			level = "info"
		elif abs(rec - budget) >= R.budget_round_step:
			tip = words.line("pr.step_tip") if d["kind"] == "up" else ""
			main_line = words.line("pr.set_budget", rec=words.egp(rec), verdict=verdict, now=now, tip=tip)
			level = "stop" if d["kind"] == "back" else "warn"
		else:
			main_line = words.line("pr.keep_budget", now=now, verdict=verdict)
			level = "info"
		budget_lines.append(row("budget:cbo", words.line("pr.budget_line", main=main_line, tail=tail), level, "budget", {
			"campaign": main["id"], "budget": budget, "recommended": rec, "verdict": d["kind"], "pct": d["pct"],
			"last_step": facts["last_step"].isoformat() if facts.get("last_step") else None,
		}))
		summary.update(
			budget=budget, rec=rec, verdict=d["kind"], pct=d["pct"], conds=d["conds"], extra_cost=ex, meta_cpa=meta_cpa,
			step_age=step_age, would_be=d["would_be"],
		)

	# ---- slot filtering (the evening run keeps the pauses and the day-7 reads only)
	if slot == "20":
		paid = [l for l in paid if l["key"].startswith(("pause:", "day7:"))]
		budget_lines = []
	if not paid:
		paid.append(row("paid:none", words.line("pr.paid_none"), "ok", "paid"))
	summary.update(counts={"paid": len(paid), "signals": len(signals), "budget": len(budget_lines)})
	return {"paid": paid, "signals": signals, "budget": budget_lines, "summary": summary}


# ------------------------------------------------------------------ the step memory


def track_step(prev: Mapping[str, Any] | None, campaign_id: str, budget: float, today: date) -> date | None:
	"""The day the CBO's budget last changed, from what the last budget line recorded (``campaign``, ``budget``,
	``last_step``): a budget that differs from the one last seen (same campaign) is a step made today."""
	if not prev or prev.get("campaign") != campaign_id:
		return None
	last = prev.get("last_step")
	try:
		last = date.fromisoformat(str(last)) if last else None
	except ValueError:
		last = None
	if f(prev.get("budget"), -1) != f(budget):
		return today
	return last
