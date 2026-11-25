"""The paid rulebook (``services/studio/paid_rulebook.py``): every fixed rule at, under and over its threshold, the lines
in both languages, and the lines of the day for a small account."""

from __future__ import annotations

import json
import re
import unittest
from datetime import date, timedelta
from pathlib import Path

from jarz_social.services.studio import paid_rulebook as rb
from jarz_social.services.studio import words

SEED = Path(__file__).resolve().parents[2].joinpath("jarz_studio", "seed", "rules.json")
R = rb.Rules({r["rule_key"]: r["default_value"] for r in json.loads(SEED.read_text(encoding="utf-8"))})
ARABIC = re.compile(r"[؀-ۿ]")

TODAY = date(2026, 11, 25)  # a Wednesday
SAT = date(2026, 11, 28)


def row(ad, day, spend=0.0, p=0, imp=0, clicks=0, atc=0, chat=0, v3=0, adset="S1", camp="C1"):
	return {
		"ad_id": ad, "adset_id": adset, "campaign_id": camp, "date": day, "spend": spend, "imp": imp, "clicks": clicks,
		"p": p, "atc": atc, "chat": chat, "v3": v3, "plays": v3,
	}


def en(line):
	return words.plain(line)


def ar(line):
	return words.render(line, "ar")


class TestRulesSeed(unittest.TestCase):
	def test_every_rule_the_rulebook_reads_is_in_the_seed(self):
		for key in rb.RULE_KEYS:
			self.assertIn(key, R, key)


class TestTestVerdict(unittest.TestCase):
	def test_the_early_cut_is_x_times_the_line_with_no_purchase(self):
		line = rb.early_cut_spend(R)
		self.assertEqual(line, 495)
		self.assertEqual(rb.test_verdict(R, 3, 8, 0, line - 1), "wait")
		self.assertEqual(rb.test_verdict(R, 3, 8, 0, line), "cut")
		self.assertEqual(rb.test_verdict(R, 3, 8, 1, line + 100), "wait")  # a purchase: never the early cut

	def test_the_day_4_fast_pass_needs_the_purchases_and_the_cost(self):
		self.assertEqual(rb.test_verdict(R, 3, 8, 10, 1000), "wait")  # day 3: too early
		self.assertEqual(rb.test_verdict(R, 4, 8, 10, 1450), "winner")  # 10 at 145
		self.assertEqual(rb.test_verdict(R, 4, 8, 10, 1460), "wait")  # 10 at 146: over the cost
		self.assertEqual(rb.test_verdict(R, 4, 8, 9, 900), "wait")  # 9 purchases: under the count
		self.assertEqual(rb.test_verdict(R, 5, 8, 10, 1450), "winner")

	def test_the_day_7_read_winner_again_and_off(self):
		self.assertEqual(rb.test_verdict(R, 7, 8, 7, 1050), "wait")  # day 7 is not the read; the read is the 8th calendar day
		self.assertEqual(rb.test_verdict(R, 8, 8, 7, 1050), "winner")  # 7 at 150
		self.assertEqual(rb.test_verdict(R, 8, 8, 7, 1057), "again")  # 7 at 151: over the winner cost, at or under 185
		self.assertEqual(rb.test_verdict(R, 8, 8, 6, 900), "again")  # under 1,000 spent: not tested yet
		self.assertEqual(rb.test_verdict(R, 8, 8, 6, 1000), "again")  # 6 at 167: 1+ purchase at or under 185
		self.assertEqual(rb.test_verdict(R, 8, 8, 6, 1110), "again")  # 6 at 185 exactly
		self.assertEqual(rb.test_verdict(R, 8, 8, 6, 1116), "off")  # 6 at 186
		self.assertEqual(rb.test_verdict(R, 8, 8, 0, 494), "again")  # spent too little to judge: one more round
		self.assertEqual(rb.test_verdict(R, 8, 8, 0, 495), "cut")  # the early cut applies on any day

	def test_the_verdict_shown_before_the_read(self):
		self.assertEqual(rb.pack_verdict(R, 6, 8, 7, 1050), "again")  # a day-7 winner still shows as one more round
		self.assertEqual(rb.pack_verdict(R, 7, 8, 7, 1050), "again")
		self.assertEqual(rb.pack_verdict(R, 8, 8, 7, 1050), "winner")
		self.assertEqual(rb.pack_verdict(R, 4, 8, 10, 1450), "winner")  # a fast pass is a winner at once
		self.assertEqual(rb.pack_verdict(R, 3, 8, 0, 600), "off")  # a cut shows as off
		self.assertEqual(rb.pack_verdict(R, 5, 8, 2, 1500), "off")  # at the read it would be off (2 at 750)

	def test_the_read_day_follows_the_rule(self):
		self.assertEqual(rb.read_day(R), 8)
		self.assertEqual(rb.read_day(rb.Rules({**R, "read_d7_offset": 6})), 7)


class TestDay4Look(unittest.TestCase):
	def m(self, **k):
		base = dict(spend=0, imp=0, purchases=0, atc=0, chats=0, cpa=None, cpm=None, hook=None, ctr=None, is_video=False)
		return {**base, **k}

	def test_nothing_before_day_4_or_after_the_read(self):
		hot = self.m(spend=600)
		self.assertIsNone(rb.test_check(R, 3, 8, hot))
		self.assertEqual(rb.test_check(R, 4, 8, hot), "pause")
		self.assertEqual(rb.test_check(R, 8, 8, hot), "pause")
		self.assertIsNone(rb.test_check(R, 9, 8, hot))

	def test_pause_at_the_early_cut_spend_only_with_no_purchase(self):
		self.assertIsNone(rb.test_check(R, 5, 8, self.m(spend=494)))
		self.assertEqual(rb.test_check(R, 5, 8, self.m(spend=495)), "pause")
		self.assertIsNone(rb.test_check(R, 5, 8, self.m(spend=900, purchases=1)))

	def test_hook_and_ctr_are_diagnostics_only(self):
		self.assertIsNone(rb.test_check(R, 5, 8, self.m(is_video=True, imp=1499, hook=10.0)))
		self.assertEqual(rb.test_check(R, 5, 8, self.m(is_video=True, imp=1500, hook=19.9)), "hook")
		self.assertIsNone(rb.test_check(R, 5, 8, self.m(is_video=True, imp=1500, hook=20.0)))
		self.assertIsNone(rb.test_check(R, 5, 8, self.m(is_video=False, imp=1999, ctr=0.1)))
		self.assertEqual(rb.test_check(R, 5, 8, self.m(imp=2000, ctr=0.79)), "ctr")
		self.assertIsNone(rb.test_check(R, 5, 8, self.m(imp=2000, ctr=0.8)))
		self.assertIsNone(rb.test_check(R, 5, 8, self.m(imp=2000, ctr=0.5, atc=1)))
		self.assertIsNone(rb.test_check(R, 5, 8, self.m(imp=2000, ctr=0.5, chats=1)))


class TestRetire(unittest.TestCase):
	def m(self, spend, purchases):
		return rb.metrics([row("A", TODAY, spend=spend, p=purchases)])

	def test_cost_per_purchase_over_the_limit_with_enough_spend(self):
		self.assertEqual(rb.retire_check(R, self.m(1900, 7), self.m(0, 0), None), "retire_cpp")  # 271
		self.assertEqual(rb.retire_check(R, self.m(1900, 8), self.m(0, 0), None), None)  # 237.5, shown as 238
		self.assertEqual(rb.retire_check(R, self.m(1920, 8), self.m(0, 0), None), None)  # 240 exactly: not over
		self.assertEqual(rb.retire_check(R, self.m(1928, 8), self.m(0, 0), None), "retire_cpp")  # 241
		self.assertIsNone(rb.retire_check(R, self.m(1899, 7), self.m(0, 0), None))  # 271, but under the spend line

	def test_spend_and_no_purchase(self):
		self.assertIsNone(rb.retire_check(R, self.m(1899, 0), self.m(0, 0), None))
		self.assertEqual(rb.retire_check(R, self.m(1900, 0), self.m(0, 0), None), "retire_none")

	def test_a_fall_alone_is_a_diagnostic_and_with_a_costly_week_it_retires(self):
		decay = ("hook", 30.0, 19.0)
		self.assertEqual(rb.retire_check(R, self.m(500, 5), self.m(220, 1), decay), "decay")  # 220: not above the line
		self.assertEqual(rb.retire_check(R, self.m(500, 5), self.m(221, 1), decay), "retire_decay")
		self.assertEqual(rb.retire_check(R, self.m(500, 5), self.m(0, 0), decay), "decay")  # no purchase this week: no cost to read
		self.assertIsNone(rb.retire_check(R, self.m(500, 5), self.m(221, 1), None))

	def test_the_cost_rule_wins_over_the_fall(self):
		self.assertEqual(rb.retire_check(R, self.m(2400, 8), self.m(300, 1), ("ctr", 2.0, 1.0)), "retire_cpp")

	def rows(self, first, days, key="hook"):
		out = []
		for i in range(days):
			d = first + timedelta(days=i)
			late = i >= days - 7
			v3 = (150 if late else 300) if key == "hook" else 0
			out.append(row("A", d, spend=100, p=1, imp=1000, clicks=(20 if late else 40), v3=v3))
		return out

	def test_decay_needs_age_impressions_and_a_third(self):
		yday = date(2026, 11, 24)
		old = self.rows(yday - timedelta(days=13), 14)
		self.assertEqual(rb.decay_of(R, old, yday)[0], "hook")  # first week 30%, last 15%
		young = self.rows(yday - timedelta(days=12), 13)
		self.assertIsNone(rb.decay_of(R, young, yday))  # first spend 12 days ago: not old enough
		thin = [dict(r, imp=100, v3=r["v3"] // 10) for r in old]
		self.assertIsNone(rb.decay_of(R, thin, yday))  # under 1,000 impressions a week
		self.assertIsNone(rb.decay_of(R, [], yday))

	def test_a_fall_of_exactly_a_third_counts_and_a_little_less_does_not(self):
		yday = date(2026, 11, 24)
		first = yday - timedelta(days=13)
		def build(last_v3):
			return [row("A", first + timedelta(days=i), spend=100, p=1, imp=1000, v3=300 if i < 7 else last_v3) for i in range(14)]
		self.assertIsNotNone(rb.decay_of(R, build(200), yday))  # 30% to 20%: exactly two thirds
		self.assertIsNone(rb.decay_of(R, build(201), yday))

	def test_a_link_ctr_fall_for_a_still(self):
		yday = date(2026, 11, 24)
		d = rb.decay_of(R, self.rows(yday - timedelta(days=13), 14, key="ctr"), yday)
		self.assertEqual((d[0], d[1], d[2]), ("ctr", 4.0, 2.0))

	def test_frequency_over_the_limit(self):
		self.assertFalse(rb.freq_flag(R, 3.0))
		self.assertTrue(rb.freq_flag(R, 3.01))
		self.assertFalse(rb.freq_flag(R, None))


class TestBudget(unittest.TestCase):
	def decide(self, **kw):
		base = dict(budget=2500, is_win=True, ex_cost=200, meta_cpa=150, step_age=3, round_live=True)
		return rb.budget_decision(R, **{**base, **kw})

	def test_the_four_step_sizes_from_the_cost_per_purchase(self):
		for cpa, pct in ((190, 30), (191, 20), (220, 20), (221, 0), (245, 0), (246, -25), (None, 0)):
			self.assertEqual(rb.step_tier(R, cpa), pct, cpa)

	def test_a_big_step_up_and_a_normal_one(self):
		d = self.decide(meta_cpa=190)
		self.assertEqual((d["kind"], d["pct"], d["rec"]), ("up", 30, 3250))
		d = self.decide(meta_cpa=200)
		self.assertEqual((d["kind"], d["pct"], d["rec"]), ("up", 20, 3000))

	def test_a_hold_and_a_step_back(self):
		d = self.decide(meta_cpa=230)
		self.assertEqual((d["kind"], d["rec"]), ("hold", 2500))
		d = self.decide(meta_cpa=250)
		self.assertEqual((d["kind"], d["pct"], d["rec"]), ("back", 25, 1880))  # 1875 to the nearest 10

	def test_the_step_up_needs_every_check(self):
		for kw in ({"ex_cost": 251}, {"ex_cost": None}, {"round_live": False}, {"step_age": 1}):
			d = self.decide(meta_cpa=200, **kw)
			self.assertEqual(d["kind"], "hold", kw)
		self.assertEqual(self.decide(meta_cpa=200, ex_cost=250)["kind"], "up")  # 250 or less
		self.assertEqual(self.decide(meta_cpa=200, step_age=2)["kind"], "up")  # two days is enough
		self.assertEqual(self.decide(meta_cpa=200, step_age=None)["kind"], "up")  # no step on record

	def test_an_extra_cost_over_300_steps_back_20_whatever_the_cost_per_purchase(self):
		d = self.decide(meta_cpa=150, ex_cost=301)
		self.assertEqual((d["kind"], d["pct"], d["rec"]), ("back", 20, 2000))
		self.assertEqual(self.decide(meta_cpa=150, ex_cost=300)["kind"], "hold")  # not over 300, but over the 250 the step needs

	def test_the_cap(self):
		d = self.decide(budget=8000, meta_cpa=150)
		self.assertEqual(d["rec"], 9000)  # 10,400 capped
		self.assertEqual(self.decide(budget=9000, meta_cpa=150)["rec"], 9000)

	def test_the_old_cbo_takes_no_step(self):
		d = self.decide(is_win=False, budget=700, meta_cpa=150)
		self.assertEqual((d["kind"], d["rec"], d["on_hold"], d["would_be"]), ("hold", 700, True, ("up", 30)))

	def test_the_extra_cost(self):
		self.assertIsNone(rb.extra_cost(R, 6000, 61))  # 20.33 orders a day: under the baseline of 20.6
		self.assertEqual(round(rb.extra_cost(R, 3 * 2376, 69)), 167)  # 400 more a day for 2.4 more orders


class TestStructure(unittest.TestCase):
	def camp(self, cid, name, budget=0, status="ACTIVE", created=date(2026, 11, 14)):
		return {"id": cid, "name": name, "status": status, "budget": budget, "created": created}

	def test_win_wins_over_a_newer_cbo_and_the_others_are_listed(self):
		got = rb.pick_campaigns([
			self.camp("1", "Old-Variations", 700, created=date(2026, 10, 1)),
			self.camp("2", "WIN – scale", 2500, created=date(2026, 11, 14)),
			self.camp("3", "Newest CBO", 900, created=date(2026, 11, 20)),
			self.camp("4", "TEST – creative rounds"), self.camp("5", "25.03 ABO"),
		])
		self.assertEqual((got["main"]["id"], got["test"]["id"], got["abo"]["id"]), ("2", "4", "5"))
		self.assertEqual(sorted(c["id"] for c in got["others"]), ["1", "3"])

	def test_without_a_win_the_newest_cbo_is_main_and_without_a_budget_there_is_none(self):
		got = rb.pick_campaigns([self.camp("1", "A", 700, created=date(2026, 10, 1)), self.camp("2", "B", 900, created=date(2026, 11, 2))])
		self.assertEqual(got["main"]["id"], "2")
		self.assertIsNone(rb.pick_campaigns([self.camp("1", "TEST x"), self.camp("2", "Paused", 500, status="PAUSED")])["main"])

	def test_the_step_memory(self):
		prev = {"campaign": "2", "budget": 2500, "last_step": "2026-11-20"}
		self.assertEqual(rb.track_step(prev, "2", 2500, TODAY), date(2026, 11, 20))
		self.assertEqual(rb.track_step(prev, "2", 3000, TODAY), TODAY)  # the budget changed since the last run
		self.assertIsNone(rb.track_step(prev, "9", 2500, TODAY))  # another campaign
		self.assertIsNone(rb.track_step(None, "2", 2500, TODAY))
		self.assertIsNone(rb.track_step({"campaign": "2", "budget": 2500, "last_step": None}, "2", 2500, TODAY))


def account(today=TODAY, **over):
	"""A small account: WIN with two live ads, a TEST campaign with a round on its day 5 and one on its day 8."""
	camps = [
		{"id": "C1", "name": "WIN – scale", "status": "ACTIVE", "budget": 2500.0, "created": date(2026, 11, 14)},
		{"id": "C2", "name": "TEST – creative rounds", "status": "ACTIVE", "budget": 0.0, "created": date(2026, 11, 1)},
		{"id": "C3", "name": "25.03 ABO", "status": "ACTIVE", "budget": 0.0, "created": date(2026, 3, 25)},
	]
	adsets = [
		{"id": "S1", "name": "WIN_R1", "campaign_id": "C1", "status": "ACTIVE", "budget": 0, "min_spend": 0, "learning": "SUCCESS", "start": date(2026, 11, 14), "created": date(2026, 11, 14)},
		{"id": "T5", "name": "R3-reels", "campaign_id": "C2", "status": "ACTIVE", "budget": 500, "min_spend": 0, "learning": "LEARNING", "start": today - timedelta(days=4), "created": today - timedelta(days=4)},
		{"id": "S3", "name": "25.03 set", "campaign_id": "C3", "status": "ACTIVE", "budget": 650, "min_spend": 0, "learning": "SUCCESS", "start": date(2026, 3, 25), "created": date(2026, 3, 25)},
		{"id": "T8", "name": "R2-stills", "campaign_id": "C2", "status": "ACTIVE", "budget": 500, "min_spend": 0, "learning": "FAIL", "start": today - timedelta(days=7), "created": today - timedelta(days=7)},
	]
	ads = [
		{"id": "W1", "name": "E08", "adset_id": "S1", "campaign_id": "C1", "status": "ACTIVE"},
		{"id": "W2", "name": "Mango reel", "adset_id": "S1", "campaign_id": "C1", "status": "ACTIVE"},
		{"id": "T5a", "name": "R3 reel A", "adset_id": "T5", "campaign_id": "C2", "status": "ACTIVE"},
		{"id": "T8a", "name": "R2 still A", "adset_id": "T8", "campaign_id": "C2", "status": "ACTIVE"},
		{"id": "T8b", "name": "R2 still B", "adset_id": "T8", "campaign_id": "C2", "status": "ACTIVE"},
		{"id": "A1", "name": "Old 25.03 reel", "adset_id": "S3", "campaign_id": "C3", "status": "ACTIVE"},
	]
	daily = []
	for i in range(1, 15):  # a steady WIN at 200 a purchase, yesterday back 14 days
		d = today - timedelta(days=i)
		daily.append(row("W1", d, spend=400, p=2, imp=20000, clicks=300, v3=5000, adset="S1", camp="C1"))
		daily.append(row("W2", d, spend=200, p=1, imp=10000, clicks=100, v3=2500, adset="S1", camp="C1"))
	for i in range(1, 8):
		daily.append(row("A1", today - timedelta(days=i), spend=100, p=1, imp=5000, clicks=50, adset="S3", camp="C3"))
	start5 = today - timedelta(days=4)
	for i in range(4):
		daily.append(row("T5a", start5 + timedelta(days=i), spend=150, p=0, imp=2000, clicks=40, v3=100, adset="T5", camp="C2"))
	start8 = today - timedelta(days=7)
	for i in range(7):
		daily.append(row("T8a", start8 + timedelta(days=i), spend=150, p=1, imp=1500, clicks=30, adset="T8", camp="C2"))
		daily.append(row("T8b", start8 + timedelta(days=i), spend=100, p=1, imp=1500, clicks=30, adset="T8", camp="C2"))
	acct = {today - timedelta(days=i): 2376.0 for i in range(1, 15)}  # the whole account, 400 a day over the baseline
	orders = {today - timedelta(days=i): 23 for i in range(1, 8)}  # 2.4 a day over the baseline: 167 per extra order
	facts = {
		"structure": True, "campaigns": camps, "adsets": adsets, "ads": ads, "daily": daily, "account_spend": acct, "orders": orders,
		"freq7": {"W1": 2.0, "W2": 3.4, "A1": 3.6}, "stock": [{"name": "Mango Cheesecake", "in_stock": True}], "stale": [], "last_step": None,
	}
	facts.update(over)
	return facts


def keys(lines):
	return [l["key"] for l in lines]


class TestDecide(unittest.TestCase):
	def run_day(self, today=TODAY, slot="08", **over):
		return rb.decide(today, R, account(today, **over), slot)

	def test_a_day_with_everything(self):
		out = self.run_day()
		paid, sig = keys(out["paid"]), keys(out["signals"])
		self.assertIn("pause:T5a", paid)  # 600 spent on day 5 with no purchase
		self.assertIn("day7:T8", paid)  # the round on its 8th calendar day
		self.assertEqual([k for k in paid if k.startswith("retire:")], [])  # W1 costs 150 a purchase
		self.assertIn("freq:W2", sig)  # 3.4 over 3.0
		self.assertNotIn("freq:W1", sig)
		self.assertEqual(en(next(l for l in out["signals"] if l["key"] == "freq:A1")["text"]), "25.03 ad Old 25.03 reel: frequency 3.6 in 7 days. Flag only, never touched.")
		self.assertEqual(next(l for l in out["signals"] if l["key"] == "freq:A1")["level"], "info")
		self.assertIn("learn:T8", sig)
		self.assertEqual({l["level"] for l in out["signals"] if l["key"] == "learn:T8"}, {"warn"})  # learning limited
		self.assertEqual({l["level"] for l in out["signals"] if l["key"] == "learn:T5"}, {"info"})
		self.assertIn("sig:extra-cost", sig)
		self.assertEqual(keys(out["budget"]), ["budget:cbo"])
		self.assertEqual([l["level"] for l in out["paid"] if l["key"] == "pause:T5a"], ["stop"])

	def test_the_day7_line_lists_the_ads_by_verdict(self):
		out = self.run_day()
		line = next(l for l in out["paid"] if l["key"] == "day7:T8")
		text = en(line["text"])
		self.assertIn("Test R2-stills, day-7 read", text)
		self.assertIn("R2 still A (7 purchases, 150 each)", text)  # 1050 / 7: a day-7 winner at exactly 150
		self.assertIn("R2 still B (7 purchases, 100 each)", text)
		self.assertIn("move to the CBO as one new ad set", text)

	def test_saturday_adds_the_round_line_and_other_days_do_not(self):
		self.assertIn("sat:round", keys(self.run_day(SAT)["paid"]))
		self.assertNotIn("sat:round", keys(self.run_day()["paid"]))
		self.assertIn("budget of 500", "budget of " + str(int(R.test_adset_budget)))
		self.assertIn("Saturday, before 10:00 Cairo", en(next(l for l in self.run_day(SAT)["paid"] if l["key"] == "sat:round")["text"]))

	def test_the_evening_run_keeps_the_pauses_and_the_day7_reads_and_no_budget_line(self):
		out = self.run_day(slot="20")
		self.assertEqual(sorted(keys(out["paid"])), ["day7:T8", "pause:T5a"])
		self.assertEqual(out["budget"], [])
		self.assertIn("sig:extra-cost", keys(out["signals"]))  # the signals are all there

	def test_an_empty_paid_list_says_so(self):
		facts = account(ads=[a for a in account()["ads"] if a["campaign_id"] == "C1"], adsets=[a for a in account()["adsets"] if a["campaign_id"] == "C1"])
		out = rb.decide(TODAY, R, facts)
		self.assertEqual(keys(out["paid"]), ["paid:none"])
		self.assertEqual(out["paid"][0]["level"], "ok")

	def test_a_retire_line_per_rule(self):
		facts = account()
		facts["daily"] += [row("W3", TODAY - timedelta(days=i), spend=150, p=0, imp=10000, adset="S1", camp="C1") for i in range(1, 15)]  # 2,100 spent, nothing bought
		facts["daily"] += [row("W4", TODAY - timedelta(days=i), spend=200, p=1, imp=10000, adset="S1", camp="C1") for i in range(1, 11)]  # 2,000 at 200
		facts["daily"] += [row("W5", TODAY - timedelta(days=i), spend=200, p=1 if i % 3 == 0 else 0, imp=10000, adset="S1", camp="C1") for i in range(1, 15)]  # 2,800 over 4 = 700 each
		facts["ads"] += [{"id": i, "name": "ad " + i, "adset_id": "S1", "campaign_id": "C1", "status": "ACTIVE"} for i in ("W3", "W4", "W5")]
		out = rb.decide(TODAY, R, facts)
		retire = {l["key"]: en(l["text"]) for l in out["paid"] if l["key"].startswith("retire:")}
		self.assertEqual(sorted(retire), ["retire:W3", "retire:W5"])  # W4: 200 a purchase is under the limit of 240
		self.assertEqual(retire["retire:W3"], "Retire ad W3: 2,100 spent in 14 days, no purchase")
		self.assertTrue(retire["retire:W5"].startswith("Retire ad W5: 700 per purchase over 2,800 spent (14 days), limit 240 over 1,900"))
		self.assertEqual({l["level"] for l in out["paid"] if l["key"].startswith("retire:")}, {"stop"})

	def test_a_paused_ad_is_never_judged(self):
		facts = account()
		facts["ads"] = [dict(a, status="PAUSED") for a in facts["ads"]]
		out = rb.decide(TODAY, R, facts)
		self.assertEqual(keys(out["paid"]), ["day7:T8"])  # the round is still read; it lists no ad
		self.assertIn("no active ads", en(out["paid"][0]["text"]))
		self.assertEqual([k for k in keys(out["signals"]) if k.startswith(("freq:W", "hook", "ctr", "decay"))], [])

	def test_a_minimum_left_on_an_ad_set_is_flagged(self):
		facts = account()
		facts["adsets"][0]["min_spend"] = 200.0
		self.assertIn("min:S1", keys(rb.decide(TODAY, R, facts)["signals"]))

	def test_no_round_and_no_test_campaign(self):
		facts = account()
		facts["adsets"] = [a for a in facts["adsets"] if a["campaign_id"] != "C2"]
		self.assertIn("sig:no-round", keys(rb.decide(TODAY, R, facts)["signals"]))
		facts["campaigns"] = [c for c in facts["campaigns"] if c["id"] != "C2"]
		self.assertIn("sig:no-test-campaign", keys(rb.decide(TODAY, R, facts)["signals"]))


class TestExtraCostLines(unittest.TestCase):
	def level(self, orders_a_day, spend_a_day, **over):
		facts = account(**over)
		if "orders" not in over:
			facts["orders"] = {TODAY - timedelta(days=i): orders_a_day for i in range(1, 8)}
		facts["account_spend"] = {TODAY - timedelta(days=i): spend_a_day for i in range(1, 8)}
		out = rb.decide(TODAY, R, facts)
		line = next(l for l in out["signals"] if l["key"] == "sig:extra-cost")
		return line["level"], en(line["text"])

	def test_ok_hold_back_and_none(self):
		self.assertEqual(self.level(26, 3076)[0], "ok")  # 1,100 over for 5.4 more orders: 204
		lvl, text = self.level(23, 2376)
		self.assertEqual((lvl, text), ("ok", "Cost per extra order is 167 (250 or less)."))
		lvl, text = self.level(22, 2361)  # 385 over for 1.4 more orders: 275
		self.assertEqual((lvl, text), ("warn", "Cost per extra order is 275 (over 250). Hold the ramp."))
		lvl, text = self.level(22, 2431)  # 455 over for 1.4 more orders: 325
		self.assertEqual((lvl, text), ("stop", "Cost per extra order is 325 (over 300). Step the ramp back."))
		lvl, text = self.level(20, 2000)
		self.assertEqual(lvl, "warn")
		self.assertTrue(text.startswith("No extra orders: website orders 60 in the last 3 days vs 60 in the 3 days before"), text)

	def test_the_limits_are_the_rules(self):
		rb_rules = rb.Rules({**R, "check_extra_cost_max": 300})
		facts = account()
		facts["orders"] = {TODAY - timedelta(days=i): 22 for i in range(1, 8)}
		facts["account_spend"] = {TODAY - timedelta(days=i): 2361 for i in range(1, 8)}
		line = next(l for l in rb.decide(TODAY, rb_rules, facts)["signals"] if l["key"] == "sig:extra-cost")
		self.assertEqual(line["level"], "ok")  # 275 is within a limit of 300

	def test_orders_that_could_not_be_read_are_said_not_guessed(self):
		lvl, text = self.level(0, 0, orders=None)
		self.assertEqual(lvl, "warn")
		self.assertIn("could not be read from ERPNext", text)

	def test_empty_data_is_no_extra_orders(self):
		facts = account(orders={}, account_spend={}, daily=[], ads=[])
		out = rb.decide(TODAY, R, facts)
		self.assertEqual(en(next(l for l in out["signals"] if l["key"] == "sig:extra-cost")["text"]).split(":")[0], "No extra orders")


class TestBudgetLine(unittest.TestCase):
	def line(self, **over):
		out = rb.decide(TODAY, R, account(**over))
		return out["budget"][0]

	def test_a_step_up_is_set_with_the_tip(self):
		l = self.line(last_step=TODAY - timedelta(days=3))
		text = en(l["text"])
		self.assertTrue(text.startswith("Set the CBO budget to 3,000 EGP/day today (STEP UP 20%). Now 2,500."), text)
		self.assertIn("Do it before 10:00 Cairo", text)
		self.assertEqual((l["level"], l["ids"]["verdict"], l["ids"]["recommended"]), ("warn", "up", 3000))

	def test_a_recent_step_holds_and_says_what_was_not_met(self):
		l = self.line(last_step=TODAY - timedelta(days=1))
		text = en(l["text"])
		self.assertTrue(text.startswith("Keep the CBO budget at 2,500 EGP/day today (HOLD)."), text)
		self.assertIn("not met: last step at least 2 days ago", text)
		self.assertEqual(l["level"], "info")

	def test_no_line_without_a_cbo_with_a_budget(self):
		facts = account()
		facts["campaigns"][0]["budget"] = 0.0
		out = rb.decide(TODAY, R, facts)
		self.assertEqual(out["budget"], [])
		self.assertIn("sig:no-cbo", keys(out["signals"]))

	def test_an_account_not_synced_yet_says_so_and_skips_the_structure_lines(self):
		out = rb.decide(TODAY, R, account(structure=False, campaigns=[], adsets=[]))
		self.assertIn("sig:structure-na", keys(out["signals"]))
		self.assertEqual(out["budget"], [])
		self.assertNotIn("sig:no-cbo", keys(out["signals"]))
		self.assertNotIn("sig:no-test-campaign", keys(out["signals"]))
		self.assertIn("sig:extra-cost", keys(out["signals"]))  # needs no structure

	def test_the_old_cbo_alone_is_held(self):
		facts = account()
		facts["campaigns"][0]["name"] = "Old-Variations-videos"
		facts["campaigns"][0]["budget"] = 700.0
		l = rb.decide(TODAY, R, facts)["budget"][0]
		self.assertTrue(en(l["text"]).startswith("Hold Old-Variations-videos at 700 EGP/day (the old CBO takes no steps and no new ads). Now 700. Do not change it."))
		facts["campaigns"][0]["budget"] = 800.0
		self.assertIn("It is not 700: check with Abdelrahman.", en(rb.decide(TODAY, R, facts)["budget"][0]["text"]))


class TestNotAvailable(unittest.TestCase):
	def test_frequency_and_stock_are_one_honest_line_each(self):
		out = rb.decide(TODAY, R, account(freq7=None, stock=None))
		sig = {l["key"]: l for l in out["signals"]}
		self.assertEqual(sig["sig:freq-na"]["level"], "info")
		self.assertIn("Frequency over 7 days is not in the Meta sync yet", en(sig["sig:freq-na"]["text"]))
		self.assertEqual(sig["sig:mango"]["level"], "info")
		self.assertIn("not available", en(sig["sig:mango"]["text"]))
		self.assertEqual(len([k for k in keys(out["signals"]) if k == "sig:freq-na"]), 1)  # once, not per ad
		self.assertEqual([k for k in sig if k.startswith("freq:")], [])

	def test_stock_when_the_server_can_say(self):
		out = rb.decide(TODAY, R, account(stock=[{"name": "Mango Cheesecake", "in_stock": False}]))
		l = next(l for l in out["signals"] if l["key"] == "sig:mango")
		self.assertEqual((l["level"], en(l["text"])), ("stop", "Mango is out of stock (Mango Cheesecake) while 1 Mango ad(s) are live. Pause them."))
		out = rb.decide(TODAY, R, account(stock=[{"name": "Mango Cheesecake", "in_stock": False}], ads=[a for a in account()["ads"] if "Mango" not in a["name"]]))
		self.assertEqual(next(l for l in out["signals"] if l["key"] == "sig:mango")["level"], "info")

	def test_stale_data_is_a_warning_naming_what(self):
		out = rb.decide(TODAY, R, account(stale=[words.line("pr.stale_ads", day="2026-11-22"), words.line("pr.stale_orders")]))
		l = next(l for l in out["signals"] if l["key"] == "sig:stale")
		self.assertEqual(l["level"], "warn")
		self.assertEqual(en(l["text"]), "Some data could not be pulled, treat these lines as stale: Meta ad numbers (last synced day: 2026-11-22), website orders.")


class TestWords(unittest.TestCase):
	def every_line(self):
		facts = account(last_step=TODAY - timedelta(days=3), stale=[words.line("pr.stale_ads", day="2026-11-22")])
		facts["adsets"][0]["min_spend"] = 150.0
		facts["daily"] += [row("W3", TODAY - timedelta(days=i), spend=150, p=0, imp=10000, adset="S1", camp="C1") for i in range(1, 15)]
		facts["ads"].append({"id": "W3", "name": "dead ad", "adset_id": "S1", "campaign_id": "C1", "status": "ACTIVE"})
		for r in facts["daily"]:  # a video with a falling hook, a still with a falling CTR
			if r["ad_id"] == "W1" and r["date"] >= TODAY - timedelta(days=7):
				r["v3"] = 100
		out = rb.decide(SAT, R, facts)
		out2 = rb.decide(TODAY, R, account(freq7=None, stock=None, orders=None))
		facts3 = account(stock=[{"name": "Mango Cheesecake", "in_stock": False}])
		facts3["campaigns"][0]["name"] = "Old CBO"
		facts3["daily"] += [row("T5a", TODAY, spend=10, imp=2000, clicks=10, adset="T5", camp="C2")]
		return out["paid"] + out["signals"] + out["budget"] + out2["signals"] + rb.decide(TODAY, R, facts3)["signals"] + rb.decide(TODAY, R, facts3)["budget"]

	def test_every_line_reads_in_both_languages_with_nothing_left_unfilled(self):
		lines = self.every_line()
		self.assertGreater(len(lines), 15)
		for l in lines:
			text_en, text_ar = en(l["text"]), ar(l["text"])
			self.assertNotRegex(text_en, r"[{}]", l["key"])
			self.assertNotRegex(text_ar, r"[{}]", l["key"])
			self.assertRegex(text_ar, ARABIC, l["key"])
			self.assertIn(l["level"], ("stop", "warn", "info", "ok"), l["key"])
			self.assertIn(l["section"], ("paid", "signals", "budget"))
			self.assertEqual(l["owner"], "Abdelrahman")
			self.assertEqual(l["ids"]["route"], "/paid")

	def test_arabic_uses_the_jineeh_for_money_and_western_digits(self):
		out = rb.decide(TODAY, R, account(last_step=TODAY - timedelta(days=3)))
		budget = ar(out["budget"][0]["text"])
		self.assertIn("جنيه", budget)
		self.assertIn("3,000", budget)
		self.assertNotRegex(budget, r"[٠-٩]")
		pause = ar(next(l for l in out["paid"] if l["key"] == "pause:T5a")["text"])
		self.assertEqual(pause, f"وقّف {words.FSI}R3 reel A{words.PDI}: اتصرف 600 جنيه ومفيش ولا عملية شراء")  # the English name is isolated

	def test_arabic_plurals_of_the_purchase_counts(self):
		out = rb.decide(TODAY, R, account())
		text = ar(next(l for l in out["paid"] if l["key"] == "day7:T8")["text"])
		self.assertIn("7 عمليات شراء", text)

	def test_a_line_survives_being_stored_and_read_back_in_arabic(self):
		from jarz_social.services.studio import stored_lines

		for l in self.every_line():
			text, key, params = stored_lines.pack(l["text"])
			self.assertIsNotNone(key, l["key"])  # nothing is stored as bare English
			back = stored_lines.unpack(key, params, text)
			self.assertEqual(str(back), str(l["text"]), l["key"])
			self.assertEqual(words.render(back, "ar"), ar(l["text"]), l["key"])


if __name__ == "__main__":
	unittest.main()
