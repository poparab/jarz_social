"""Who posts what (Abdelrahman, 11 Dec 2026): videos By system, statics and carousels By hand with a named person,
a trial-share Feed reel By hand too. Pure rules, the card state, the reminders and the report."""

import unittest
from datetime import datetime, timedelta

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import post_rules, post_state, words
from jarz_social.services.studio import posting_owner_report as report
from jarz_social.services.studio.publish import hand

SHARE = "Share the trial reel to followers"
SLOT = datetime(2026, 12, 12, 20, 0, 0)


class TestDefaults(unittest.TestCase):
	def test_videos_default_by_system_and_feed_stills_by_hand(self):
		for ch in ("Feed reel", "Trial reel", "Trial reel → feed", "TikTok"):
			self.assertEqual(post_rules.default_posting_mode(ch), "By system", ch)
		for ch in ("Feed static", "Feed carousel", "Story"):
			self.assertEqual(post_rules.default_posting_mode(ch), "By hand", ch)

	def test_a_trial_share_feed_reel_defaults_by_hand(self):
		self.assertEqual(post_rules.default_posting_mode("Feed reel", None, SHARE), "By hand")
		self.assertEqual(post_rules.default_posting_mode("Feed reel", None, None, "Share to followers: trial link"), "By hand")
		self.assertEqual(post_rules.default_posting_mode("Feed reel", None, "new reel"), "By system")

	def test_trial_share_is_only_a_feed_reel_and_ignores_case(self):
		self.assertTrue(post_rules.is_trial_share("Feed reel", "SHARE TO FOLLOWERS"))
		self.assertFalse(post_rules.is_trial_share("TikTok", SHARE))
		self.assertFalse(post_rules.is_trial_share("Feed reel", ""))


class TestVideoByHand(unittest.TestCase):
	def test_a_video_by_hand_is_refused_in_both_languages(self):
		errs = post_rules.video_by_hand_errors("Trial reel", "By hand")
		self.assertEqual(len(errs), 1)
		self.assertEqual(errs[0], "Videos are posted by the Studio, so this post cannot be By hand.")
		self.assertTrue(words.render(errs[0], "ar").startswith("الفيديو"))

	def test_by_system_and_stills_are_fine(self):
		self.assertEqual(post_rules.video_by_hand_errors("Feed reel", "By system"), [])
		self.assertEqual(post_rules.video_by_hand_errors("Feed static", "By hand"), [])

	def test_a_trial_share_is_never_refused_by_hand(self):
		self.assertEqual(post_rules.video_by_hand_errors("Feed reel", "By hand", SHARE), [])
		self.assertEqual(post_rules.video_by_hand_errors("Feed reel", "By hand", None, "Share to followers"), [])


class TestNamedPoster(unittest.TestCase):
	def errs(self, ch="Feed static", mode="By hand", who=None, new="Scheduled", old="Checked", how=None):
		return post_rules.named_poster_errors(old, new, ch, mode, who, how)

	def test_hand_static_and_carousel_need_a_person_before_scheduled(self):
		self.assertTrue(self.errs())
		self.assertTrue(self.errs("Feed carousel", new="Checked", old="Draft"))
		self.assertEqual(self.errs(who="SP-1"), [])

	def test_a_trial_share_reel_needs_one_too(self):
		self.assertTrue(self.errs("Feed reel", how=SHARE))
		self.assertEqual(self.errs("Feed reel", how=SHARE, who="P"), [])

	def test_stories_videos_and_by_system_are_not_blocked(self):
		self.assertEqual(self.errs("Story"), [])
		self.assertEqual(self.errs("Feed reel"), [])
		self.assertEqual(self.errs(mode="By system"), [])

	def test_only_the_move_into_checked_or_scheduled_is_refused(self):
		self.assertEqual(self.errs(new="Draft", old="Draft"), [])
		self.assertEqual(self.errs(new="Scheduled", old="Scheduled"), [])


class TestCardState(unittest.TestCase):
	def derive(self, **kw):
		post = {"status": "Draft", "studio_channel": "Feed static", "posting_mode": "By hand", "slot_time": SLOT, **kw}
		return post_state.derive(post, "Approved", SLOT - timedelta(days=1))

	def test_card_says_needs_a_person(self):
		d = self.derive()
		self.assertEqual((d["state"], d["key"]), (post_state.NEEDS_APPROVAL, "pstate.needs_person"))
		self.assertEqual(words.line("pstate.needs_person"), "Needs a person to post it")

	def test_a_named_person_clears_it(self):
		self.assertNotEqual(self.derive(assignee="SP-1")["key"], "pstate.needs_person")

	def test_stories_are_not_flagged(self):
		self.assertNotEqual(self.derive(studio_channel="Story")["key"], "pstate.needs_person")


def post(name="SP-1", channel="Feed static", **kw):
	return {"name": name, "studio_channel": channel, "status": "Scheduled", "slot_time": SLOT, "assignee": "P", "posting_mode": "By hand", **kw}


class TestReminders(unittest.TestCase):
	def ask(self, now, **kw):
		return [a["kind"] for a in hand.reminders([post(**kw)], [], now, 2, 24)]

	def test_feed_post_is_pushed_thirty_minutes_before(self):
		self.assertEqual(self.ask(SLOT - timedelta(minutes=31)), [])
		self.assertEqual(self.ask(SLOT - timedelta(minutes=30)), [hand.READY])

	def test_feed_post_is_late_after_forty_five_minutes(self):
		self.assertEqual(self.ask(SLOT + timedelta(minutes=44)), [hand.READY])
		self.assertEqual(self.ask(SLOT + timedelta(minutes=45)), [hand.LATE])

	def test_a_trial_share_reel_gets_the_same_timing(self):
		kw = {"channel": "Feed reel", "post_how": SHARE}
		self.assertEqual(self.ask(SLOT - timedelta(minutes=30), **kw), [hand.READY])
		self.assertEqual(self.ask(SLOT + timedelta(minutes=45), **kw), [hand.LATE])

	def test_a_story_keeps_the_old_timing(self):
		self.assertEqual(self.ask(SLOT - timedelta(minutes=30), channel="Story"), [])
		self.assertEqual(self.ask(SLOT + timedelta(minutes=45), channel="Story"), [hand.READY])
		self.assertEqual(self.ask(SLOT + timedelta(hours=2), channel="Story"), [hand.LATE])

	def test_a_system_reel_is_never_reminded(self):
		self.assertEqual(self.ask(SLOT, channel="Feed reel", posting_mode="By system"), [])
		self.assertEqual(self.ask(SLOT, channel="Feed reel"), [])  # By hand but not a share: not a hand-post kind

	def test_a_hand_post_is_ready_for_the_share_only_with_the_text(self):
		self.assertTrue(post_rules.hand_post_ready(status="Scheduled", posting_mode="By hand", studio_channel="Feed reel", post_how=SHARE))
		self.assertFalse(post_rules.hand_post_ready(status="Scheduled", posting_mode="By hand", studio_channel="Feed reel"))


class TestReport(unittest.TestCase):
	def test_it_sorts_the_three_answers(self):
		rows = [
			post("A", assignee=None), post("B", assignee="P"), post("C", "Feed carousel", assignee=None, assignee_team="creators"),
			post("D", "Feed reel", assignee=None, post_how=SHARE), post("E", "Trial reel"), post("F", "Feed reel", post_how=SHARE),
			post("G", "Story", assignee=None), post("H", "Story", assignee="P"),
		]
		got = report.decide(rows)
		self.assertEqual([r["name"] for r in got["hand_without_person"]], ["A", "C", "D"])
		self.assertEqual([r["name"] for r in got["video_by_hand"]], ["E"])
		self.assertEqual(got["stories_without_person"], 1)


class TestUseIsMandatory(unittest.TestCase):
	def test_the_words_exist_in_both_languages(self):
		line = words.line("piece.use_required")
		self.assertTrue(str(line).startswith("Say where this piece is used"))
		self.assertIn("Feed only", words.render(line, "ar"))
		self.assertNotEqual(words.render(line, "ar"), str(line))

	def test_the_report_lists_pieces_with_a_blank_use(self):
		got = report.blank_use([
			{"name": "PC-1", "title": "a", "stage": "Idea", "use": None},
			{"name": "PC-2", "title": "b", "stage": "Idea", "use": "Feed only"},
			{"name": "PC-3", "title": "c", "stage": "Script", "use": ""},
		])
		self.assertEqual([r["name"] for r in got], ["PC-1", "PC-3"])


if __name__ == "__main__":
	unittest.main()
