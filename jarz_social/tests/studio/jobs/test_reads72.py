"""72-hour reads: ``decide`` at its edges, then the runner with the existing insights pull stubbed."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from unittest import mock

from jarz_social.services.studio.jobs import base, reads72
from jarz_social.tests.studio.jobs._world import NOW, World


def post(name="SP-1", slot="2026-11-20 12:00:00", channel="Feed reel", status="Published", media="ig-1"):
	return {"name": name, "status": status, "studio_channel": channel, "slot_time": slot, "ig_media_id": media}


def decide(posts, done=(), tries=None, today=date(2026, 11, 23), offset=3, max_tries=6):
	return reads72.decide(posts, done, tries or {}, today, offset, max_tries)


class TestHold3(unittest.TestCase):
	def test_it_is_one_hundred_minus_the_skip_rate_to_one_decimal(self):
		from jarz_social.services.studio import readings

		self.assertEqual(readings.hold3_from_skip_rate(23.44), 76.6)
		self.assertEqual(readings.hold3_from_skip_rate("20"), 80.0)
		self.assertEqual(readings.hold3_from_skip_rate(0), 100.0)
		self.assertEqual(reads72.hold3_from_row({"skip_rate": 23.4}), 76.6)

	def test_no_skip_rate_no_hold(self):
		from jarz_social.services.studio import readings

		for v in (None, "", "n/a"):
			self.assertIsNone(readings.hold3_from_skip_rate(v))
		self.assertIsNone(reads72.hold3_from_row({"hold3_pct": 70}))  # only the API's skip rate defines it


class TestDecide(unittest.TestCase):
	def test_the_read_opens_three_days_after_the_slot_date(self):
		self.assertEqual(decide([post()], today=date(2026, 11, 22)), [])
		self.assertEqual(decide([post()], today=date(2026, 11, 23)), [{"post": "SP-1", "action": "fetch", "tries": 0}])

	def test_the_offset_is_the_rule(self):
		self.assertEqual(decide([post()], today=date(2026, 11, 23), offset=5), [])
		self.assertEqual(len(decide([post()], today=date(2026, 11, 25), offset=5)), 1)

	def test_a_post_with_a_read_is_left_alone(self):
		self.assertEqual(decide([post()], done=["SP-1"]), [])

	def test_only_published_reels(self):
		for p in (post(status="Scheduled"), post(channel="Feed static"), post(channel="Story"), post(channel="TikTok")):
			self.assertEqual(decide([p]), [], p)
		self.assertEqual(len(decide([post(channel="Trial reel"), post(name="SP-2", channel="Trial reel → feed")])), 2)

	def test_after_the_limit_it_stops_fetching_and_hands_over(self):
		self.assertEqual(decide([post()], tries={"SP-1": 5}, max_tries=6)[0]["action"], "fetch")
		out = decide([post()], tries={"SP-1": 6}, max_tries=6)[0]
		self.assertEqual((out["action"], out["tries"]), ("give_up", 6))

	def test_a_post_with_no_instagram_id_cannot_be_fetched_at_all(self):
		out = decide([post(media=None)])[0]
		self.assertEqual((out["action"], out["no_media_id"]), ("give_up", True))

	def test_oldest_first(self):
		out = decide([post("B", slot="2026-11-20 15:00:00"), post("A", slot="2026-11-19 09:00:00")], today=date(2026, 11, 25))
		self.assertEqual([o["post"] for o in out], ["A", "B"])


class TestPlanRow(unittest.TestCase):
	def test_a_row_with_a_skip_rate_files(self):
		values, errors = reads72.plan_row(post(), {"skip_rate": 20.0, "reach": 900, "views": 1200, "avg_watch_time_ms": 8000}, NOW, 3)
		self.assertEqual(errors, [])
		self.assertEqual((values["hold3_pct"], values["reach"], values["avg_watch_time_ms"]), (80.0, 900, 8000))

	def test_without_a_skip_rate_it_cannot_file(self):
		values, errors = reads72.plan_row(post(), {"reach": 900}, NOW, 3)
		self.assertIsNone(values)
		self.assertIn("3-second hold is required", errors[0])

	def test_the_window_rule_is_the_one_the_endpoint_uses(self):
		_, errors = reads72.plan_row(post(slot="2026-11-24 12:00:00"), {"skip_rate": 10}, NOW, 3)
		self.assertIn("opens on 2026-11-27", errors[0])


class TestRunner(World):
	def setUp(self):
		super().setUp()
		self.pulls = []
		self.skip_rate = 25.0
		self.fail = False
		self.rule_values = {"read_72h_offset": 3, "read_fetch_max_tries": 2}
		for target, new in (
			(base, mock.patch.object(base, "rule", lambda k, on=None: self.rule_values[k])),
			("defer", mock.patch("jarz_social.services.meta_client.should_defer", lambda *_: False)),
			("pull", mock.patch("jarz_social.services.insights.pull_post", self.pull_post)),
			("filed", mock.patch.object(reads72.lifecycle, "on_read_filed")),
		):
			started = new.start()
			self.addCleanup(new.stop)
			if target == "filed":
				self.on_filed = started
		self.site.add("Studio Piece", name="PC-1", title="Reel one")
		self.site.add("Social Post", name="SP-1", title="Reel one", status="Published", studio_channel="Feed reel", studio_piece="PC-1", slot_time=datetime(2026, 11, 20, 12, 0), ig_media_id="ig-1")
		self.site.add("Social Post", name="SP-2", title="Too early", status="Published", studio_channel="Feed reel", studio_piece="PC-1", slot_time=datetime(2026, 11, 24, 12, 0), ig_media_id="ig-2")

	def pull_post(self, name, bucket="manual"):
		self.pulls.append((name, bucket))
		if self.fail:
			raise RuntimeError("Meta rate limit")
		return self.site.add("Post Results", social_post=name, age_bucket=bucket, pulled_at=NOW, skip_rate=self.skip_rate, reach=900, views=1500)["name"]

	def reads(self):
		return [r for r in self.site.rows("Post Results") if r["age_bucket"] == "72h"]

	def test_a_due_read_is_fetched_stored_and_the_piece_moves_on(self):
		out = reads72.run(NOW)
		self.assertEqual((out["status"], out["counts"]["filed"]), ("ok", 1))
		self.assertEqual(self.pulls, [("SP-1", "manual")])  # SP-2 is not due yet
		row = self.reads()[0]
		self.assertEqual((row["social_post"], row["hold3_pct"], row["source"], row["entered_by"], row["reach"]), ("SP-1", 75.0, "api", "claude", 900))
		self.on_filed.assert_called_once_with("SP-1")

	def test_a_second_run_is_idempotent(self):
		reads72.run(NOW)
		out = reads72.run(NOW)
		self.assertEqual(len(self.reads()), 1)
		self.assertEqual(len(self.pulls), 1)
		self.assertEqual(self.on_filed.call_count, 1)
		self.assertEqual(out["counts"].get("filed", 0), 0)

	def test_a_failed_fetch_is_retried_then_a_signal_and_a_push_replace_the_loop(self):
		self.fail = True
		first = reads72.run(NOW)
		self.assertEqual((first["status"], first["counts"]["retry"]), ("ok", 1))  # a Meta hiccup is not a job failure
		self.assertEqual(self.reads(), [])
		self.assertEqual(self.notes("read_due"), [])
		second = reads72.run(NOW)
		self.assertEqual(second["counts"]["by_hand"], 1)
		sig = self.signals("jobs-reads72", resolved=False)
		self.assertEqual(len(sig), 1)
		self.assertIn("after 2 tries", sig[0]["text"])
		self.assertEqual(sig[0]["level"], "warn")
		self.assertEqual([n["for_user"] for n in self.notes("read_due")], ["a@x.test"])
		self.assertEqual(self.notes("read_due")[0]["link"], "/calendar/post/SP-1")
		calls = len(self.pulls)
		third = reads72.run(NOW)
		self.assertEqual(len(self.pulls), calls)  # it stopped fetching
		self.assertEqual(third["counts"]["by_hand"], 1)
		self.assertEqual(len(self.notes("read_due")), 1)  # one nudge a day

	def test_a_good_fetch_after_a_bad_one_clears_the_count(self):
		self.fail = True
		reads72.run(NOW)
		self.fail = False
		reads72.run(NOW)
		self.assertEqual(len(self.reads()), 1)
		self.assertEqual(self.signals("jobs-reads72", resolved=False), [])

	def test_a_pull_with_no_skip_rate_is_left_to_a_person_and_nothing_is_guessed(self):
		self.skip_rate = None
		out = reads72.run(NOW)
		self.assertEqual(self.reads(), [])
		self.assertEqual((out["counts"].get("retry", 0), out["counts"]["by_hand"]), (0, 1))
		sig = self.signals("jobs-reads72", resolved=False)
		self.assertIn("not available from the API", sig[0]["text"])
		self.assertEqual(len(self.notes("read_due")), 1)
		self.on_filed.assert_not_called()

	def test_a_pull_from_the_last_day_is_reused_not_fetched_again(self):
		self.site.add("Post Results", social_post="SP-1", age_bucket="manual", pulled_at=datetime(2026, 11, 25, 9, 0), skip_rate=40.0, reach=500)
		reads72.run(NOW)
		self.assertEqual(self.pulls, [])
		self.assertEqual(self.reads()[0]["hold3_pct"], 60.0)

	def test_a_bad_post_does_not_stop_the_good_ones(self):
		self.site.add("Social Post", name="SP-0", title="Older", status="Published", studio_channel="Trial reel", studio_piece="PC-1", slot_time=datetime(2026, 11, 18, 12, 0), ig_media_id="ig-0")
		real = self.pull_post

		def flaky(name, bucket="manual"):
			if name == "SP-0":
				raise RuntimeError("deleted on Instagram")
			return real(name, bucket)

		with mock.patch("jarz_social.services.insights.pull_post", flaky):
			out = reads72.run(NOW)
		self.assertEqual([r["social_post"] for r in self.reads()], ["SP-1"])
		self.assertEqual((out["counts"]["filed"], out["counts"]["retry"]), (1, 1))

	def test_a_rate_limit_pause_defers_the_whole_run(self):
		with mock.patch("jarz_social.services.meta_client.should_defer", lambda *_: True):
			out = reads72.run(NOW)
		self.assertEqual(self.pulls, [])
		self.assertEqual(out["counts"]["later"], 1)

	def test_it_does_not_run_in_shadow_and_not_twice_at_once(self):
		self.shadow()
		self.assertEqual(reads72.run(NOW)["status"], "shadow")
		self.site.mode = "Live"
		base.acquire_lock("reads72", 600)
		self.assertEqual(reads72.run(NOW)["status"], "locked")
		self.assertEqual(self.pulls, [])
		self.assertEqual(self.reads(), [])


if __name__ == "__main__":
	unittest.main()
