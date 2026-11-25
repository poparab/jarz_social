"""The WIN / AGAIN / RETIRE call, the read windows and the numbers window of an ad, at the edges of their rules.
Pure (no site) except the last class, which reads the thresholds from rule rows."""

from __future__ import annotations

import unittest
from datetime import date, datetime

from jarz_social.services.studio import paid, paid_api
from jarz_social.services.studio.wire import paid as paid_wire
from jarz_social.tests.studio._paid_world import SEED, seed_rules

RULES = seed_rules()
D7 = date(2026, 11, 25)


def call(spend, buys, state="Testing", today=D7, rules=RULES):
	return paid.verdict_call(state, {"spend": spend, "purchases": buys}, D7, today, rules)


class TestVerdictCall(unittest.TestCase):
	def test_every_rule_the_call_reads_is_in_the_seed(self):
		self.assertEqual(set(RULES), set(paid.RULE_KEYS))
		self.assertEqual(RULES["winner_max_cpp"], 150.0)

	def test_winner_edges_at_day_7(self):
		self.assertEqual(call(1050, 7)[0], "WIN")  # 7 purchases at exactly 150
		self.assertEqual(call(1057, 7)[0], "AGAIN")  # 151: over 150, at or under 185
		self.assertEqual(call(1050, 6)[0], "AGAIN")  # 6 purchases: not a winner

	def test_again_and_off_edges(self):
		self.assertEqual(call(999, 0)[0], "AGAIN")  # under 1,000: not tested yet, never off
		self.assertEqual(call(1000, 0)[0], "RETIRE")  # at 1,000 with no purchase: off
		self.assertEqual(call(1850, 10)[0], "AGAIN")  # exactly 185
		self.assertEqual(call(1851, 10)[0], "RETIRE")  # above 185
		self.assertEqual(call(1000, 1)[0], "RETIRE")  # 1,000 for one purchase is above 185

	def test_fast_pass_edges_before_day_7(self):
		early = date(2026, 11, 22)
		self.assertEqual(call(1450, 10, today=early)[0], "WIN")  # 10 at exactly 145
		self.assertIsNone(call(1451, 10, today=early)[0])  # 145.1: keep reading
		self.assertIsNone(call(1305, 9, today=early)[0])  # 9 purchases: not enough

	def test_cut_before_day_7_at_three_times_the_line(self):
		early = date(2026, 11, 22)
		self.assertEqual(call(495, 0, today=early)[0], "RETIRE")  # 3 x 165
		self.assertIsNone(call(494, 0, today=early)[0])
		self.assertIsNone(call(900, 1, today=early)[0])  # one purchase: not cut early

	def test_before_day_7_the_hint_only_says_where_it_stands(self):
		_call, text, level = call(700, 3, today=date(2026, 11, 22))
		self.assertEqual(level, "info")
		self.assertIn("3 purchases at 233 EGP", text)

	def test_retire_edges_for_any_running_ad(self):
		self.assertEqual(call(1900, 7, state="In scale")[0], "RETIRE")  # 271 over 1,900
		self.assertIsNone(call(1899, 7, state="In scale")[0])  # under the spend line
		self.assertIsNone(call(1920, 8, state="In scale")[0])  # exactly 240 is not above 240
		self.assertEqual(call(1928, 8, state="Winner")[0], "RETIRE")  # 241
		self.assertEqual(call(1900, 0, state="In scale")[0], "RETIRE")  # no purchase over 1,900

	def test_off_queued_and_no_numbers_say_nothing(self):
		self.assertEqual(call(5000, 0, state="Off"), (None, None, None))
		self.assertEqual(call(5000, 0, state="Queued"), (None, None, None))
		self.assertEqual(paid.verdict_call("Testing", None, D7, D7, RULES), (None, None, None))

	def test_levels(self):
		self.assertEqual(call(1050, 7)[2], "info")
		self.assertEqual(call(500, 1)[2], "warn")
		self.assertEqual(call(2000, 5)[2], "stop")


class TestReadDueAndWindow(unittest.TestCase):
	D4 = date(2026, 11, 21)

	def due(self, state, set_at, today):
		return paid_api.read_due(state, set_at, self.D4, D7, today)

	def test_d4_then_d7(self):
		self.assertIsNone(self.due("", None, date(2026, 11, 20)))
		self.assertEqual(self.due("", None, self.D4), "d4")
		self.assertEqual(self.due("Testing", None, date(2026, 11, 24)), "d4")
		self.assertEqual(self.due("Testing", None, D7), "d7")

	def test_a_state_set_before_d7_is_read_again_at_d7(self):
		self.assertIsNone(self.due("Testing", datetime(2026, 11, 22, 10), date(2026, 11, 24)))
		self.assertEqual(self.due("Testing", datetime(2026, 11, 22, 10), D7), "d7")
		self.assertIsNone(self.due("One more round", datetime(2026, 11, 25, 9), D7))

	def test_other_states_and_no_round_are_never_due(self):
		for s in ("Winner", "Off", "In scale", "Queued"):
			self.assertIsNone(self.due(s, None, D7))
		self.assertIsNone(paid_api.read_due("Testing", None, None, None, D7, in_round=False))

	def test_window(self):
		launch = date(2026, 11, 18)
		self.assertEqual(paid_api.window_of("Testing", launch, D7, date(2026, 11, 22)), (launch, date(2026, 11, 22)))
		self.assertEqual(paid_api.window_of("Testing", launch, D7, date(2026, 12, 2)), (launch, D7))
		self.assertIsNone(paid_api.window_of("Testing", date(2026, 11, 28), date(2026, 12, 5), date(2026, 11, 25)))
		self.assertEqual(paid_api.window_of("In scale", date(2026, 11, 12), D7, date(2026, 11, 25)), (date(2026, 11, 12), date(2026, 11, 25)))
		self.assertEqual(paid_api.window_of("Winner", date(2026, 10, 1), D7, date(2026, 11, 25))[0], date(2026, 11, 12))


class TestNumbersWire(unittest.TestCase):
	def test_no_purchase_or_impression_gives_null_ratios(self):
		out = paid_wire.numbers(date(2026, 11, 18), date(2026, 11, 20), {"spend": 120.4})
		self.assertEqual((out["spend"], out["purchases"], out["cpa"], out["ctr"], out["frequency"], out["hold3"]), (120, 0, None, None, None, None))

	def test_seed_still_holds_the_offsets(self):
		self.assertEqual({r["rule_key"]: r["default_value"] for r in SEED}["read_d4_offset"], 3)


if __name__ == "__main__":
	unittest.main()
