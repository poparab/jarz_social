"""Studio Idea and Studio Piece field rules (services.studio.content)."""

import unittest
from datetime import date

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import content


class TestStages(unittest.TestCase):
	def test_nine_stages_in_order(self):
		self.assertEqual(
			content.STAGES,
			("Idea", "Script", "To shoot", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read"),
		)

	def test_unknown_stage_refused(self):
		self.assertTrue(content.stage_value_errors("Parked"))
		self.assertTrue(content.stage_value_errors(None))
		self.assertFalse(content.stage_value_errors("In review"))

	def test_hook_refuses_typed_stage_move(self):
		self.assertTrue(content.stage_write_errors("Idea", "Script", False, False, False))

	def test_hook_allows_unchanged_stage(self):
		self.assertFalse(content.stage_write_errors("Script", "Script", False, False, False))

	def test_hook_allows_service_and_importer(self):
		self.assertFalse(content.stage_write_errors("Idea", "Script", False, True, False))
		self.assertFalse(content.stage_write_errors(None, "Approved", True, False, True))

	def test_new_piece_starts_at_idea(self):
		self.assertFalse(content.stage_write_errors(None, "Idea", True, False, False))
		self.assertTrue(content.stage_write_errors(None, "Approved", True, False, False))

	def test_hook_refuses_bad_value_even_for_service(self):
		self.assertTrue(content.stage_write_errors("Idea", "Nonsense", False, True, True))


class TestUseAndFormat(unittest.TestCase):
	def test_blank_use_is_fine(self):
		self.assertEqual(content.conflicts_of("reel", ""), [])
		self.assertEqual(content.conflicts_of("story", None), [])

	def test_story_needs_stories_only(self):
		self.assertTrue(content.conflicts_of("story", "Feed only"))
		self.assertEqual(content.conflicts_of("story", "Stories only"), [])

	def test_stories_only_needs_story(self):
		self.assertTrue(content.conflicts_of("reel", "Stories only"))

	def test_paid_only_static_or_carousel(self):
		self.assertEqual(content.conflicts_of("static", "Paid only"), [])
		self.assertEqual(content.conflicts_of("carousel", "Paid only"), [])
		self.assertTrue(content.conflicts_of("reel", "Paid only"))
		self.assertTrue(content.conflicts_of("trial", "Paid only"))

	def test_trial_use_reel_or_trial_only(self):
		for use in ("Trial only", "Trial + paid"):
			self.assertEqual(content.conflicts_of("reel", use), [])
			self.assertEqual(content.conflicts_of("trial", use), [])
			self.assertTrue(content.conflicts_of("static", use))

	def test_level(self):
		self.assertEqual(content.level_errors(None), [])
		self.assertEqual(content.level_errors(0), [])
		self.assertEqual(content.level_errors(3), [])
		self.assertTrue(content.level_errors(6))
		self.assertTrue(content.level_errors(-1))
		self.assertTrue(content.level_errors("x"))


class TestPieceRules(unittest.TestCase):
	def test_launch_must_be_root_launch(self):
		self.assertEqual(content.launch_errors("launch", None), [])
		self.assertTrue(content.launch_errors("hero_window", None))
		self.assertTrue(content.launch_errors("launch", "MOM-00001"))

	def test_duplicate_flavours(self):
		self.assertEqual(content.duplicate_flavours(["a", "b"]), [])
		self.assertEqual(len(content.duplicate_flavours(["a", "b", "a", "a"])), 1)
		self.assertEqual(content.duplicate_flavours([None, "", None]), [])

	def test_parked_pair_needs_reason(self):
		self.assertEqual(content.parked_errors("waiting for a shoot", "ali", None), [])
		self.assertEqual(content.parked_errors("", None, None), [])
		self.assertTrue(content.parked_errors("", "ali", None))
		self.assertTrue(content.parked_errors("  ", None, "2026-11-25"))

	def test_a_rejected_piece_keeps_its_waiver(self):
		# Rejected is terminal and outside the path: rejecting a migrated piece must not trip the waiver rule.
		self.assertEqual(content.waiver_errors("Rejected", 1, 1, False), [])

	def test_waiver_only_by_importer_at_in_review_or_later(self):
		self.assertEqual(content.waiver_errors("Approved", 1, 0, True), [])
		self.assertTrue(content.waiver_errors("Approved", 1, 0, False))
		self.assertTrue(content.waiver_errors("Script", 1, 0, True))
		self.assertEqual(content.waiver_errors("Read", 1, 1, False), [])  # already set, unchanged
		self.assertEqual(content.waiver_errors("Idea", 0, 1, False), [])  # clearing is fine

	def test_missing_labels(self):
		full = {"format": "reel", "use": "Feed only", "persona": "Household", "situation": "Other",
		        "layer": "Hub", "level": 2, "flavours": [{"flavour": "mango"}]}
		self.assertEqual(content.missing_labels(full), [])
		self.assertEqual(content.missing_labels({**full, "use": "", "level": 0}), ["use", "level"])
		self.assertEqual(content.missing_labels({**full, "flavours": []}), ["flavours"])
		self.assertEqual(content.missing_labels({**full, "flavours": [], "no_flavour": 1}), [])


class TestFlavourDates(unittest.TestCase):
	def fl(self, **kw):
		base = {"flavour": "mango", "status": "live", "available_from": date(2026, 11, 9),
		        "available_to": None, "launch_moments": ["MOM-1"]}
		base.update(kw)
		return base

	def test_inside_window_ok(self):
		posts = [{"name": "SP-1", "date": "2026-11-20", "moment": None}]
		self.assertEqual(content.flavour_date_problems([self.fl()], posts), [])

	def test_before_available_from_refused(self):
		posts = [{"name": "SP-1", "date": "2026-11-01", "moment": None}]
		self.assertTrue(content.flavour_date_problems([self.fl()], posts))

	def test_after_available_to_refused(self):
		posts = [{"name": "SP-1", "date": "2026-12-20", "moment": None}]
		self.assertTrue(content.flavour_date_problems([self.fl(available_to=date(2026, 12, 1))], posts))

	def test_paused_without_date_refused(self):
		posts = [{"name": "SP-1", "date": "2026-11-20", "moment": None}]
		self.assertTrue(content.flavour_date_problems([self.fl(status="paused", available_from=None)], posts))

	def test_pinned_to_launch_moment_exempt(self):
		posts = [{"name": "SP-1", "date": "2026-11-01", "moment": "MOM-1"}]
		self.assertEqual(content.flavour_date_problems([self.fl()], posts), [])

	def test_pinned_to_other_moment_not_exempt(self):
		posts = [{"name": "SP-1", "date": "2026-11-01", "moment": "MOM-9"}]
		self.assertTrue(content.flavour_date_problems([self.fl()], posts))


class TestIdeaRules(unittest.TestCase):
	def test_dropped_needs_reason(self):
		self.assertTrue(content.idea_errors(None, {"status": "Dropped"}, False))
		self.assertEqual(content.idea_errors(None, {"status": "Dropped", "drop_reason": "weak"}, False), [])

	def test_kept_only_by_the_service(self):
		self.assertTrue(content.idea_errors({"status": "Open"}, {"status": "Kept", "kept_piece": "PC-1"}, False))
		self.assertEqual(
			content.idea_errors({"status": "Open"}, {"status": "Kept", "kept_piece": "PC-1"}, True), []
		)

	def test_kept_needs_the_piece(self):
		self.assertTrue(content.idea_errors({"status": "Open"}, {"status": "Kept"}, True))

	def test_decided_idea_is_read_only(self):
		before = {"status": "Dropped", "drop_reason": "weak", "title": "A"}
		self.assertTrue(content.idea_errors(before, {**before, "title": "B"}, False))
		self.assertEqual(content.idea_errors(before, dict(before), False), [])

	def test_open_idea_is_editable(self):
		before = {"status": "Open", "title": "A"}
		self.assertEqual(content.idea_errors(before, {**before, "title": "B"}, False), [])


if __name__ == "__main__":
	unittest.main()
