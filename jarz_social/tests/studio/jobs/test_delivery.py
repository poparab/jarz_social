"""Quiet hours and digest: the pure planner across midnight and time zones, then the runner."""

from __future__ import annotations

import unittest
from datetime import datetime, time, timedelta, timezone
from unittest import mock

from jarz_social.services.studio import notify
from jarz_social.services.studio.jobs import delivery, transport
from jarz_social.tests.studio.jobs._world import NOW, World

NIGHT = {"quiet_from": "22:00", "quiet_to": "07:00"}


def row(name="nl-1", user="a@x.test", event="studio_version_waiting", created=datetime(2026, 11, 25, 12, 0), read=0):
	return {"name": name, "user": user, "event": event, "created": created, "read": read, "title": "t", "route": "/inbox"}


def plan(rows, prefs, now):
	return delivery.plan_delivery(rows, {"a@x.test": prefs, "b@x.test": {}}, now)


class TestQuietWindow(unittest.TestCase):
	def test_a_window_inside_one_day(self):
		qf, qt = time(13, 0), time(15, 0)
		self.assertFalse(delivery.in_quiet(time(12, 59), qf, qt))
		self.assertTrue(delivery.in_quiet(time(13, 0), qf, qt))
		self.assertTrue(delivery.in_quiet(time(14, 59), qf, qt))
		self.assertFalse(delivery.in_quiet(time(15, 0), qf, qt))  # the end is the first free minute

	def test_a_window_across_midnight(self):
		qf, qt = time(22, 0), time(7, 0)
		for t, quiet in ((time(21, 59), False), (time(22, 0), True), (time(23, 59), True), (time(0, 0), True), (time(6, 59), True), (time(7, 0), False), (time(12, 0), False)):
			self.assertEqual(delivery.in_quiet(t, qf, qt), quiet, t)

	def test_no_window_is_never_quiet(self):
		self.assertFalse(delivery.in_quiet(time(3, 0), None, None))
		self.assertFalse(delivery.in_quiet(time(3, 0), time(22, 0), None))
		self.assertFalse(delivery.in_quiet(time(3, 0), time(8, 0), time(8, 0)))

	def test_when_the_window_closes(self):
		qf, qt = time(22, 0), time(7, 0)
		self.assertEqual(delivery.quiet_end(datetime(2026, 11, 25, 23, 30), qf, qt), datetime(2026, 11, 26, 7, 0))
		self.assertEqual(delivery.quiet_end(datetime(2026, 11, 26, 0, 30), qf, qt), datetime(2026, 11, 26, 7, 0))
		self.assertEqual(delivery.quiet_end(datetime(2026, 11, 25, 14, 5), time(13, 0), time(15, 0)), datetime(2026, 11, 25, 15, 0))

	def test_times_arrive_as_frappe_gives_them(self):
		self.assertEqual(delivery.parse_clock(timedelta(hours=22)), time(22, 0))
		self.assertEqual(delivery.parse_clock("07:30:00"), time(7, 30))
		self.assertEqual(delivery.parse_clock(time(8, 0)), time(8, 0))
		self.assertIsNone(delivery.parse_clock(None))
		self.assertIsNone(delivery.parse_clock(""))


class TestPlanQuietHours(unittest.TestCase):
	def test_a_push_inside_quiet_hours_is_held_until_they_end(self):
		out = plan([row()], NIGHT, datetime(2026, 11, 25, 23, 30))
		self.assertEqual(out["push"], [])
		self.assertEqual((out["hold"][0]["name"], out["hold"][0]["release_at"]), ("nl-1", datetime(2026, 11, 26, 7, 0)))

	def test_after_midnight_it_is_still_held_and_released_the_same_morning(self):
		out = plan([row(created=datetime(2026, 11, 25, 23, 0))], NIGHT, datetime(2026, 11, 26, 0, 40))
		self.assertEqual(out["hold"][0]["release_at"], datetime(2026, 11, 26, 7, 0))

	def test_when_quiet_hours_end_the_held_push_goes(self):
		r = row(created=datetime(2026, 11, 25, 23, 0))
		self.assertEqual(len(plan([r], NIGHT, datetime(2026, 11, 26, 6, 59))["hold"]), 1)
		out = plan([r], NIGHT, datetime(2026, 11, 26, 7, 0))
		self.assertEqual([x["name"] for x in out["push"]], ["nl-1"])

	def test_the_zone_of_now_does_not_matter_cairo_wall_time_does(self):
		winter = datetime(2026, 11, 25, 21, 30, tzinfo=timezone.utc)  # 23:30 in Cairo (UTC+2)
		self.assertEqual(len(plan([row()], NIGHT, winter)["hold"]), 1)
		summer = [row(created=datetime(2026, 7, 1, 20, 0))]
		self.assertEqual(len(plan(summer, NIGHT, datetime(2026, 7, 1, 18, 30, tzinfo=timezone.utc))["push"]), 1)  # 21:30 in Cairo (UTC+3)
		self.assertEqual(len(plan(summer, NIGHT, datetime(2026, 7, 1, 19, 30, tzinfo=timezone.utc))["hold"]), 1)  # 22:30 in Cairo

	def test_a_person_without_preferences_gets_everything_at_once(self):
		out = delivery.plan_delivery([row(user="b@x.test")], {}, datetime(2026, 11, 25, 3, 0))
		self.assertEqual(len(out["push"]), 1)

	def test_the_row_stays_in_the_list_whatever_the_plan(self):
		out = plan([row()], NIGHT, datetime(2026, 11, 25, 23, 30))
		self.assertEqual(out["skip"], [])  # held, not dropped


class TestPlanSkips(unittest.TestCase):
	NOW_ = datetime(2026, 11, 25, 14, 0)

	def test_an_event_the_person_switched_off_is_not_pushed(self):
		out = plan([row()], {"toggles": {"version_waiting": False}}, self.NOW_)
		self.assertEqual((out["push"], out["skip"][0]["why"]), ([], "switched off"))

	def test_a_missing_toggle_means_on_and_the_prefix_is_optional(self):
		self.assertEqual(len(plan([row(event="version_waiting")], {"toggles": {"rated": False}}, self.NOW_)["push"]), 1)
		self.assertEqual(plan([row(event="approve_waiting")], {"toggles": {"version_waiting": False}}, self.NOW_)["skip"][0]["why"], "switched off")

	def test_a_post_that_went_out_is_in_app_only(self):
		out = plan([row(event="studio_post_published")], {}, self.NOW_)
		self.assertEqual((out["push"], out["skip"][0]["why"]), ([], "in-app only"))

	def test_read_and_stale_rows_are_dropped(self):
		out = plan([row("r", read=1), row("old", created=self.NOW_ - timedelta(hours=31)), row("ok", created=self.NOW_ - timedelta(hours=29))], {}, self.NOW_)
		self.assertEqual({s["name"]: s["why"] for s in out["skip"]}, {"r": "read", "old": "stale"})
		self.assertEqual([p["name"] for p in out["push"]], ["ok"])

	def test_an_unknown_event_is_refused_loudly(self):
		with self.assertRaises(ValueError):
			plan([row(event="studio_nonsense")], {}, self.NOW_)


class TestPlanDigest(unittest.TestCase):
	DIGEST = {"digest_enabled": True, "digest_time": "08:00"}
	rows = [
		row("1", event="studio_version_waiting", created=datetime(2026, 11, 25, 9, 0)),
		row("2", event="studio_version_waiting", created=datetime(2026, 11, 25, 17, 0)),
		row("3", event="studio_decision_waiting", created=datetime(2026, 11, 25, 20, 0)),
		row("4", event="studio_rated", created=datetime(2026, 11, 26, 6, 0)),
	]

	def test_before_the_digest_time_nothing_goes_out_for_a_digest_person(self):
		out = plan(self.rows, self.DIGEST, datetime(2026, 11, 26, 7, 59))
		self.assertEqual((out["push"], out["hold"], out["digest"], out["skip"]), ([], [], [], []))

	def test_at_the_digest_time_one_summary_groups_the_singles_by_kind(self):
		out = plan(self.rows, self.DIGEST, datetime(2026, 11, 26, 8, 0))
		self.assertEqual(out["push"], [])
		self.assertEqual(len(out["digest"]), 1)
		d = out["digest"][0]
		self.assertEqual(d["user"], "a@x.test")
		self.assertEqual(d["names"], ["1", "2", "3", "4"])
		self.assertEqual([(x["event"], x["count"], x["route"]) for x in d["lines"]],
			[("version_waiting", 2, "/inbox/approve"), ("decision_waiting", 1, "/inbox"), ("rated", 1, "/pieces")])  # fmt: skip
		self.assertEqual(d["route"], "/today")

	def test_one_digest_a_day(self):
		out = plan(self.rows, {**self.DIGEST, "digest_sent_on": datetime(2026, 11, 26, 8, 0)}, datetime(2026, 11, 26, 9, 0))
		self.assertEqual(out["digest"], [])
		out = plan(self.rows, {**self.DIGEST, "digest_sent_on": datetime(2026, 11, 25, 8, 0)}, datetime(2026, 11, 26, 9, 0))
		self.assertEqual(len(out["digest"]), 1)

	def test_the_default_digest_time_is_08_00(self):
		out = plan(self.rows, {"digest_enabled": True}, datetime(2026, 11, 26, 7, 59))
		self.assertEqual(out["digest"], [])
		self.assertEqual(len(plan(self.rows, {"digest_enabled": True}, datetime(2026, 11, 26, 8, 0))["digest"]), 1)

	def test_no_singles_no_digest(self):
		self.assertEqual(plan([], self.DIGEST, datetime(2026, 11, 26, 9, 0))["digest"], [])

	def test_a_switched_off_kind_is_not_in_the_digest(self):
		out = plan(self.rows, {**self.DIGEST, "toggles": {"rated": False}}, datetime(2026, 11, 26, 8, 0))
		self.assertEqual(out["digest"][0]["names"], ["1", "2", "3"])
		self.assertEqual(out["skip"], [{"name": "4", "why": "switched off"}])

	def test_the_digest_itself_can_be_switched_off(self):
		out = plan(self.rows, {**self.DIGEST, "toggles": {"digest": False}}, datetime(2026, 11, 26, 8, 0))
		self.assertEqual(out["digest"], [])
		self.assertEqual(len(out["skip"]), 4)

	def test_a_digest_time_across_midnight_in_another_zone(self):
		# 23:50 digest time, quiet 22:00 to 07:00: the planner makes the digest, the digest row itself is then held
		prefs = {**self.DIGEST, "digest_time": "23:50", **NIGHT}
		now = datetime(2026, 11, 25, 21, 50, tzinfo=timezone.utc)  # 23:50 in Cairo
		self.assertEqual(len(plan(self.rows[:3], prefs, now)["digest"]), 1)
		held = plan([row("dg", event="studio_digest", created=datetime(2026, 11, 25, 23, 50))], prefs, now + timedelta(minutes=10))
		self.assertEqual((held["push"], held["hold"][0]["release_at"]), ([], datetime(2026, 11, 26, 7, 0)))

	def test_a_digest_notification_is_never_folded_into_a_digest(self):
		out = plan([row("dg", event="studio_digest")], self.DIGEST, datetime(2026, 11, 26, 8, 30))
		self.assertEqual([p["name"] for p in out["push"]], ["dg"])

	def test_the_text(self):
		title, body = delivery.digest_text([{"event": "rated", "label": "A version of your piece was rated", "count": 2, "route": "/pieces"}])
		self.assertEqual(title, "Your daily digest: 2 items")
		self.assertIn("2 x A version of your piece was rated (/pieces)", body)
		self.assertEqual(delivery.digest_text([{"event": "rated", "label": "x", "count": 1, "route": "/pieces"}])[0], "Your daily digest: 1 item")


class TestRunner(World):
	def setUp(self):
		super().setUp()
		self.sent = []
		self.fail_for = set()

		def sender(user, payload):
			if user in self.fail_for:
				raise RuntimeError("push service down")
			self.sent.append((user, payload))
			return True

		p = mock.patch.object(transport, "sender", lambda: sender)
		p.start()
		self.addCleanup(p.stop)
		self.site.tables["Studio Person"][0].update(quiet_from=time(22, 0), quiet_to=time(7, 0))  # Abdelrahman sleeps 22:00-07:00

	def note(self, user="a@x.test", event="version_waiting", when=None, doc="V-1"):
		self.site.clock = when or self.site.clock
		return notify.notify(event, [user], f"{event} title", "body", ("Studio Version", doc), f"/inbox/approve/{doc}")[0]

	def test_a_push_goes_out_with_the_contract_payload_and_only_once(self):
		name = self.note("k@x.test")
		out = delivery.run(NOW)
		self.assertEqual(out["counts"]["pushed"], 1)
		user, payload = self.sent[0]
		self.assertEqual(user, "k@x.test")
		self.assertEqual(payload, {"type": "studio_version_waiting", "route": "/inbox/approve/V-1", "notification_id": name,
			"title": "version_waiting title", "body": "body", "doctype": "Studio Version", "docname": "V-1"})  # fmt: skip
		delivery.run(NOW + timedelta(minutes=10))
		self.assertEqual(len(self.sent), 1)

	def test_a_held_push_waits_for_the_morning_and_goes_once(self):
		self.note("a@x.test", when=datetime(2026, 11, 25, 22, 40))
		self.assertEqual(delivery.run(datetime(2026, 11, 25, 23, 0))["counts"]["held"], 1)
		self.assertEqual(delivery.run(datetime(2026, 11, 26, 6, 50))["counts"]["held"], 1)
		self.assertEqual(self.sent, [])
		delivery.run(datetime(2026, 11, 26, 7, 0))
		self.assertEqual([u for u, _ in self.sent], ["a@x.test"])
		delivery.run(datetime(2026, 11, 26, 7, 10))
		self.assertEqual(len(self.sent), 1)
		self.assertEqual(len(self.notes("version_waiting")), 1)  # the in-app row was there all night

	def test_a_person_on_digest_gets_one_summary_instead_of_singles(self):
		self.site.tables["Studio Person"][2].update(digest_enabled=1, digest_time=time(8, 0))  # Kareem
		for i, event in enumerate(("version_waiting", "rated", "rated")):
			self.note("k@x.test", event, when=datetime(2026, 11, 25, 15, 0), doc=f"V-{i}")
		delivery.run(datetime(2026, 11, 26, 7, 0))
		self.assertEqual(self.sent, [])
		out = delivery.run(datetime(2026, 11, 26, 8, 0))
		self.assertEqual(out["counts"]["digests"], 1)
		digests = self.notes("digest")
		self.assertEqual(len(digests), 1)
		self.assertIn("2 x A version of your piece was rated (/pieces)", digests[0]["email_content"])
		self.assertEqual(digests[0]["link"], "/today")
		delivery.run(datetime(2026, 11, 26, 8, 10))  # the digest row itself is pushed, singles never are
		self.assertEqual([p["type"] for _, p in self.sent], ["studio_digest"])
		delivery.run(datetime(2026, 11, 26, 8, 20))
		self.assertEqual(len(self.notes("digest")), 1)
		self.assertEqual(len(self.sent), 1)

	def test_a_failed_push_is_retried_and_does_not_stop_the_others(self):
		bad = self.note("k@x.test")
		self.note("n@x.test")
		self.fail_for.add("k@x.test")
		out = delivery.run(NOW)
		self.assertEqual((out["status"], out["counts"]["pushed"], out["counts"]["errors"]), ("ok", 1, 1))
		self.assertEqual([u for u, _ in self.sent], ["n@x.test"])
		self.fail_for.clear()
		delivery.run(NOW + timedelta(minutes=10))
		self.assertEqual(sorted(u for u, _ in self.sent), ["k@x.test", "n@x.test"])
		self.assertIn(bad, [p["notification_id"] for _, p in self.sent])

	def test_without_a_push_transport_the_row_stays_in_app_and_is_not_retried(self):
		with mock.patch.object(transport, "sender", lambda: None):
			self.note("k@x.test")
			out = delivery.run(NOW)
		self.assertEqual((out["counts"].get("pushed", 0), out["counts"]["in_app_only"]), (0, 1))

	def test_it_does_not_run_in_shadow_and_a_lock_stops_a_second_worker(self):
		from jarz_social.services.studio.jobs import base

		self.note("k@x.test")
		self.shadow()
		self.assertEqual(delivery.run(NOW)["status"], "shadow")
		self.site.mode = "Live"
		base.acquire_lock("delivery", 600)
		self.assertEqual(delivery.run(NOW)["status"], "locked")
		self.assertEqual(self.sent, [])


if __name__ == "__main__":
	unittest.main()
