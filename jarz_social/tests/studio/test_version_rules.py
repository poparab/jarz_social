"""Studio Version rules (services.studio.versions): naming, immutability, review outcome, current."""

import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import versions as v


class TestFileCount(unittest.TestCase):
	def test_a_static_is_one_file(self):
		self.assertEqual(v.file_count_errors("static", 1), [])
		self.assertEqual(v.file_count_errors("static", 1, ["ar"]), [])

	def test_a_bilingual_static_is_one_english_and_one_arabic_file(self):
		# 9 Dec 2026: a Speculoos swap of four bilingual bundle statics was refused as "one file".
		self.assertEqual(v.file_count_errors("static", 2, ["en", "ar"]), [])
		self.assertEqual(v.file_count_errors("static", 2, ["AR", "en "]), [])

	def test_two_statics_in_one_language_or_unmarked_are_refused(self):
		self.assertTrue(v.file_count_errors("static", 2, ["en", "en"]))
		self.assertTrue(v.file_count_errors("static", 2, None))
		self.assertTrue(v.file_count_errors("static", 2, ["en", None]))
		self.assertTrue(v.file_count_errors("static", 3, ["en", "ar", "ar"]))
		self.assertTrue(v.file_count_errors("static", 0))

	def test_a_video_stays_one_file(self):
		self.assertEqual(v.file_count_errors("video", 1), [])
		self.assertTrue(v.file_count_errors("video", 2, ["en", "ar"]))

	def test_carousel_and_story_counts_are_not_this_rule(self):
		self.assertEqual(v.file_count_errors("carousel", 5), [])
		self.assertEqual(v.file_count_errors("story", 0), [])


class TestNaming(unittest.TestCase):
	def test_name(self):
		self.assertEqual(v.version_name("PC-00012", 3), "PC-00012-v3")

	def test_next_number_is_max_plus_one(self):
		self.assertEqual(v.next_version_no([]), 1)
		self.assertEqual(v.next_version_no([1, 2, 3]), 4)
		self.assertEqual(v.next_version_no([1, 5]), 6)  # gaps never reuse a number
		self.assertEqual(v.next_version_no([None, "2"]), 3)


class TestKind(unittest.TestCase):
	def test_reel_and_trial_need_video(self):
		for fmt in ("reel", "trial"):
			self.assertEqual(v.kind_errors(fmt, "video", 1, 0, False), [])
			self.assertTrue(v.kind_errors(fmt, "static", 1, 0, False))

	def test_static_needs_static(self):
		self.assertEqual(v.kind_errors("static", "static", 1, 0, False), [])
		self.assertTrue(v.kind_errors("static", "video", 1, 0, False))

	def test_carousel_needs_two_files(self):
		self.assertTrue(v.kind_errors("carousel", "carousel", 1, 0, False))
		self.assertEqual(v.kind_errors("carousel", "carousel", 2, 0, False), [])

	def test_story_needs_frames(self):
		self.assertTrue(v.kind_errors("story", "story", 0, 0, False))
		self.assertEqual(v.kind_errors("story", "story", 0, 3, False), [])

	def test_only_stories_have_frames(self):
		self.assertTrue(v.kind_errors("static", "static", 1, 2, False))

	def test_importer_exempt_from_counts_not_from_kind(self):
		self.assertEqual(v.kind_errors("carousel", "carousel", 0, 0, True), [])
		self.assertEqual(v.kind_errors("static", "video", 0, 0, True), [])  # a format change after the versions were made is history

	def test_story_lead_scope(self):
		self.assertTrue(v.scope_errors(["Studio Story Lead"], "reel"))
		self.assertEqual(v.scope_errors(["Studio Story Lead"], "story"), [])
		self.assertEqual(v.scope_errors(["Studio Story Lead", "Studio Creator"], "reel"), [])
		self.assertEqual(v.scope_errors(["Studio Creator"], "reel"), [])


class TestLocking(unittest.TestCase):
	def test_is_locked(self):
		self.assertFalse(v.is_locked(0, "", 0, 0))
		self.assertTrue(v.is_locked(1, "", 0, 0))
		self.assertTrue(v.is_locked(0, "Approved", 0, 0))
		self.assertTrue(v.is_locked(0, "", 2, 0))
		self.assertTrue(v.is_locked(0, "", 0, 1))  # a rating row exists though the flag was missed

	def base(self, **kw):
		d = {"piece": "PC-1", "version_no": 2, "kind": "video", "locked": 1,
		     "media": [{"media": "MED-1", "lang": ""}], "frames": [{"asset": "A1"}, {"asset": "A2"}]}
		d.update(kw)
		return d

	def test_no_change_is_fine(self):
		self.assertEqual(v.locked_change_errors(self.base(), self.base()), [])

	def test_files_cannot_change_once_locked(self):
		after = self.base(media=[{"media": "MED-2", "lang": ""}])
		self.assertTrue(v.locked_change_errors(self.base(), after))

	def test_adding_a_file_refused(self):
		after = self.base(media=[{"media": "MED-1", "lang": ""}, {"media": "MED-2", "lang": ""}])
		self.assertTrue(v.locked_change_errors(self.base(), after))

	def test_frame_order_refused(self):
		after = self.base(frames=[{"asset": "A2"}, {"asset": "A1"}])
		self.assertTrue(v.locked_change_errors(self.base(), after))

	def test_frame_membership_refused(self):
		after = self.base(frames=[{"asset": "A1"}])
		self.assertTrue(v.locked_change_errors(self.base(), after))

	def test_kind_and_piece_refused(self):
		self.assertTrue(v.locked_change_errors(self.base(), self.base(kind="static")))
		self.assertTrue(v.locked_change_errors(self.base(), self.base(piece="PC-2")))
		self.assertTrue(v.locked_change_errors(self.base(), self.base(version_no=3)))

	def test_cannot_unlock(self):
		self.assertTrue(v.locked_change_errors(self.base(), self.base(locked=0)))

	def test_piece_and_number_never_change_even_unlocked(self):
		self.assertTrue(v.immutable_always_errors(self.base(), self.base(version_no=3)))
		self.assertEqual(v.immutable_always_errors(self.base(), self.base()), [])

	def test_delete(self):
		self.assertEqual(v.delete_errors(0, "", 0), [])
		self.assertTrue(v.delete_errors(1, "", 0))
		self.assertTrue(v.delete_errors(0, "Fix", 0))
		self.assertTrue(v.delete_errors(0, "", 1))  # ratings, flag missed


class TestReviewOutcome(unittest.TestCase):
	def blank(self):
		return {"review_outcome": "", "review_reason": "", "reviewed_by": None, "reviewed_at": None}

	def test_founder_approves(self):
		after = {**self.blank(), "review_outcome": "Approved", "reviewed_by": "founder@x"}
		self.assertEqual(v.review_change_errors(self.blank(), after, ["Studio Founder"]), [])

	def test_system_manager_approves(self):
		after = {**self.blank(), "review_outcome": "Approved"}
		self.assertEqual(v.review_change_errors(self.blank(), after, ["System Manager"]), [])

	def test_service_never(self):
		after = {**self.blank(), "review_outcome": "Approved"}
		self.assertTrue(v.review_change_errors(self.blank(), after, ["Studio Service"]))
		after = {**self.blank(), "review_outcome": "Fix", "review_reason": "x"}
		self.assertTrue(v.review_change_errors(self.blank(), after, ["Studio Service"]))

	def test_other_studio_roles_never(self):
		after = {**self.blank(), "review_outcome": "Approved"}
		for role in ("Studio Marketing Lead", "Studio Creator", "Studio Story Lead", "Studio Uploader"):
			self.assertTrue(v.review_change_errors(self.blank(), after, [role]), role)

	def test_reason_alone_is_guarded_too(self):
		after = {**self.blank(), "review_reason": "sneaky"}
		self.assertTrue(v.review_change_errors(self.blank(), after, ["Studio Service"]))

	def test_unchanged_review_fields_need_no_role(self):
		b = {**self.blank(), "review_outcome": "Approved", "reviewed_by": "f@x"}
		self.assertEqual(v.review_change_errors(b, dict(b), ["Studio Creator"]), [])

	def test_uploader_creates_with_review_fields_empty(self):
		self.assertEqual(v.review_change_errors(None, self.blank(), ["Studio Uploader"]), [])
		self.assertTrue(v.review_change_errors(None, {**self.blank(), "review_outcome": "Approved"}, ["Studio Uploader"]))

	def test_fix_needs_reason(self):
		after = {**self.blank(), "review_outcome": "Fix"}
		self.assertTrue(v.review_change_errors(self.blank(), after, ["Studio Founder"]))
		after["review_reason"] = "captions cut off"
		self.assertEqual(v.review_change_errors(self.blank(), after, ["Studio Founder"]), [])

	def decided(self, outcome="Approved", reason=""):
		return {"review_outcome": outcome, "review_reason": reason, "reviewed_by": "f@x", "reviewed_at": "2026-11-01"}

	def test_founder_changes_approved_to_fix_before_publish(self):
		after = {**self.decided("Fix", "cut off"), "reviewed_by": "f@x", "reviewed_at": "2026-11-02"}
		self.assertEqual(v.review_change_errors(self.decided(), after, ["Studio Founder"], published=False), [])

	def test_founder_clears_before_publish(self):
		self.assertEqual(v.review_change_errors(self.decided(), self.blank(), ["Studio Founder"]), [])
		self.assertEqual(v.review_change_errors(self.decided(), self.blank(), ["System Manager"]), [])

	def test_refused_after_publish_even_for_founder(self):
		after = self.decided("Fix", "x")
		self.assertTrue(v.review_change_errors(self.decided(), after, ["Studio Founder"], published=True))
		self.assertTrue(v.review_change_errors(self.decided(), self.blank(), ["System Manager"], published=True))

	def test_unchanged_after_publish_is_fine(self):
		b = self.decided()
		self.assertEqual(v.review_change_errors(b, dict(b), ["Studio Creator"], published=True), [])

	def test_service_and_non_founders_cannot_change_or_clear(self):
		for role in ("Studio Service", "Studio Marketing Lead", "Studio Creator"):
			self.assertTrue(v.review_change_errors(self.decided(), self.blank(), [role]), role)
			self.assertTrue(v.review_change_errors(self.decided(), self.decided("Fix", "x"), [role]), role)

	def test_normalise_clears_reason_unless_fix(self):
		self.assertEqual(v.review_normalise("Approved", "old"), ("Approved", ""))
		self.assertEqual(v.review_normalise("", "old"), ("", ""))
		self.assertEqual(v.review_normalise(None, None), ("", ""))
		self.assertEqual(v.review_normalise("Fix", "why"), ("Fix", "why"))

	def test_changed_and_stamp(self):
		self.assertFalse(v.review_changed(self.decided(), "Approved", ""))
		self.assertTrue(v.review_changed(self.decided(), "Fix", "x"))
		self.assertTrue(v.review_changed(self.decided(), "", ""))
		self.assertEqual(v.review_stamp("Fix", "u@x", "T"), ("u@x", "T"))
		self.assertEqual(v.review_stamp("", "u@x", "T"), (None, None))

	def test_unknown_outcome(self):
		self.assertTrue(v.review_change_errors(self.blank(), {**self.blank(), "review_outcome": "Maybe"}, ["Studio Founder"]))


class TestAwaitingReview(unittest.TestCase):
	def test_current_version_in_review_without_outcome_waits(self):
		self.assertTrue(v.awaiting_review("In review", 1, ""))
		self.assertTrue(v.awaiting_review("In review", True, None))

	def test_not_waiting(self):
		self.assertFalse(v.awaiting_review("In review", 0, ""))  # superseded version
		self.assertFalse(v.awaiting_review("To edit", 1, ""))
		self.assertFalse(v.awaiting_review("Approved", 1, ""))
		self.assertFalse(v.awaiting_review("In review", 1, "Approved"))
		self.assertFalse(v.awaiting_review("In review", 1, "Fix"))
		self.assertFalse(v.awaiting_review(None, 1, ""))

	def test_no_approval_state_field_on_version(self):
		import json
		from pathlib import Path
		root = Path(v.__file__).parents[2] / "jarz_studio" / "doctype" / "studio_version"
		self.assertNotIn("approval_state", (root / "studio_version.json").read_text(encoding="utf-8"))
		self.assertNotIn("approval_state", (root / "studio_version.py").read_text(encoding="utf-8"))


class TestCurrent(unittest.TestCase):
	def test_highest_number_wins(self):
		rows = [{"name": "a-v1", "version_no": 1}, {"name": "a-v2", "version_no": 2}]
		self.assertEqual(v.compute_is_current(rows), "a-v2")

	def test_hidden_and_withdrawn_skipped(self):
		rows = [
			{"name": "a-v1", "version_no": 1},
			{"name": "a-v2", "version_no": 2, "hidden": 1},
			{"name": "a-v3", "version_no": 3, "tags": "Withdrawn by team"},
			{"name": "a-v4", "version_no": 4, "tags": "old version"},
		]
		self.assertEqual(v.compute_is_current(rows), "a-v1")

	def test_none_when_empty(self):
		self.assertIsNone(v.compute_is_current([]))

	def test_tie_newest(self):
		rows = [{"name": "x", "version_no": 1, "creation": "2026-01-01"}, {"name": "y", "version_no": 1, "creation": "2026-02-01"}]
		self.assertEqual(v.compute_is_current(rows), "y")


if __name__ == "__main__":
	unittest.main()
