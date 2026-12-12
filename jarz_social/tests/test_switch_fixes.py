"""The switch fixes: Instagram-only, story preflight, TikTok failure record, TikTok photo by hand, dedupe."""

from __future__ import annotations

import json
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import publisher as pub
from jarz_social.services.studio import post_rules
from jarz_social.services.studio.publish import hand, schedule
from jarz_social.tests import test_publisher as tp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = tp.NOW


def video(w=1080, h=1920, d=20, url="https://x/s.mp4"):
	return {"media_type": "VIDEO", "width": w, "height": h, "duration_s": d, "url": url}


class FacebookOff(unittest.TestCase):
	def test_doctype_default_is_off(self):
		with open(os.path.join(ROOT, "jarz_social", "doctype", "social_post", "social_post.json"), encoding="utf-8") as fh:
			fields = {f["fieldname"]: f for f in json.load(fh)["fields"]}
		self.assertEqual(fields["post_to_facebook"]["default"], "0")

	def test_every_studio_channel_sets_facebook_off(self):
		for channel, row in post_rules.CHANNEL_MAP.items():
			self.assertEqual(row["post_to_facebook"], 0, channel)


class FacebookPatch(unittest.TestCase):
	VALUES = {"post_type": "Reel", "caption": "c", "slot_time": datetime(2026, 12, 1, 20, 0), "post_to_facebook": 1, "post_to_instagram": 1}

	def test_approved_post_keeps_its_approval(self):
		from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic
		from jarz_social.patches import facebook_off

		old = logic.compute_content_hash(self.VALUES, ["u"])
		out = facebook_off.hashes_after(self.VALUES, ["u"], old, old)
		new = logic.compute_content_hash({**self.VALUES, "post_to_facebook": 0}, ["u"])
		self.assertEqual(out, {"post_to_facebook": 0, "content_hash": new, "approval_hash": new})
		self.assertNotEqual(old, new)

	def test_unapproved_or_stale_hashes_are_left(self):
		from jarz_social.patches import facebook_off

		out = facebook_off.hashes_after(self.VALUES, ["u"], "stale", "other")
		self.assertEqual(out, {"post_to_facebook": 0})


class FacebookPublish(tp.PublishPostBase):
	def test_not_posted_to_facebook_unless_explicitly_one(self):
		for value in (0, None, "", "0"):
			self.fb.reset_mock()
			self.doc.post_to_facebook = value
			self.frappe.db.get_value.return_value = tp.SimpleNamespace(status="Scheduled", modified=NOW)
			pub.publish_post("SP-1")
			self.fb.assert_not_called()

	def test_posted_to_facebook_when_one(self):
		self.doc.post_to_facebook = 1
		pub.publish_post("SP-1")
		self.fb.assert_called_once()


class StoryPreflight(unittest.TestCase):
	def test_good_story_passes(self):
		self.assertEqual(post_rules.story_auto_problems([video()]), [])

	def test_refusals(self):
		cases = {
			"eleven frames": [video() for _ in range(11)],
			"no frames": [],
			"not 9:16": [video(1080, 1080)],
			"too long": [video(d=61)],
			"length unknown": [video(d=0)],
			"size unknown": [video(w=0, h=0)],
			"photo": [{"media_type": "IMAGE", "width": 1080, "height": 1920}],
		}
		for label, assets in cases.items():
			self.assertTrue(post_rules.story_auto_problems(assets), label)

	def test_same_file_twice_refused(self):
		self.assertTrue(post_rules.story_auto_problems([video()], already_posted=True))

	def test_exactly_60_seconds_is_allowed(self):
		self.assertEqual(post_rules.story_auto_problems([video(d=60)]), [])

	def test_blocked_story_is_not_posted_by_system(self):
		row = {"studio_channel": "Story", "posting_mode": "By system"}
		self.assertTrue(schedule.posted_by_system(row, "VIDEO"))
		self.assertFalse(schedule.posted_by_system(row, "VIDEO", story_blocked=True))

	def test_plan_sends_a_blocked_story_to_hand(self):
		rows = [{"name": "S1", "studio_channel": "Story", "posting_mode": "By system", "slot_time": NOW}]
		plan = schedule.plan_tick(rows, [], NOW, 3, asset_types={"S1": "VIDEO"}, story_blocked={"S1"})
		self.assertEqual((plan["post"], plan["hand"]), ([], ["S1"]))

	def test_story_problems_reads_assets_and_duplicates(self):
		fr = MagicMock()
		fr.get_all.side_effect = [
			[{"parent": "S1", "url": "u1", "media_type": "VIDEO", "width": 1080, "height": 1920, "duration_s": 10, "idx": 1},
			 {"parent": "S1", "url": "u2", "media_type": "VIDEO", "width": 1080, "height": 1920, "duration_s": 10, "idx": 2},
			 {"parent": "S2", "url": "u3", "media_type": "VIDEO", "width": 1080, "height": 1920, "duration_s": 10, "idx": 1}],
			[],  # S1: duplicate lookup, nothing
			[{"parent": "OLD", "url": "u3"}],  # S2: the file sits on another post ...
			["OLD"],  # ... which is a published story
		]
		with patch.object(schedule, "frappe", fr):
			out = schedule.story_problems(["S1", "S2"])
		self.assertNotIn("S1", out)  # two 9:16 clips of 10 s: the system posts them
		self.assertIn("already posted", out["S2"][0])


class StoryPublish(tp.PublishPostBase):
	def test_multi_frame_story_goes_by_hand_not_published(self):
		self.doc.post_type = "Story"
		with patch.object(schedule, "story_problems", return_value={"SP-1": ["A story posted by the system carries at most 10 frames; this one has 11."]}), \
			patch.object(schedule, "route_story_to_hand") as route:
			pub.publish_post("SP-1")
		route.assert_called_once()
		self.ig.assert_not_called()
		self.assertNotIn("Published", self.statuses())
		self.assertNotIn("Publishing", self.statuses())

	def test_good_story_is_posted(self):
		self.doc.post_type = "Story"
		with patch.object(schedule, "story_problems", return_value={}):
			pub.publish_post("SP-1")
		self.ig.assert_called_once()
		self.assertEqual(self.statuses()[-1], "Published")


class TikTokFailure(tp.PublishPostBase):
	def setUp(self):
		super().setUp()
		self.doc.post_to_tiktok = 1
		self.tt = patch("jarz_social.services.tiktok.publish", create=True).start()
		patch.object(pub, "tell").start()
		patch.object(pub.meta_client, "log_call").start()

	def _fail(self, exc=RuntimeError("tiktok down")):
		self.tt.side_effect = exc

	def test_success_marks_sent(self):
		pub.publish_post("SP-1")
		self.assertEqual(self.statuses()[-1], "Published")
		self.assertIn({"tiktok_status": "Sent", "tiktok_error": ""}, self.sets())

	def test_failure_in_grace_is_retried_without_alert(self):
		self._fail()
		self.doc.slot_time = NOW - timedelta(minutes=5)
		pub.publish_post("SP-1")
		self.assertEqual(self.statuses()[-1], "Scheduled")
		self.assertIn({"tiktok_status": "Failed", "tiktok_error": "tiktok down"}, self.sets())
		self.send_alert.assert_not_called()

	def test_failure_past_the_grace_window_is_final_and_alerts_once(self):
		self._fail()
		self.doc.slot_time = NOW - timedelta(hours=3, minutes=1)
		with patch.object(pub.publish_config, "grace_hours", return_value=3.0):
			pub.publish_post("SP-1")
		self.assertEqual(self.statuses()[-1], "Published")  # Instagram is live; the TikTok part is recorded as failed
		self.assertIn({"tiktok_status": "Failed", "tiktok_error": "tiktok down"}, self.sets())
		self.send_alert.assert_called_once()

	def test_failure_on_the_last_attempt_is_final(self):
		self._fail()
		self.doc.attempts = 4
		pub.publish_post("SP-1")
		self.assertEqual(self.statuses()[-1], "Published")
		self.send_alert.assert_called_once()

	def test_standalone_tiktok_failure_is_failed_not_published(self):
		self._fail()
		self.doc.post_to_instagram = 0
		self.doc.attempts = 4
		pub.publish_post("SP-1")
		self.assertEqual(self.statuses()[-1], "Failed")
		self.assertNotIn("Published", self.statuses())
		self.send_alert.assert_called_once()

	def test_non_transient_tiktok_error_is_not_retried(self):
		class TikTokError(Exception):
			http_status = 400
			code = 40001

		self._fail(TikTokError("bad"))
		pub.publish_post("SP-1")
		self.assertEqual(self.statuses()[-1], "Published")
		self.send_alert.assert_called_once()


class TikTokPhoto(tp.PublishPostBase):
	def setUp(self):
		super().setUp()
		self.tt = patch("jarz_social.services.tiktok.publish", create=True).start()
		self.tell = patch.object(pub, "tell").start()

	def test_posted_by_system_false_for_photo(self):
		row = {"studio_channel": "TikTok", "posting_mode": "By system"}
		self.assertFalse(schedule.posted_by_system(row, "IMAGE"))
		self.assertTrue(schedule.posted_by_system(row, "VIDEO"))

	def test_tiktok_only_photo_is_never_sent_or_published(self):
		self.doc.post_to_tiktok, self.doc.post_to_instagram = 1, 0
		self.doc.assets = [tp.asset("https://x/p.jpg", "IMAGE")]
		pub.publish_post("SP-1")
		self.tt.assert_not_called()
		self.ig.assert_not_called()
		self.assertEqual(self.statuses(), [])

	def test_photo_part_of_an_instagram_post_goes_by_hand(self):
		self.doc.post_to_tiktok = 1
		self.doc.post_type = "Image"
		self.doc.assets = [tp.asset("https://x/p.jpg", "IMAGE")]
		pub.publish_post("SP-1")
		self.tt.assert_not_called()
		self.assertIn({"tiktok_status": "By hand", "tiktok_error": ""}, self.sets())
		self.tell.ready_to_post.assert_called_once()
		self.assertEqual(self.statuses()[-1], "Published")

	def test_reminders_ready_then_late_then_stop(self):
		p = {"name": "T1", "status": "Scheduled", "slot_time": NOW, "posted_how": None}
		self.assertEqual(hand.tiktok_photo_reminders([p], NOW - timedelta(minutes=1), 2, 24), [])
		self.assertEqual(hand.tiktok_photo_reminders([p], NOW, 2, 24)[0]["kind"], hand.READY)
		self.assertEqual(hand.tiktok_photo_reminders([p], NOW + timedelta(hours=2), 2, 24)[0]["kind"], hand.LATE)
		self.assertEqual(hand.tiktok_photo_reminders([p], NOW + timedelta(hours=25), 2, 24), [])
		done = dict(p, posted_how="hand")
		self.assertEqual(hand.tiktok_photo_reminders([done], NOW, 2, 24), [])


class DedupeAndGrace(tp.PublishPostBase):
	def test_published_post_is_not_posted_again(self):
		self.frappe.db.get_value.return_value = tp.SimpleNamespace(status="Published", modified=NOW)
		pub.publish_post("SP-1")
		self.ig.assert_not_called()

	def test_tiktok_publish_id_is_never_sent_twice(self):
		self.doc.post_to_tiktok = 1
		self.doc.tiktok_publish_id = "share1"
		with patch("jarz_social.services.tiktok.publish", create=True) as tt, patch.object(pub, "tell"):
			pub.publish_post("SP-1")
		tt.assert_not_called()
		self.assertIn({"tiktok_status": "Sent", "tiktok_error": ""}, self.sets())

	def test_grace_is_one_rule_for_every_channel(self):
		slot = NOW - timedelta(hours=3)
		for channel in ("Feed reel", "Trial reel", "Trial reel → feed", "TikTok"):
			row = {"name": "P", "studio_channel": channel, "posting_mode": "By system", "slot_time": slot, "approval_hash": "h"}
			self.assertEqual(schedule.plan_tick([row], [], NOW, 3)["post"], [("P", "h")], channel)
			late = dict(row, slot_time=NOW - timedelta(hours=3, minutes=1))
			self.assertEqual(schedule.plan_tick([late], [], NOW, 3)["miss"], ["P"], channel)


if __name__ == "__main__":
	unittest.main()
