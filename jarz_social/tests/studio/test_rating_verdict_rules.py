"""Studio Rating, Verdict, Gate Check and Creative Reading rules."""

import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import gate_checks, ratings, readings, verdicts


class TestRatings(unittest.TestCase):
	def test_exactly_one_target(self):
		self.assertEqual(ratings.target_errors("V-1", None), [])
		self.assertEqual(ratings.target_errors(None, "A-1"), [])
		self.assertTrue(ratings.target_errors(None, None))
		self.assertTrue(ratings.target_errors("V-1", "A-1"))
		self.assertTrue(ratings.target_errors("", "  "))

	def test_name(self):
		self.assertEqual(ratings.rating_name("PC-1-v2", None, "ali"), "PC-1-v2::ali")
		self.assertEqual(ratings.rating_name(None, "AST-0000001", "reem"), "AST-0000001::reem")
		with self.assertRaises(ValueError):
			ratings.rating_name("a", "b", "ali")

	def test_score_range(self):
		for s in (1, 2, 3, 4, 5):
			self.assertEqual(ratings.score_errors(s), [])
		for s in (0, 6, -1, None, "x"):
			self.assertTrue(ratings.score_errors(s), s)

	def test_own_rating_only(self):
		self.assertEqual(ratings.owner_errors("ali", "ali", False), [])
		self.assertTrue(ratings.owner_errors("reem", "ali", False))
		self.assertTrue(ratings.owner_errors("ali", None, False))
		self.assertEqual(ratings.owner_errors("reem", None, True), [])  # importer

	def test_new_rating_needs_open_target(self):
		self.assertTrue(ratings.open_errors(True, 0, False))
		self.assertEqual(ratings.open_errors(True, 1, False), [])
		self.assertEqual(ratings.open_errors(False, 0, False), [])  # edit of an existing one
		self.assertEqual(ratings.open_errors(True, 0, True), [])

	def test_identity_cannot_change(self):
		b = {"version": "V-1", "asset": None, "person": "ali"}
		self.assertEqual(ratings.identity_change_errors(b, dict(b)), [])
		self.assertTrue(ratings.identity_change_errors(b, {**b, "person": "reem"}))
		self.assertTrue(ratings.identity_change_errors(b, {**b, "version": "V-2"}))

	def test_stats(self):
		self.assertEqual(ratings.rating_stats([])["n"], 0)
		one = ratings.rating_stats([4])
		self.assertEqual((one["n"], one["avg"], one["sd"]), (1, 4.0, 0.0))
		two = ratings.rating_stats([2, 4])
		self.assertEqual(two["avg"], 3.0)
		self.assertAlmostEqual(two["sd"], 1.0)  # population sd
		self.assertEqual(ratings.rating_stats([1, 1, 5, 9, 0])["dist"], [2, 0, 0, 0, 1])  # out of range ignored


class TestVerdicts(unittest.TestCase):
	def ok(self, **kw):
		d = {"piece": "PC-1", "phase": "script", "verdict": "RUN", "sell": 4.2, "pct": 80}
		d.update(kw)
		return d

	def test_valid(self):
		self.assertEqual(verdicts.verdict_errors(self.ok(), None), [])

	def test_final_needs_version(self):
		self.assertTrue(verdicts.verdict_errors(self.ok(phase="final"), None))
		self.assertEqual(verdicts.verdict_errors(self.ok(phase="final", version="PC-1-v1"), "PC-1"), [])

	def test_script_has_no_version(self):
		self.assertTrue(verdicts.verdict_errors(self.ok(version="PC-1-v1"), "PC-1"))

	def test_version_must_belong_to_piece(self):
		self.assertTrue(verdicts.verdict_errors(self.ok(phase="final", version="PC-2-v1"), "PC-2"))

	def test_values(self):
		for label in ("RUN", "FIX", "DROP", "BLOCKED"):
			self.assertEqual(verdicts.verdict_errors(self.ok(verdict=label, fixes=("0-3 s: cut",)), None), [])
		self.assertTrue(verdicts.verdict_errors(self.ok(verdict="MAYBE"), None))
		self.assertTrue(verdicts.verdict_errors(self.ok(verdict=""), None))

	def test_fix_needs_a_fix_line_or_what_stops_it(self):
		self.assertTrue(verdicts.verdict_errors(self.ok(verdict="FIX"), None))
		self.assertTrue(verdicts.verdict_errors(self.ok(verdict="FIX", fixes=("", "  ")), None))
		self.assertEqual(verdicts.verdict_errors(self.ok(verdict="FIX", fixes=("3 s: shorter",)), None), [])
		self.assertEqual(verdicts.verdict_errors(self.ok(verdict="FIX", stops="No hook in the first second."), None), [])
		# the importer carries old item labels with no lines
		self.assertEqual(verdicts.verdict_errors(self.ok(verdict="FIX"), None, importing=True), [])
		# other verdicts need no fix line
		self.assertEqual(verdicts.verdict_errors(self.ok(verdict="DROP"), None), [])

	def test_sell_is_optional(self):
		"""4.7: sell is a Float 1 to 5, not required (a BLOCKED script verdict has none). A Float with no value
		reads 0, which is "not set", not a score."""
		for blank_sell in (None, "", 0, 0.0):
			self.assertEqual(verdicts.verdict_errors(self.ok(sell=blank_sell, verdict="BLOCKED"), None), [])
			self.assertEqual(verdicts.verdict_errors(self.ok(sell=blank_sell, phase="final", version="PC-1-v1"), "PC-1"), [])
		self.assertTrue(verdicts.verdict_errors(self.ok(sell=6), None))

	def test_legacy_label_allows_empty_verdict(self):
		self.assertEqual(verdicts.verdict_errors(self.ok(verdict="", legacy_label="Hold"), None), [])

	def test_ranges(self):
		self.assertTrue(verdicts.verdict_errors(self.ok(sell=0.5), None))
		self.assertTrue(verdicts.verdict_errors(self.ok(sell=5.5), None))
		self.assertTrue(verdicts.verdict_errors(self.ok(pct=101), None))
		self.assertTrue(verdicts.verdict_errors(self.ok(pct=-1), None))

	def test_immutable_except_stale(self):
		b = {"piece": "PC-1", "verdict": "RUN", "why": "x", "stale": 0, "fixes": ("a",)}
		self.assertEqual(verdicts.change_errors(b, {**b, "stale": 1}), [])
		self.assertTrue(verdicts.change_errors(b, {**b, "verdict": "DROP"}))
		self.assertTrue(verdicts.change_errors(b, {**b, "why": "y"}))
		self.assertTrue(verdicts.change_errors(b, {**b, "fixes": ("a", "b")}))
		self.assertTrue(verdicts.change_errors({**b, "stale": 1}, {**b, "stale": 0}))

	def test_latest_by_judged_on_then_creation(self):
		rows = [
			{"name": "a", "judged_on": "2026-11-01", "creation": "2026-11-01 09:00"},
			{"name": "b", "judged_on": "2026-11-05", "creation": "2026-11-05 08:00"},
			{"name": "c", "judged_on": "2026-11-05", "creation": "2026-11-05 10:00"},
		]
		self.assertEqual(verdicts.latest(rows)["name"], "c")
		self.assertIsNone(verdicts.latest([]))


class TestGateChecks(unittest.TestCase):
	def test_attestation_keys(self):
		for key in ("voice_en", "voice_ar", "facts", "type"):
			self.assertEqual(gate_checks.gate_check_errors({"kind": "attest", "check_key": key, "ok": 1}), [])
		self.assertTrue(gate_checks.gate_check_errors({"kind": "attest", "check_key": "all", "ok": 1}))

	def test_run_covers_all(self):
		self.assertEqual(gate_checks.gate_check_errors({"kind": "run", "check_key": "all", "ok": 1}), [])
		self.assertTrue(gate_checks.gate_check_errors({"kind": "run", "check_key": "facts", "ok": 1}))

	def test_failure_needs_detail(self):
		self.assertTrue(gate_checks.gate_check_errors({"kind": "attest", "check_key": "facts", "ok": 0}))
		self.assertEqual(
			gate_checks.gate_check_errors({"kind": "attest", "check_key": "facts", "ok": 0, "detail": "HOLD claim"}), []
		)

	def test_caption_hash(self):
		a = gate_checks.caption_hash("hello   world\n")
		self.assertEqual(a, gate_checks.caption_hash("hello world"))
		self.assertRegex(a, r"^[0-9a-f]{12}$")
		self.assertNotEqual(a, gate_checks.caption_hash("hello"))
		self.assertEqual(gate_checks.gate_check_errors(
			{"kind": "attest", "check_key": "facts", "ok": 1, "caption_hash": "zz"}), ["The caption hash is 12 hex characters."])


class TestReadings(unittest.TestCase):
	def test_name(self):
		self.assertEqual(readings.reading_name("PC-1-v1", None), "PC-1-v1::read")
		self.assertEqual(readings.reading_name(None, "AST-1"), "AST-1::read")

	def test_one_target(self):
		self.assertTrue(readings.reading_errors({"version": None, "asset": None}))
		self.assertTrue(readings.reading_errors({"version": "a", "asset": "b"}))
		self.assertEqual(readings.reading_errors({"version": "a"}), [])

	def test_json_lists(self):
		self.assertEqual(readings.reading_errors({"version": "a", "prices_json": "[120, 160.5]"}), [])
		self.assertTrue(readings.reading_errors({"version": "a", "prices_json": '["x"]'}))
		self.assertTrue(readings.reading_errors({"version": "a", "prices_json": "{}"}))
		self.assertTrue(readings.reading_errors({"version": "a", "claims_json": "not json"}))
		self.assertEqual(readings.reading_errors({"version": "a", "claims_json": '["low sugar"]'}), [])
		self.assertTrue(readings.reading_errors({"version": "a", "date_words_json": "[1]"}))

	def test_label(self):
		self.assertTrue(readings.reading_errors({"version": "a", "label": "blue"}))
		self.assertEqual(readings.reading_errors({"version": "a", "label": "old"}), [])


if __name__ == "__main__":
	unittest.main()
