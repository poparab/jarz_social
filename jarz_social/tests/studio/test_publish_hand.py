"""publish.hand: hand-post detection from fetched account media (no network) and the reminders."""

import unittest
from datetime import datetime, timedelta
from unittest import mock

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio.publish import hand

SLOT = datetime(2026, 12, 1, 20, 0, 0)
CAP = "Layer after layer. Spoon after spoon, the Blueberry Cheesecake is here and it is worth the wait."


def post(name="SP-1", channel="Feed static", status="Scheduled", caption=CAP, slot=SLOT, **kw):
	return {"name": name, "studio_channel": channel, "status": status, "caption": caption, "slot_time": slot, "assignee": None, "posting_mode": "By hand", **kw}


def media(mid="M1", when=SLOT + timedelta(minutes=3), caption=CAP + " #Jarz #JarzEgypt", media_type="IMAGE"):
	return {"id": mid, "timestamp": when.strftime("%Y-%m-%d %H:%M:%S"), "caption": caption, "media_type": media_type, "permalink": f"https://ig/p/{mid}"}


class TestCapKey(unittest.TestCase):
	def test_hashtags_whitespace_and_case_do_not_matter(self):
		self.assertEqual(hand.cap_key("Hello   World #Jarz\n#JarzEgypt"), hand.cap_key("hello world"))

	def test_only_the_first_120_characters_count(self):
		self.assertEqual(hand.cap_key("a" * 120 + "x"), hand.cap_key("a" * 120 + "y"))


class TestMatch(unittest.TestCase):
	def match(self, posts, items, now=SLOT + timedelta(minutes=10), **kw):
		kw.setdefault("before_h", 2)
		return hand.match_hand_posts(posts, items, now, **kw)

	def test_a_static_posted_by_hand_is_matched_to_its_slot(self):
		got = self.match([post()], [media()])
		self.assertEqual([(m["post"]["name"], m["media"]["id"]) for m in got], [("SP-1", "M1")])
		self.assertEqual(got[0]["time"], SLOT + timedelta(minutes=3))

	def test_a_carousel_album_matches_too(self):
		got = self.match([post(channel="Feed carousel")], [media(media_type="CAROUSEL_ALBUM")])
		self.assertEqual(len(got), 1)

	def test_a_video_or_reel_on_the_account_is_not_a_static(self):
		self.assertEqual(self.match([post()], [media(media_type="VIDEO")]), [])

	def test_the_window_starts_two_hours_before_the_slot(self):
		self.assertEqual(len(self.match([post()], [media(when=SLOT - timedelta(hours=2))])), 1)
		self.assertEqual(self.match([post()], [media(when=SLOT - timedelta(hours=2, seconds=1))]), [])

	def test_a_slot_is_not_looked_at_before_its_window_opens(self):
		early = SLOT - timedelta(hours=2, minutes=1)
		self.assertEqual(self.match([post()], [media(when=SLOT)], now=early), [])

	def test_a_different_caption_is_not_matched(self):
		self.assertEqual(self.match([post()], [media(caption="Something else entirely")]), [])

	def test_a_post_without_a_caption_is_never_matched(self):
		self.assertEqual(self.match([post(caption="")], [media(caption="")]), [])

	def test_each_media_serves_one_slot_and_a_taken_one_serves_none(self):
		posts = [post("SP-1"), post("SP-2")]
		got = self.match(posts, [media("M1")])
		self.assertEqual(len(got), 1)
		self.assertEqual(self.match([post()], [media("M1")], taken={"M1"}), [])

	def test_two_slots_two_media_oldest_first(self):
		posts = [post("SP-1"), post("SP-2")]
		items = [media("M2", SLOT + timedelta(minutes=9)), media("M1", SLOT + timedelta(minutes=2))]
		got = self.match(posts, items)
		self.assertEqual([(m["post"]["name"], m["media"]["id"]) for m in got], [("SP-1", "M1"), ("SP-2", "M2")])

	def test_only_planned_slots_are_matched(self):
		for status in ("Published", "Cancelled", "Publishing"):
			self.assertEqual(self.match([post(status=status)], [media()]), [], status)
		for status in ("Draft", "Checked", "Scheduled", "Failed"):
			self.assertEqual(len(self.match([post(status=status)], [media()])), 1, status)

	def test_reels_and_stories_are_not_matched_here(self):
		for ch in ("Feed reel", "Story", "TikTok"):
			self.assertEqual(self.match([post(channel=ch)], [media()]), [], ch)

	def test_account_time_with_a_zone_is_converted_to_site_time(self):
		m = media()
		m["timestamp"] = "2026-12-01T18:03:00+0000"  # 20:03 in Cairo (UTC+2)
		got = self.match([post()], [m], convert=lambda t: t.replace(tzinfo=None) + timedelta(hours=2))
		self.assertEqual(got[0]["time"], datetime(2026, 12, 1, 20, 3))


class TestReminders(unittest.TestCase):
	def ask(self, now, **kw):
		return hand.reminders([post(**kw)], [], now, 2, 24, feed_rules=False)

	def test_nothing_before_the_slot(self):
		self.assertEqual(self.ask(SLOT - timedelta(seconds=1)), [])

	def test_ready_to_post_from_the_slot(self):
		self.assertEqual([a["kind"] for a in self.ask(SLOT)], [hand.READY])
		self.assertEqual([a["kind"] for a in self.ask(SLOT + timedelta(hours=1, minutes=59))], [hand.READY])

	def test_late_from_two_hours(self):
		self.assertEqual([a["kind"] for a in self.ask(SLOT + timedelta(hours=2))], [hand.LATE])

	def test_silence_after_twenty_four_hours(self):
		self.assertEqual(len(self.ask(SLOT + timedelta(hours=24))), 1)
		self.assertEqual(self.ask(SLOT + timedelta(hours=24, seconds=1)), [])

	def test_a_matched_slot_and_an_unscheduled_one_are_not_reminded(self):
		self.assertEqual(hand.reminders([post()], [{"post": post()}], SLOT, 2, 24), [])
		self.assertEqual(self.ask(SLOT, status="Draft"), [])

	def test_a_checked_post_is_reminded_only_with_an_approved_version(self):
		ask = lambda outcome: hand.reminders([post(status="Checked", studio_version="V-1")], [], SLOT, 2, 24, {"V-1": outcome})
		self.assertEqual([a["kind"] for a in ask("Approved")], [hand.READY])
		self.assertEqual(ask(None), [])
		self.assertEqual(len(hand.reminders([post(status="Checked", channel="Story")], [], SLOT, 2, 24)), 1)  # a hand story needs none

	def test_a_system_post_and_a_failed_one_are_not_reminded(self):
		self.assertEqual(self.ask(SLOT, posting_mode="By system"), [])
		self.assertEqual(self.ask(SLOT, status="Failed"), [])

	def test_story_photos_get_a_reminder_too(self):
		self.assertEqual(len(self.ask(SLOT, channel="Story")), 1)


class TestHandCheck(unittest.TestCase):
	def setUp(self):
		self.frappe = mock.MagicMock()
		self.frappe.utils.now_datetime.return_value = SLOT
		mock.patch.object(hand, "frappe", self.frappe).start()
		mock.patch.object(hand.config, "rule_number", side_effect=lambda k: {"trial_grace_h": 3, "hand_match_before_h": 2, "hand_late_remind_h": 2, "hand_remind_until_h": 24}[k]).start()
		self.fetch = mock.patch.object(hand, "fetch_account_media", side_effect=AssertionError("network")).start()
		self.apply = mock.patch.object(hand, "apply_match").start()
		self.tell = mock.patch.object(hand, "tell").start()
		self.sched = mock.patch("jarz_social.services.studio.publish.schedule.first_asset_types", return_value={}).start()
		self.addCleanup(mock.patch.stopall)

	def run_check(self, rows, items, now=SLOT + timedelta(minutes=10)):
		self.frappe.get_all.return_value = rows
		self.frappe.db.exists.return_value = False
		return hand.hand_check(now, account_media=items)

	def test_a_match_marks_the_slot_and_skips_the_reminder(self):
		out = self.run_check([post()], [media()])
		self.assertEqual(out, {"matched": ["SP-1"], "reminded": []})
		self.apply.assert_called_once()
		self.tell.ready_to_post.assert_not_called()

	def test_no_post_on_the_account_reminds_the_poster_at_slot_time(self):
		out = self.run_check([post(assignee="ali")], [], now=SLOT)
		self.assertEqual(out["reminded"], ["SP-1"])
		self.tell.hand_post_soon.assert_called_once_with("SP-1", "ali", SLOT)
		self.apply.assert_not_called()

	def test_forty_five_minutes_late_tells_the_lead_and_the_poster(self):
		self.run_check([post(assignee="ali")], [], now=SLOT + timedelta(minutes=45))
		self.tell.hand_didnt_go.assert_called_once_with("SP-1", "ali")
		self.tell.hand_late.assert_not_called()

	def test_a_story_two_hours_late_tells_the_founder_and_lead(self):
		self.run_check([post(channel="Story")], [], now=SLOT + timedelta(hours=2))
		self.tell.hand_late.assert_called_once_with("SP-1")

	def test_a_story_video_posted_by_the_system_is_not_reminded_as_a_hand_post(self):
		self.sched.return_value = {"SP-V": "VIDEO"}
		rows = [post("SP-V", channel="Story", posting_mode="By system", status="Scheduled")]
		self.assertEqual(self.run_check(rows, [], now=SLOT)["reminded"], [])

	def test_a_media_already_on_another_post_is_not_matched_again(self):
		self.frappe.get_all.return_value = [post()]
		self.frappe.db.exists.return_value = True
		out = hand.hand_check(SLOT + timedelta(minutes=10), account_media=[media()])
		self.assertEqual(out["matched"], [])

	def test_an_unreachable_account_still_reminds_and_never_marks(self):
		self.frappe.get_all.return_value = [post()]
		self.fetch.side_effect = RuntimeError("down")
		out = hand.hand_check(SLOT + timedelta(minutes=10))
		self.assertEqual(out, {"matched": [], "reminded": ["SP-1"]})
		self.apply.assert_not_called()

	def test_media_is_not_fetched_when_no_slot_needs_it(self):
		self.frappe.get_all.return_value = []
		hand.hand_check(SLOT)
		self.fetch.assert_not_called()


class TestApplyMatch(unittest.TestCase):
	def setUp(self):
		self.frappe = mock.MagicMock()
		mock.patch.object(hand, "frappe", self.frappe).start()
		self.log = mock.patch.object(hand.resume, "write_log").start()
		self.tell = mock.patch.object(hand, "tell").start()
		self.addCleanup(mock.patch.stopall)

	def test_published_from_the_account(self):
		self.frappe.db.get_value.return_value = "Scheduled"
		hand.apply_match({"post": post(), "media": media(), "time": SLOT})
		f = self.frappe.db.set_value.call_args.args[2]
		self.assertEqual((f["status"], f["posted_by"], f["posted_how"], f["ig_media_id"]), ("Published", "instagram", "matched", "M1"))
		self.assertEqual(self.log.call_args.args[2], "matched")
		self.tell.posted.assert_called_once_with("SP-1")

	def test_never_un_posts_or_repeats(self):
		self.frappe.db.get_value.return_value = "Published"
		hand.apply_match({"post": post(), "media": media(), "time": SLOT})
		self.frappe.db.set_value.assert_not_called()


if __name__ == "__main__":
	unittest.main()
