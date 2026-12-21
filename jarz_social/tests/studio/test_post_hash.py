"""Site-less tests: studio_version in the approval hash, story count 1 to 20, studio_approved_by."""

from __future__ import annotations

import hashlib
import json
import unittest

from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic

URLS = ["https://x/a.mp4"]
BASE = {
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


def _legacy_hash(values, urls):
	"""The hash exactly as it was computed before studio_version existed."""
	names = [n for n in logic.HASH_FIELDS if n not in ("studio_version", "story_lines")]
	payload = [[n, logic._norm(n, values.get(n))] for n in names]
	payload.append(["assets", list(urls)])
	raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
	return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class StudioVersionHashTests(unittest.TestCase):
	def test_studio_version_is_in_the_hash_fields(self):
		self.assertIn("studio_version", logic.HASH_FIELDS)

	def test_posts_without_a_version_keep_their_old_hash(self):
		for v in ({}, {"studio_version": None}, {"studio_version": ""}):
			self.assertEqual(logic.compute_content_hash({**BASE, **v}, URLS), _legacy_hash(BASE, URLS))

	def test_changing_the_version_changes_the_hash(self):
		a = logic.compute_content_hash({**BASE, "studio_version": "PC-1-v1"}, URLS)
		b = logic.compute_content_hash({**BASE, "studio_version": "PC-1-v2"}, URLS)
		self.assertEqual(len({a, b, logic.compute_content_hash(BASE, URLS)}), 3)

	def test_changing_the_version_after_approval_unapproves_the_post(self):
		approved = logic.compute_content_hash({**BASE, "studio_version": "PC-1-v1"}, URLS)
		self.assertFalse(logic.needs_revert("Scheduled", approved, approved))
		changed = logic.compute_content_hash({**BASE, "studio_version": "PC-1-v2"}, URLS)
		self.assertTrue(logic.needs_revert("Scheduled", changed, approved))

	def test_adding_a_version_to_an_approved_post_unapproves_it(self):
		approved = logic.compute_content_hash(BASE, URLS)
		changed = logic.compute_content_hash({**BASE, "studio_version": "PC-1-v1"}, URLS)
		self.assertTrue(logic.needs_revert("Scheduled", changed, approved))


class StoryCountTests(unittest.TestCase):
	def test_story_takes_one_to_twenty(self):
		self.assertIsNone(logic.asset_count_error("Story", ["IMAGE"]))
		self.assertIsNone(logic.asset_count_error("Story", ["IMAGE"] * 7))
		self.assertIsNone(logic.asset_count_error("Story", ["VIDEO", "IMAGE"] * 10))
		self.assertTrue(logic.asset_count_error("Story", []))
		self.assertTrue(logic.asset_count_error("Story", ["IMAGE"] * 21))

	def test_import_keeps_an_old_set_with_more_than_twenty(self):
		"""History is imported as it happened: the media cap is a rule for new posts only."""
		kw = dict(
			old_state=None, new_state="Draft", roles=[], user="x", persona=None, situation=None,
			post_type="Story", media_types=["IMAGE"] * 23, preflight_ok=False,
		)
		self.assertTrue(logic.transition_errors(**kw))
		self.assertEqual(logic.transition_errors(importing=True, **kw), [])

	def test_import_keeps_an_old_planned_post_whose_media_count_breaks_todays_rule(self):
		"""An old static whose version holds two images was planned and approved in the old Studio; it comes in as it
		was (the publisher's own checks still stand between it and going out)."""
		kw = dict(
			old_state="Scheduled", new_state="Scheduled", roles=[], user="x", persona="p", situation="s",
			post_type="Image", media_types=["IMAGE", "IMAGE"], preflight_ok=True, studio_approved_by="founder",
		)
		self.assertIn("An Image post needs exactly 1 image.", logic.transition_errors(**kw))
		self.assertEqual(logic.transition_errors(importing=True, **kw), [])

	def test_an_old_post_over_the_cap_can_be_edited_while_it_gets_no_more_media(self):
		kw = dict(
			old_state="Scheduled", new_state="Draft", roles=[], user="x", persona=None, situation=None,
			post_type="Story", preflight_ok=False,
		)
		self.assertEqual(logic.transition_errors(media_types=["IMAGE"] * 23, old_media_count=23, **kw), [])
		self.assertEqual(logic.transition_errors(media_types=["IMAGE"] * 22, old_media_count=23, **kw), [])
		self.assertTrue(logic.transition_errors(media_types=["IMAGE"] * 24, old_media_count=23, **kw))
		self.assertTrue(logic.transition_errors(media_types=["IMAGE"] * 21, old_media_count=20, **kw))  # a new excess
		self.assertTrue(logic.transition_errors(media_types=["IMAGE"] * 21, old_media_count=None, **kw))  # a new post

	def test_an_old_scheduled_story_over_the_cap_saves_and_moves(self):
		kw = dict(
			roles=[], user="x", persona="p", situation="s", post_type="Story", preflight_ok=True, studio_approved_by="founder",
		)
		for old, new in (("Scheduled", "Scheduled"), ("Scheduled", "Draft"), ("Draft", "Checked")):
			self.assertEqual(logic.transition_errors(old_state=old, new_state=new, media_types=["IMAGE"] * 53, old_media_count=53, **kw), [], (old, new))
		self.assertTrue(logic.transition_errors(old_state="Scheduled", new_state="Scheduled", media_types=["IMAGE"] * 54, old_media_count=53, **kw))
		self.assertIn("A Reel needs exactly 1 video.", logic.transition_errors(old_state="Scheduled", new_state="Scheduled", media_types=["IMAGE"] * 23, old_media_count=23, **{**kw, "post_type": "Reel"}))

	def test_persona_and_situation_are_asked_for_on_entry_not_on_every_later_save(self):
		kw = dict(roles=["Social Approver"], user="x", post_type="Image", media_types=["IMAGE"], preflight_ok=True, studio_approved_by="founder")
		self.assertEqual(logic.transition_errors(old_state="Scheduled", new_state="Scheduled", persona=None, situation=None, **kw), [])
		self.assertEqual(logic.transition_errors(old_state="Scheduled", new_state="Draft", persona=None, situation=None, **kw), [])
		got = logic.transition_errors(old_state="Draft", new_state="Checked", persona=None, situation=None, **kw)
		self.assertIn("Persona is required before a post can be Checked.", got)
		self.assertIn("Situation is required before a post can be Checked.", got)
		self.assertTrue(logic.transition_errors(old_state="Checked", new_state="Scheduled", persona=" ", situation="s", **kw))

	def test_a_story_enters_checked_and_scheduled_with_no_persona_or_situation(self):
		# PC-01214 (21 Dec 2026): the 124 loaded stories had neither label and could never be scheduled
		kw = dict(roles=["Social Approver"], user="x", post_type="Story", media_types=["IMAGE"], preflight_ok=True, studio_approved_by="founder")
		for old, new in (("Draft", "Checked"), ("Checked", "Scheduled"), ("Draft", "Scheduled")):
			self.assertEqual(logic.transition_errors(old_state=old, new_state=new, persona=None, situation="", **kw), [], (old, new))

	def test_the_type_count_rule_on_a_scheduled_post_runs_only_when_its_media_or_type_change(self):
		kw = dict(old_state="Scheduled", new_state="Scheduled", roles=[], user="x", persona="p", situation="s", post_type="Image", media_types=["IMAGE", "IMAGE"], preflight_ok=True, studio_approved_by="founder")
		self.assertEqual(logic.transition_errors(media_changed=False, **kw), [])
		self.assertIn("An Image post needs exactly 1 image.", logic.transition_errors(media_changed=True, **kw))
		self.assertIn("An Image post needs exactly 1 image.", logic.transition_errors(media_changed=False, **{**kw, "old_state": "Checked"}))

	def test_other_types_unchanged(self):
		self.assertTrue(logic.asset_count_error("Reel", ["VIDEO", "VIDEO"]))
		self.assertTrue(logic.asset_count_error("Image", ["IMAGE", "IMAGE"]))


def _errors(**over):
	kw = dict(
		old_state="Checked",
		new_state="Scheduled",
		roles=["Social Editor"],
		user="ed@x",
		persona="p",
		situation="s",
		post_type="Reel",
		media_types=["VIDEO"],
		preflight_ok=True,
	)
	kw.update(over)
	return logic.transition_errors(**kw)


class StudioApprovedByTests(unittest.TestCase):
	def test_editor_cannot_schedule_alone(self):
		self.assertTrue(any("Social Approver" in e for e in _errors()))

	def test_service_stamp_passes_the_approver_check(self):
		self.assertEqual(_errors(studio_approved_by="founder@jarz.test"), [])

	def test_stamp_does_not_waive_preflight(self):
		errs = _errors(studio_approved_by="founder@jarz.test", preflight_ok=False)
		self.assertEqual(len(errs), 1)
		self.assertIn("pre-flight", errs[0])


if __name__ == "__main__":
	unittest.main()
