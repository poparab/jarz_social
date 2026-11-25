"""Site-less tests for the Social Post rules (content hash, approval gate, state entry checks).

The rules are plain functions in ``social_post_logic`` which never imports frappe, so no stub is
needed for them. The two small controller helpers tested at the bottom (``redact_tokens``,
``settings_errors``) sit in modules that import frappe; a throw-away fake is injected only when
the real frappe is not importable (same idea as jarz_courier's tests/_support.py).
"""

from __future__ import annotations

import sys
import types
import unittest
from datetime import datetime

from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic
from jarz_social.setup import install


def _values(**over):
	base = {
		"post_type": "Reel",
		"caption": "Hello",
		"first_comment": "",
		"slot_time": "2026-10-25 20:00:00",
		"trial_reel": 1,
		"post_to_facebook": 1,
		"post_to_instagram": 1,
		"cover_url": "",
		"collaborators": "",
		"user_tags": "",
		"alt_text": "",
		"location_id": "",
	}
	base.update(over)
	return base


URLS = ["https://cdn.example.com/a.mp4"]


class ContentHashTests(unittest.TestCase):
	def test_stable_and_hex_sha256(self):
		h = logic.compute_content_hash(_values(), URLS)
		self.assertEqual(h, logic.compute_content_hash(_values(), URLS))
		self.assertEqual(len(h), 64)
		int(h, 16)

	def test_every_hashed_field_changes_the_hash(self):
		base = logic.compute_content_hash(_values(), URLS)
		changes = {
			"post_type": "Story",
			"caption": "Hello!",
			"first_comment": "x",
			"slot_time": "2026-10-25 20:01:00",
			"trial_reel": 0,
			"post_to_facebook": 0,
			"post_to_instagram": 0,
			"cover_url": "https://x/c.jpg",
			"collaborators": "a",
			"user_tags": "[]",
			"alt_text": "alt",
			"location_id": "123",
			"studio_version": "PC-00001-v1",
		}
		self.assertEqual(set(changes), set(logic.HASH_FIELDS))
		for field, value in changes.items():
			with self.subTest(field=field):
				self.assertNotEqual(base, logic.compute_content_hash(_values(**{field: value}), URLS))

	def test_asset_urls_and_order_matter(self):
		a = logic.compute_content_hash(_values(), ["https://x/1.jpg", "https://x/2.jpg"])
		b = logic.compute_content_hash(_values(), ["https://x/2.jpg", "https://x/1.jpg"])
		c = logic.compute_content_hash(_values(), ["https://x/1.jpg"])
		self.assertEqual(len({a, b, c}), 3)

	def test_fields_outside_the_definition_do_not_matter(self):
		base = logic.compute_content_hash(_values(), URLS)
		self.assertEqual(base, logic.compute_content_hash(_values(title="other", persona="p", reach=9), URLS))

	def test_normalisation(self):
		base = logic.compute_content_hash(_values(), URLS)
		# datetime vs string vs microseconds, bool vs int, CRLF, None vs ""
		self.assertEqual(
			base,
			logic.compute_content_hash(
				_values(slot_time=datetime(2026, 10, 25, 20, 0, 0), trial_reel=True, first_comment=None),
				URLS,
			),
		)
		self.assertEqual(
			base, logic.compute_content_hash(_values(slot_time="2026-10-25 20:00:00.000000"), URLS)
		)
		self.assertEqual(
			logic.compute_content_hash(_values(caption="a\nb"), URLS),
			logic.compute_content_hash(_values(caption="a\r\nb"), URLS),
		)

	def test_arabic_caption(self):
		h1 = logic.compute_content_hash(_values(caption="مرحبا بكم"), URLS)
		h2 = logic.compute_content_hash(_values(caption="مرحبا بكم "), URLS)
		self.assertNotEqual(h1, h2)


class GateTests(unittest.TestCase):
	def test_needs_revert_only_in_approved_states(self):
		self.assertTrue(logic.needs_revert("Scheduled", "new", "old"))
		self.assertTrue(logic.needs_revert("Scheduled", "new", "old"))
		self.assertFalse(logic.needs_revert("Scheduled", "same", "same"))
		for state in ("Draft", "Checked", "Publishing", "Published", "Failed", "Cancelled"):
			self.assertFalse(logic.needs_revert(state, "new", "old"), state)

	def test_missing_approval_hash_fails_closed(self):
		self.assertTrue(logic.needs_revert("Scheduled", "abc", None))
		self.assertTrue(logic.needs_revert("Scheduled", "abc", ""))

	def test_approval_entry(self):
		self.assertTrue(logic.is_approval_entry("Checked", "Scheduled"))
		self.assertTrue(logic.is_approval_entry("Failed", "Scheduled"))
		self.assertTrue(logic.is_approval_entry(None, "Scheduled"))
		self.assertFalse(logic.is_approval_entry("Scheduled", "Scheduled"))
		self.assertFalse(logic.is_approval_entry("Scheduled", "Draft"))
		self.assertFalse(logic.is_approval_entry("Draft", "Checked"))

	def test_preflight_runs_on_entry_to_checked_only(self):
		self.assertTrue(logic.should_run_preflight("Draft", "Checked"))
		self.assertTrue(logic.should_run_preflight(None, "Checked"))
		self.assertFalse(logic.should_run_preflight("Checked", "Checked"))
		self.assertFalse(logic.should_run_preflight("Draft", "Draft"))

	def test_checked_edit_reverts(self):
		self.assertTrue(logic.checked_edit_reverts("Checked", "Checked", "a", "b", False))
		self.assertFalse(logic.checked_edit_reverts("Checked", "Checked", "a", "a", False))
		self.assertFalse(logic.checked_edit_reverts("Checked", "Checked", "a", "b", True))
		self.assertFalse(logic.checked_edit_reverts("Draft", "Checked", "a", "b", False))
		self.assertFalse(logic.checked_edit_reverts("Checked", "Checked", None, "b", False))

	def test_is_approver(self):
		self.assertTrue(logic.is_approver(["Social Approver"], "ali@x"))
		self.assertTrue(logic.is_approver([], "Administrator"))
		self.assertFalse(logic.is_approver(["Social Editor", "System Manager"], "ed@x"))


def _errors(**over):
	kw = dict(
		old_state="Draft",
		new_state="Draft",
		roles=["Social Editor"],
		user="ed@x",
		persona="Students",
		situation="Exam week",
		post_type="Reel",
		media_types=["VIDEO"],
		preflight_ok=True,
	)
	kw.update(over)
	return logic.transition_errors(**kw)


class TransitionErrorTests(unittest.TestCase):
	def test_plain_draft_save_is_fine_even_when_empty(self):
		self.assertEqual(_errors(persona="", situation="", media_types=[]), [])

	def test_editor_cannot_approve_or_schedule(self):
		errs = _errors(old_state="Checked", new_state="Scheduled")
		self.assertTrue(any("Social Approver" in e for e in errs))

	def test_approver_can_approve_after_preflight(self):
		self.assertEqual(_errors(old_state="Checked", new_state="Scheduled", roles=["Social Approver"]), [])

	def test_approval_needs_preflight_ok(self):
		errs = _errors(old_state="Checked", new_state="Scheduled", roles=["Social Approver"], preflight_ok=0)
		self.assertTrue(any("pre-flight" in e.lower() for e in errs))

	def test_persona_and_situation_required_for_checked(self):
		errs = _errors(new_state="Checked", persona=" ", situation="")
		self.assertEqual(len(errs), 2)
		self.assertTrue(any("Persona" in e for e in errs))
		self.assertTrue(any("Situation" in e for e in errs))

	def test_asset_rules_by_type(self):
		cases = [
			("Reel", ["VIDEO"], False),
			("Reel", ["IMAGE"], True),
			("Reel", [], True),
			("Reel", ["VIDEO", "VIDEO"], True),
			("Image", ["IMAGE"], False),
			("Image", ["VIDEO"], True),
			("Carousel", ["IMAGE", "IMAGE"], False),
			("Carousel", ["IMAGE"], True),
			("Carousel", ["IMAGE"] * 20, False),
			("Story", ["VIDEO"], False),
			("Story", ["IMAGE"], False),
			("Story", [], True),
		]
		for post_type, media, bad in cases:
			with self.subTest(post_type=post_type, n=len(media), media=media[:1]):
				errs = _errors(new_state="Checked", post_type=post_type, media_types=media)
				self.assertEqual(bool(errs), bad, errs)

	def test_more_than_twenty_assets_always_rejected(self):
		errs = _errors(new_state="Draft", post_type="Carousel", media_types=["IMAGE"] * 21)
		self.assertEqual(len(errs), 1)
		self.assertIn("20", errs[0])

	def test_asset_count_error_direct(self):
		self.assertIsNone(logic.asset_count_error("Reel", ["video"]))
		self.assertIsNotNone(logic.asset_count_error("Image", []))


class InstallTests(unittest.TestCase):
	def test_default_slots_are_five_reels_and_two_statics(self):
		slots = install.build_default_slots()
		kinds = [s["slot_kind"] for s in slots]
		self.assertEqual(kinds.count("Reel"), 5)
		self.assertEqual(kinds.count("Static or Carousel"), 2)
		reels = [s for s in slots if s["slot_kind"] == "Reel"]
		self.assertEqual(
			[s["weekday"] for s in reels], ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday"]
		)
		self.assertTrue(all(s["slot_time"] == "20:00:00" for s in reels))
		statics = [s for s in slots if s["slot_kind"] != "Reel"]
		self.assertEqual([s["weekday"] for s in statics], ["Monday", "Thursday"])
		self.assertTrue(all(s["slot_time"] == "14:00:00" for s in statics))

	def test_weekday_values_are_valid_select_options(self):
		valid = {"Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"}
		self.assertTrue(all(s["weekday"] in valid for s in install.build_default_slots()))


def _ensure_fake_frappe():
	from jarz_social.tests import _frappe_stub

	_frappe_stub.install()


class ControllerHelperTests(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		_ensure_fake_frappe()

	def test_redact_tokens(self):
		from jarz_social.jarz_social.doctype.publish_log.publish_log import redact_tokens

		self.assertEqual(redact_tokens(None), None)
		out = redact_tokens('{"access_token": "EAAB123", "caption": "hi"}')
		self.assertNotIn("EAAB123", out)
		self.assertIn("hi", out)
		out = redact_tokens("/me/media?access_token=EAAB123&fields=id")
		self.assertNotIn("EAAB123", out)
		self.assertIn("fields=id", out)

	def test_settings_errors(self):
		from jarz_social.jarz_social.doctype.social_account_settings.social_account_settings import (
			settings_errors,
			split_csv,
		)

		ok = dict(
			max_attempts=5, graduation_top_n=2, graduation_day=7, ads_lookback_days=7,
			tiktok_audited=0, tiktok_privacy_level="SELF_ONLY",
		)
		self.assertEqual(settings_errors(**ok), [])
		self.assertEqual(len(settings_errors(**{**ok, "max_attempts": 0})), 1)
		self.assertEqual(len(settings_errors(**{**ok, "tiktok_privacy_level": "PUBLIC_TO_EVERYONE"})), 1)
		self.assertEqual(settings_errors(**{**ok, "tiktok_audited": 1, "tiktok_privacy_level": "PUBLIC_TO_EVERYONE"}), [])
		self.assertEqual(split_csv("a@x.com; b@x.com,\n c@x.com ,"), ["a@x.com", "b@x.com", "c@x.com"])


if __name__ == "__main__":
	unittest.main()
