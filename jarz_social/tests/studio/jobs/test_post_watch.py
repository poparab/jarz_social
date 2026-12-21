"""post_watch: a system post due within slot_lookahead_h that its own checks would stop is flagged on Today and told
to the founder and the lead once a day (SP-2026-00256, 20 Dec 2026: a post left on v3 after v4 to v6 were added)."""

from __future__ import annotations

import unittest
from datetime import timedelta
from unittest import mock

from jarz_social.services.studio import approval, calendar_api, notify
from jarz_social.services.studio.jobs import base, post_watch
from jarz_social.tests.studio.jobs._world import NOW, World

LOOKAHEAD = 48
NOT_CURRENT = {"code": "not_current", "severity": "block", "message": "A newer version of the piece exists: this one is no longer the current version."}  # fmt: skip


def post(name="SP-1", hours=40, mode="By system", status="Scheduled", checks=(NOT_CURRENT,), **kw):
	return {
		"name": name, "title": f"Piece of {name}", "channel": "Feed reel", "slot": NOW + timedelta(hours=hours),
		"posting_mode": mode, "status": status, "checks": list(checks), **kw,
	}  # fmt: skip


class TestDecide(unittest.TestCase):
	def keys(self, posts):
		return [w["key"] for w in post_watch.decide(posts, NOW, LOOKAHEAD)]

	def test_a_post_on_a_version_that_is_not_current_two_days_out_is_flagged(self):
		out = post_watch.decide([post(hours=44)], NOW, LOOKAHEAD)
		self.assertEqual(len(out), 1)
		w = out[0]
		self.assertEqual((w["key"], w["level"], w["owner"]), ("post-watch:SP-1", "stop", ""))
		self.assertEqual(w["ids"], {"post": "SP-1", "route": "/calendar/post/SP-1", "codes": ["not_current"]})
		self.assertIn("Piece of SP-1", w["text"])
		self.assertIn("Feed reel", w["text"])
		self.assertIn("A newer version of the piece exists", w["text"])
		self.assertIn("will not go out", w["text"])
		self.assertIn("Fri", w["text"])  # NOW is Wed 14:00; +44 h is Fri 10:00: the day is named
		self.assertEqual(w["title"], "Will not go out: Piece of SP-1")
		self.assertIn("10:00", w["body"])

	def test_only_the_window_counts(self):
		self.assertEqual(self.keys([post("SP-past", hours=-1), post("SP-in", hours=1), post("SP-edge", hours=48), post("SP-far", hours=49)]), ["post-watch:SP-in", "post-watch:SP-edge"])  # fmt: skip

	def test_a_hand_post_stuck_before_the_posters_list_is_flagged(self):
		# 21 Dec 2026: 124 hand stories stayed Draft behind a stopped pre-flight, with nobody told
		stop = {"code": "preflight", "severity": "block", "message": "Persona is empty."}
		posts = [post("SP-hd", mode="By hand", status="Draft", checks=[stop]), post("SP-hc", mode="By hand", status="Checked", checks=[stop])]
		self.assertEqual(self.keys(posts), ["post-watch:SP-hc", "post-watch:SP-hd"])

	def test_by_hand_cancelled_published_and_failed_posts_are_left_out(self):
		posts = [
			post("SP-hand", mode="By hand"), post("SP-cancel", status="Cancelled"), post("SP-pub", status="Published"),
			post("SP-failed", status="Failed"), post("SP-draft", status="Draft"), post("SP-checked", status="Checked"),
		]  # fmt: skip
		self.assertEqual(self.keys(posts), ["post-watch:SP-checked", "post-watch:SP-draft"])  # same slot: by name

	def test_warnings_alone_do_not_flag_and_each_code_is_said_once(self):
		warn = {"code": "R6", "severity": "warn", "message": "Same piece again soon."}
		gate = {"code": "gate_failed", "severity": "block", "message": "The machine gate fails."}
		self.assertEqual(self.keys([post(checks=[warn])]), [])
		out = post_watch.decide([post(checks=[warn, NOT_CURRENT, gate, NOT_CURRENT])], NOW, LOOKAHEAD)
		self.assertEqual(out[0]["ids"]["codes"], ["not_current", "gate_failed"])

	def test_soonest_first(self):
		self.assertEqual(self.keys([post("SP-b", hours=30), post("SP-a", hours=3)]), ["post-watch:SP-a", "post-watch:SP-b"])


class TestReusesThePublisherCheck(unittest.TestCase):
	"""The job adds no rule of its own: ``post_checks`` turns what ``approval.publishable`` says into the stop signs."""

	def facts(self, current):
		return {
			"studio_live": True,
			"piece": {"name": "PC-17", "stage": "Approved"},
			"version": {"name": "PC-17-v6", "is_current": 1},
			"post_version": {"name": "PC-17-v3", "is_current": current, "review_outcome": "Approved", "piece": "PC-17"},
		}

	def checks(self, current):
		p = {
			"name": "SP-2026-00256", "status": "Scheduled", "posting_mode": "By system", "studio_channel": "Feed reel",
			"studio_piece": "PC-17", "studio_version": "PC-17-v3", "approval_hash": "h", "content_hash": "h",
		}  # fmt: skip
		with mock.patch.object(calendar_api.lifecycle_facts, "load_post_facts", return_value=(p, self.facts(current))), mock.patch.object(
			calendar_api, "_preflight_items", return_value=[]
		):
			return calendar_api.post_checks(p["name"], p, check_rows=[{"post": "SP-other", "code": "R5", "level": "block", "message": "x"}])

	def test_a_post_left_on_an_old_version_carries_the_not_current_stop_sign(self):
		out = self.checks(0)
		self.assertEqual([(c["code"], c["severity"]) for c in out], [("not_current", "block")])
		self.assertEqual(post_watch.blocks(out)[0]["code"], "not_current")
		self.assertEqual(approval.publishable.__module__, "jarz_social.services.studio.approval")

	def test_the_same_post_on_the_current_version_has_no_stop_sign_and_other_posts_rows_are_ignored(self):
		self.assertEqual(self.checks(1), [])


class TestRunner(World):
	def setUp(self):
		super().setUp()
		self.site.add("Studio Rule", name="slot_lookahead_h", rule_key="slot_lookahead_h", default_value=48, unit="hours")
		self.posts = [post("SP-1", hours=44), post("SP-2", hours=20, checks=[])]
		self.load = mock.patch.object(post_watch, "load", side_effect=lambda now, h: [p for p in self.posts])
		self.load.start()
		self.addCleanup(self.load.stop)
		self.rule = mock.patch.object(base, "rule", side_effect=lambda key, on=None: {"slot_lookahead_h": 48}[key])
		self.rule.start()
		self.addCleanup(self.rule.stop)

	def test_live_writes_one_stop_line_and_tells_founder_and_lead_once_a_day(self):
		out = post_watch.run(NOW)
		self.assertEqual((out["status"], out["counts"]["checked"], out["counts"]["flagged"]), ("ok", 2, 1))
		rows = self.signals("jobs-post-watch", resolved=False)
		self.assertEqual([(r["signal_key"], r["level"], r["owner_name"]) for r in rows], [("post-watch:SP-1", "stop", "")])
		notes = self.notes(notify.POST_BLOCKED)
		self.assertEqual(sorted(n["for_user"] for n in notes), ["a@x.test", "ali@x.test"])
		self.assertEqual({n["link"] for n in notes}, {"/calendar/post/SP-1"})
		self.assertEqual({n["document_name"] for n in notes}, {"SP-1"})
		post_watch.run(NOW + timedelta(hours=1))  # the next hour: same day, nobody is told twice
		self.assertEqual(len(self.notes(notify.POST_BLOCKED)), 2)

	def test_a_fixed_post_drops_off_today(self):
		post_watch.run(NOW)
		self.posts[0]["checks"] = []
		post_watch.run(NOW + timedelta(hours=1))
		self.assertEqual(self.signals("jobs-post-watch", resolved=False), [])

	def test_shadow_writes_the_line_and_tells_nobody(self):
		self.shadow()
		self.assertEqual(post_watch.run(NOW)["status"], "ok")
		self.assertEqual(len(self.signals("jobs-post-watch", resolved=False)), 1)
		self.assertEqual(self.notes(notify.POST_BLOCKED), [])

	def test_the_spec_matches_hooks(self):
		self.assertEqual((post_watch.SPEC.cron, post_watch.SPEC.shadow_ok, post_watch.SPEC.interval_min), ("10 * * * *", True, 60))


if __name__ == "__main__":
	unittest.main()
