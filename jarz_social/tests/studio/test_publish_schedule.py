"""publish.schedule and publisher.run_due: who the system posts, grace-window edges, Missed, hand kinds skipped."""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import publisher as pub
from jarz_social.services.studio.publish import schedule

SLOT = datetime(2026, 12, 1, 12, 0, 0)
GRACE = 3


def row(name="SP-1", channel="Feed reel", mode="By system", slot=SLOT, **kw):
	base = {
		"name": name, "studio_channel": channel, "posting_mode": mode, "slot_time": slot, "next_attempt_at": None,
		"approval_hash": "abc123def456789", "posted_by": None, "posted_how": None,
	}  # fmt: skip
	base.update(kw)
	return base


class TestWhoPosts(unittest.TestCase):
	def test_reels_and_tiktok_are_posted_by_the_system(self):
		for ch in ("Feed reel", "Trial reel", "Trial reel → feed", "TikTok"):
			self.assertTrue(schedule.posted_by_system(row(channel=ch)), ch)

	def test_statics_and_carousels_are_never_auto_posted(self):
		for ch in ("Feed static", "Feed carousel"):
			for mode in ("By system", "By hand", ""):
				self.assertFalse(schedule.posted_by_system(row(channel=ch, mode=mode)), (ch, mode))

	def test_a_story_video_by_system_is_posted_a_story_photo_is_not(self):
		self.assertTrue(schedule.posted_by_system(row(channel="Story"), "VIDEO"))
		self.assertFalse(schedule.posted_by_system(row(channel="Story"), "IMAGE"))
		self.assertFalse(schedule.posted_by_system(row(channel="Story"), None))
		self.assertFalse(schedule.posted_by_system(row(channel="Story", mode="By hand"), "VIDEO"))

	def test_a_reel_marked_by_hand_is_not_auto_posted(self):
		self.assertFalse(schedule.posted_by_system(row(mode="By hand")))

	def test_a_post_already_posted_by_a_person_or_matched_is_left_alone(self):
		self.assertFalse(schedule.posted_by_system(row(posted_by="ali")))
		self.assertFalse(schedule.posted_by_system(row(posted_by="instagram")))
		self.assertFalse(schedule.posted_by_system(row(posted_how="hand")))
		self.assertTrue(schedule.posted_by_system(row(posted_by="claude")))

	def test_a_pre_studio_post_is_posted_unless_by_hand(self):
		self.assertTrue(schedule.posted_by_system(row(channel="", mode="")))
		self.assertTrue(schedule.posted_by_system(row(channel=None, mode="By system")))
		self.assertFalse(schedule.posted_by_system(row(channel="", mode="By hand")))


class TestGraceWindow(unittest.TestCase):
	def state(self, now):
		return schedule.slot_state(SLOT, now, GRACE)

	def test_edges(self):
		self.assertEqual(self.state(SLOT - timedelta(seconds=1)), schedule.LATER)
		self.assertEqual(self.state(SLOT), schedule.POST)
		self.assertEqual(self.state(SLOT + timedelta(hours=GRACE)), schedule.POST)  # the last second is still inside
		self.assertEqual(self.state(SLOT + timedelta(hours=GRACE, seconds=1)), schedule.MISS)
		self.assertEqual(self.state(SLOT + timedelta(days=2)), schedule.MISS)

	def test_a_fractional_grace(self):
		self.assertEqual(schedule.slot_state(SLOT, SLOT + timedelta(minutes=90), 1.5), schedule.POST)
		self.assertEqual(schedule.slot_state(SLOT, SLOT + timedelta(minutes=91), 1.5), schedule.MISS)


class TestPlanTick(unittest.TestCase):
	def plan(self, rows, now, stuck=(), live=True, types=None):
		return schedule.plan_tick(rows, list(stuck), now, GRACE, studio_live=live, asset_types=types)

	def test_inside_the_window_is_posted_with_its_approval_hash(self):
		p = self.plan([row()], SLOT + timedelta(minutes=5))
		self.assertEqual(p["post"], [("SP-1", "abc123def456789")])
		self.assertEqual((p["miss"], p["hand"]), ([], []))

	def test_past_the_window_is_missed_not_posted(self):
		p = self.plan([row()], SLOT + timedelta(hours=GRACE, seconds=1))
		self.assertEqual((p["post"], p["miss"]), ([], ["SP-1"]))

	def test_a_retry_whose_backoff_ends_after_the_window_is_missed(self):
		now = SLOT + timedelta(hours=GRACE, minutes=1)
		p = self.plan([row(next_attempt_at=now + timedelta(minutes=10))], now)
		self.assertEqual(p["miss"], ["SP-1"])

	def test_a_backoff_still_running_inside_the_window_waits(self):
		now = SLOT + timedelta(minutes=30)
		p = self.plan([row(next_attempt_at=now + timedelta(minutes=2))], now)
		self.assertEqual((p["post"], p["miss"]), ([], []))

	def test_hand_kinds_are_never_posted_and_go_to_hand_detection(self):
		rows = [
			row("SP-S", channel="Feed static", mode="By hand"),
			row("SP-C", channel="Feed carousel", mode="By system"),
			row("SP-P", channel="Story", mode="By hand"),
			row("SP-V", channel="Story", mode="By system"),
			row("SP-R"),
		]
		p = self.plan(rows, SLOT + timedelta(minutes=1), types={"SP-P": "IMAGE", "SP-V": "VIDEO"})
		self.assertEqual([n for n, _ in p["post"]], ["SP-V", "SP-R"])
		self.assertEqual(p["hand"], ["SP-S", "SP-C", "SP-P"])
		self.assertEqual(p["miss"], [])

	def test_a_late_hand_kind_is_not_marked_missed(self):
		p = self.plan([row(channel="Feed static")], SLOT + timedelta(hours=10))
		self.assertEqual((p["miss"], p["hand"]), ([], ["SP-1"]))

	def test_shadow_mode_leaves_studio_posts_alone_but_not_pre_studio_ones(self):
		rows = [row("SP-A"), row("SP-B", channel="")]
		p = self.plan(rows, SLOT + timedelta(minutes=1), live=False)
		self.assertEqual([n for n, _ in p["post"]], ["SP-B"])

	def test_stuck_publishing_posts_are_resumed(self):
		p = self.plan([], SLOT, stuck=["SP-9"])
		self.assertEqual(p["post"], [("SP-9", None)])


class TestRunDue(unittest.TestCase):
	def setUp(self):
		self.now = SLOT + timedelta(minutes=10)
		self.frappe = mock.MagicMock()
		self.frappe.db.get_single_value.return_value = 1
		self.enq = mock.patch.object(pub, "enqueue_publish").start()
		mock.patch.object(pub, "frappe", self.frappe).start()
		mock.patch.object(pub, "now_datetime", return_value=self.now).start()
		mock.patch.object(pub.publish_config, "conf_value", return_value="erp.orderjarz.com").start()
		mock.patch.object(pub.publish_config, "site_name", return_value="erp.orderjarz.com").start()
		mock.patch.object(schedule.config, "grace_hours", return_value=GRACE).start()
		self.live = mock.patch.object(schedule, "studio_live", return_value=True).start()
		self.types = mock.patch.object(schedule, "first_asset_types", return_value={}).start()
		self.side = mock.patch.object(schedule, "run_side_jobs").start()
		self.addCleanup(mock.patch.stopall)

	def feed(self, rows, stuck=()):
		self.frappe.get_all.side_effect = [[SimpleNamespace(**r) for r in rows], list(stuck)]

	def test_enqueues_only_what_the_system_posts(self):
		self.feed([row("SP-1"), row("SP-2", channel="Feed static"), row("SP-3", channel="Story", mode="By hand")])
		pub.run_due()
		self.assertEqual([c.args[0] for c in self.enq.call_args_list], ["SP-1"])
		self.assertEqual(self.enq.call_args_list[0].args[1], "abc123def456789")

	def test_a_missed_slot_goes_to_the_side_jobs_not_the_queue(self):
		self.feed([row(slot=SLOT - timedelta(hours=5))])
		pub.run_due()
		self.enq.assert_not_called()
		self.assertEqual(self.side.call_args.args[0]["miss"], ["SP-1"])

	def test_a_staging_site_enqueues_nothing_and_touches_nothing(self):
		pub.publish_config.site_name.return_value = "erpstg.orderjarz.com"
		self.feed([row()])
		pub.run_due()
		self.enq.assert_not_called()
		self.side.assert_not_called()
		self.frappe.get_all.assert_not_called()

	def test_shadow_mode_enqueues_no_studio_post(self):
		self.live.return_value = False
		self.feed([row()])
		pub.run_due()
		self.enq.assert_not_called()

	def test_the_cron_is_every_five_minutes_or_slower(self):
		import re
		from pathlib import Path

		text = (Path(pub.__file__).resolve().parents[1] / "hooks.py").read_text(encoding="utf-8")
		found = [int(m) for m, body in re.findall(r'"\*/(\d+) \* \* \* \*": \[([^\]]*)\]', text) if "publisher.run_due" in body]
		self.assertEqual(len(found), 1)
		self.assertGreaterEqual(found[0], 5)


class TestMarkMissed(unittest.TestCase):
	def setUp(self):
		self.frappe = mock.MagicMock()
		mock.patch.object(schedule, "frappe", self.frappe).start()
		self.log = mock.patch.object(schedule.resume, "write_log").start()
		self.tell = mock.patch.object(schedule, "tell").start()
		self.addCleanup(mock.patch.stopall)

	def test_a_scheduled_post_is_failed_as_missed_and_people_are_told(self):
		self.frappe.db.get_value.return_value = {"status": "Scheduled"}
		self.assertTrue(schedule.mark_missed("SP-1", 3))
		fields = self.frappe.db.set_value.call_args.args[2]
		self.assertEqual((fields["status"], fields["workflow_state"]), ("Failed", "Failed"))
		self.assertTrue(fields["last_error"].startswith("Missed:"))
		self.assertEqual(self.log.call_args.args[2], "missed")
		self.tell.missed.assert_called_once_with("SP-1", 3.0)

	def test_marking_twice_tells_once(self):
		self.frappe.db.get_value.return_value = {"status": "Failed"}
		self.assertFalse(schedule.mark_missed("SP-1", 3))
		self.frappe.db.set_value.assert_not_called()
		self.tell.missed.assert_not_called()

	def test_a_published_post_is_never_touched(self):
		self.frappe.db.get_value.return_value = {"status": "Published"}
		self.assertFalse(schedule.mark_missed("SP-1", 3))

	def test_a_failure_in_one_side_job_does_not_stop_the_rest(self):
		hand = mock.MagicMock(return_value={"matched": []})
		with mock.patch.object(schedule, "mark_missed", side_effect=[RuntimeError("x"), True]):
			out = schedule.run_side_jobs({"miss": ["A", "B"]}, SLOT, hand=hand)
		self.assertEqual(out["missed"], ["B"])
		hand.assert_called_once()


if __name__ == "__main__":
	unittest.main()
