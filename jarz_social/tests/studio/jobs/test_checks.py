"""The ported fixed-rule checks: reconcile, used_check, caption_check. All three write signals and run in Shadow."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from jarz_social.services.studio import stored_lines
from jarz_social.services.studio.jobs import base, caption_check, reconcile, used_check
from jarz_social.tests.studio.jobs._world import NOW, World

TH = {"missing_after_min": 180, "late_after_min": 120, "drift_days": 7}


# ------------------------------------------------------------------ reconcile


def planned(name="SP-1", slot=NOW - timedelta(hours=4), status="Scheduled", **kw):
	return {"name": name, "title": "Reel one", "status": status, "slot_time": slot, "studio_channel": "Feed reel", "assignee_name": None, **kw}


def actual(name="instagram:1", at=NOW - timedelta(hours=2), post=None, match="", **kw):
	return {"name": name, "platform": "instagram", "kind": "reel", "posted_at": at, "post": post, "match": match, **kw}


class TestReconcileDecide(unittest.TestCase):
	def keys(self, posts, actuals):
		return sorted(r["key"] for r in reconcile.decide(posts, actuals, NOW, TH))

	def test_a_planned_post_is_missing_only_after_the_grace_time(self):
		self.assertEqual(self.keys([planned(slot=NOW - timedelta(minutes=179))], []), [])
		self.assertEqual(self.keys([planned(slot=NOW - timedelta(minutes=181))], []), ["missing:SP-1"])

	def test_every_planned_state_counts_but_published_and_cancelled_do_not(self):
		for status in ("Draft", "Checked", "Scheduled", "Failed"):
			self.assertEqual(self.keys([planned(status=status)], []), ["missing:SP-1"], status)
		for status in ("Published", "Cancelled", "Publishing"):
			self.assertEqual(self.keys([planned(status=status)], []), [], status)

	def test_missing_is_a_stop_sign_and_names_who_holds_it(self):
		row = reconcile.decide([planned(assignee_name="Kareem")], [], NOW, TH)[0]
		self.assertEqual((row["level"], row["owner"]), ("stop", "Kareem"))
		self.assertIn("4 hours ago", row["text"])
		self.assertEqual(reconcile.decide([planned()], [], NOW, TH)[0]["owner"], "Ali")

	def test_an_actual_with_no_post_is_unplanned_unless_ignored_or_old(self):
		self.assertEqual(self.keys([], [actual()]), ["unplanned:instagram:1"])
		self.assertEqual(self.keys([], [actual(match="ignored")]), [])
		self.assertEqual(self.keys([], [actual(at=NOW - timedelta(days=8))]), [])
		self.assertEqual(self.keys([], [actual(at=None)]), [])

	def test_a_matched_actual_far_from_its_slot_is_late_or_early(self):
		pub = planned(status="Published", slot=NOW - timedelta(hours=5))
		self.assertEqual(self.keys([pub], [actual(post="SP-1", at=NOW - timedelta(hours=3))]), [])  # exactly 120 minutes: not past it
		self.assertEqual(self.keys([pub], [actual(post="SP-1", at=NOW - timedelta(hours=2, minutes=59))]), ["late:SP-1"])
		row = reconcile.decide([pub], [actual(post="SP-1", at=NOW - timedelta(hours=8))], NOW, TH)[0]
		self.assertIn("early", row["text"])

	def test_a_matched_actual_on_time_is_fine(self):
		pub = planned(status="Published", slot=NOW - timedelta(hours=3))
		self.assertEqual(self.keys([pub], [actual(post="SP-1", at=NOW - timedelta(hours=3, minutes=-30))]), [])

	def test_naive_and_aware_times_compare_in_cairo_time(self):
		from datetime import timezone

		slot = datetime(2026, 11, 25, 9, 0)  # Cairo
		posted = datetime(2026, 11, 25, 7, 5, tzinfo=timezone.utc)  # 09:05 in Cairo: on time
		pub = planned(status="Published", slot=slot)
		self.assertEqual(self.keys([pub], [actual(post="SP-1", at=posted)]), [])


class TestReconcileRunner(World):
	def test_it_runs_in_shadow_writes_only_signals_and_resolves_when_fixed(self):
		self.shadow()
		self.site.add("Social Post", name="SP-1", title="Reel one", status="Scheduled", studio_channel="Feed reel", studio_piece="PC-1", slot_time=NOW - timedelta(hours=5), assignee="kareem")
		self.site.add("Studio Actual", name="instagram:9", platform="instagram", kind="reel", posted_at=NOW - timedelta(hours=1), post=None, match="")
		out = reconcile.run(NOW)
		self.assertEqual((out["status"], out["counts"]["found"]), ("ok", 2))
		rows = {r["signal_key"]: r for r in self.signals("jobs-reconcile", resolved=False)}
		self.assertEqual(sorted(rows), ["missing:SP-1", "unplanned:instagram:9"])
		self.assertEqual(rows["missing:SP-1"]["owner_name"], "Kareem")
		self.assertEqual(self.notes(), [])
		self.site.set_value("Social Post", "SP-1", "status", "Published")
		reconcile.run(NOW + timedelta(minutes=10))
		self.assertEqual([r["signal_key"] for r in self.signals("jobs-reconcile", resolved=False)], ["unplanned:instagram:9"])

	def test_an_old_planned_post_outside_the_window_is_ignored(self):
		self.site.add("Social Post", name="SP-OLD", status="Scheduled", studio_piece="PC-1", slot_time=NOW - timedelta(days=9))
		self.assertEqual(reconcile.run(NOW)["counts"]["found"], 0)


# ------------------------------------------------------------------ used_check


class TestUsedDecide(unittest.TestCase):
	def asset(self, uses, count=None, status="Used"):
		return {"name": "AS-1", "title": "Pour shot", "status": status, "used_count": len(uses) if count is None else count, "uses": uses}

	def test_two_uses_less_than_the_minimum_apart(self):
		rows = used_check.decide_assets([self.asset([datetime(2026, 11, 1), datetime(2026, 11, 14)])], 14)
		self.assertEqual([r["key"] for r in rows], ["soon:AS-1"])
		self.assertEqual(used_check.decide_assets([self.asset([datetime(2026, 11, 1), datetime(2026, 11, 15)])], 14), [])

	def test_the_closest_pair_is_found_among_many(self):
		uses = [datetime(2026, 10, 1), datetime(2026, 11, 1), datetime(2026, 11, 3)]
		self.assertIn("2026-11-01", used_check.decide_assets([self.asset(uses)], 14)[0]["text"])

	def test_the_stored_count_and_the_status_are_checked(self):
		rows = used_check.decide_assets([self.asset([datetime(2026, 11, 1)], count=0, status="New")], 14)
		self.assertEqual(sorted(r["key"] for r in rows), ["count:AS-1", "mark:AS-1"])
		self.assertEqual(used_check.decide_assets([self.asset([])], 14), [])

	def test_the_same_piece_in_one_family_twice_in_two_weeks(self):
		def p(name, channel, day, status="Scheduled", piece="PC-1"):
			return {"name": name, "studio_piece": piece, "studio_channel": channel, "status": status, "slot_time": datetime(2026, 11, day, 12), "piece_title": "Reel one"}

		rows = used_check.decide_pieces([p("a", "Feed reel", 1), p("b", "Feed static", 10)], 14)
		self.assertEqual([r["key"] for r in rows], ["piece:PC-1:feed"])
		self.assertEqual(used_check.decide_pieces([p("a", "Feed reel", 1), p("b", "Trial reel", 3)], 14), [])  # different families
		self.assertEqual(used_check.decide_pieces([p("a", "Feed reel", 1), p("b", "Feed reel", 3, "Cancelled")], 14), [])
		self.assertEqual(used_check.decide_pieces([p("a", "Feed reel", 1), p("b", "Feed reel", 3, piece="PC-2")], 14), [])
		self.assertEqual(used_check.decide_pieces([p("a", "Story", 1), p("b", "Story", 2)], 14), [])
		self.assertEqual(used_check.decide_pieces([p("a", "Feed reel", 1), p("b", "Feed reel", 15)], 14), [])


class TestUsedRunner(World):
	def test_uses_come_from_frames_and_from_versions_that_hold_the_media(self):
		s = self.site
		s.add("Studio Asset", name="AS-1", title="Pour shot", status="New", used_count=0, archived=0, hidden=0, media="M-1")
		s.add("Studio Asset", name="AS-2", title="Frame", status="Used", used_count=1, archived=0, hidden=0, media="M-2")
		s.add("Studio Version Frame", parent="V-9", parenttype="Studio Version", asset="AS-2", status="posted", set_at=datetime(2026, 11, 20, 9, 0))
		s.add("Studio Version Frame", parent="V-9", parenttype="Studio Version", asset="AS-2", status="skipped", set_at=datetime(2026, 11, 21, 9, 0))
		s.add("Studio Version Media", parent="V-1", parenttype="Studio Version", media="M-1")
		s.add("Studio Version", name="V-1", creation=datetime(2026, 11, 2))
		s.add("Social Post", name="SP-1", studio_version="V-1", studio_piece="PC-1", studio_channel="Feed reel", status="Scheduled", slot_time=datetime(2026, 11, 24, 12))
		self.shadow()
		out = used_check.run(NOW)
		self.assertEqual(out["status"], "ok")
		keys = sorted(r["signal_key"] for r in self.signals("jobs-used", resolved=False))
		self.assertEqual(keys, ["count:AS-1", "mark:AS-1"])  # AS-2 is fine: one posted frame, the skipped one does not count
		self.assertEqual(self.notes(), [])
		self.assertEqual(self.site.row("Studio Asset", "AS-1")["status"], "New")  # nothing is marked by this job


# ------------------------------------------------------------------ caption_check

GOOD = "عزومة تليق بيك\n#JarzEgypt #Jarz"


def cpost(caption=GOOD, name="SP-1", channel="Feed reel", status="Scheduled", day=26, version="V-1", slot=None):
	return {"name": name, "title": "Reel one", "status": status, "slot_time": slot or datetime(2026, 11, day, 18), "studio_channel": channel, "studio_version": version, "caption": caption, "assignee_name": None}


BANNED = [{"word": "cheap", "kind": "Banned"}, {"word": "جرة", "kind": "Banned"}, {"word": r"buy \d get \d", "kind": "Offer pattern"}]
BLOCKED = [{"label": "Carrot Cake", "keywords": ["carrot", "جزر"]}]


def check(posts, today=date(2026, 11, 25), blocked=BLOCKED):
	return caption_check.decide(posts, BANNED, blocked, today)


class TestCaptionDecide(unittest.TestCase):
	def test_a_good_caption_passes(self):
		self.assertEqual(check([cpost()]), [])

	def test_the_machine_gate_caption_rules(self):
		rows = check([cpost("Cheerful English start #Jarz #a #b #c #d #e", name="a"), cpost("", name="b")])
		text = {r["ids"]["post"]: r["text"] for r in rows}
		self.assertIn("start in Arabic", text["a"])
		self.assertIn("#JarzEgypt", text["a"])
		self.assertIn("at most 5 hashtags", text["a"])
		self.assertIn("no caption yet", text["b"])

	def test_banned_words_and_offers(self):
		rows = check([cpost(GOOD + "\ncheap and a جرة, buy 3 get 1")])
		self.assertIn("Banned words: cheap, جرة, buy 3 get 1.", stored_lines.plain_text(rows[0]["text"]))  # as stored: no direction marks
		self.assertEqual(check([cpost(GOOD + " cheaper is not the word")]), [])  # whole words only for Latin

	def test_a_blocked_name_such_as_a_paused_flavour(self):
		rows = check([cpost(GOOD + " Carrot is back"), cpost(GOOD + " كيك الجزر", name="b")])
		self.assertEqual(len(rows), 2)
		self.assertIn("Names Carrot Cake", rows[0]["text"])
		self.assertEqual(check([cpost(GOOD + " Carrots are orange")]), [])  # whole word

	def test_which_posts_are_looked_at(self):
		self.assertEqual(check([cpost("", day=25)])[0]["key"], "caption:SP-1")  # today
		self.assertEqual(len(check([cpost("", slot=datetime(2026, 12, 2, 18))])), 1)  # the last day of the window
		for p in (cpost("", day=24), cpost("", slot=datetime(2026, 12, 3, 18)), cpost("", status="Published"), cpost("", channel="Story"), cpost("", version=None)):
			self.assertEqual(check([p]), [], p)

	def test_the_flavour_keywords(self):
		kw = caption_check.keywords_of({"flavour_name": "Carrot Cake", "name_keywords": "carrot, جزر\nكاروت"})
		self.assertEqual(kw, ["Carrot Cake", "carrot", "جزر", "كاروت"])


class TestCaptionRunner(World):
	def test_it_checks_the_upcoming_week_in_shadow_and_the_list_shrinks_as_captions_are_fixed(self):
		self.shadow()
		s = self.site
		s.add("Social Post", name="SP-1", title="Reel one", status="Scheduled", studio_channel="Feed reel", studio_version="V-1", slot_time=datetime(2026, 11, 26, 18), caption="no arabic here", assignee="noor")
		s.add("Social Post", name="SP-2", title="Fine", status="Scheduled", studio_channel="Feed static", studio_version="V-2", slot_time=datetime(2026, 11, 27, 18), caption=GOOD)
		s.add("Studio Flavour", name="carrot", flavour_name="Carrot Cake", status="paused", archived=0, name_keywords="carrot")
		with mock.patch.object(caption_check.lifecycle_facts, "_banned_words", return_value=BANNED):
			out = caption_check.run(NOW)
			self.assertEqual((out["status"], out["counts"]["checked"], out["counts"]["flagged"]), ("ok", 2, 1))
			rows = self.signals("jobs-captions", resolved=False)
			self.assertEqual((rows[0]["signal_key"], rows[0]["owner_name"]), ("caption:SP-1", "Noor"))
			self.site.set_value("Social Post", "SP-1", "caption", GOOD)
			caption_check.run(NOW + timedelta(hours=1))
		self.assertEqual(self.signals("jobs-captions", resolved=False), [])
		self.assertEqual(self.notes(), [])

	def test_a_locked_job_does_nothing(self):
		base.acquire_lock("caption_check", 600)
		self.assertEqual(caption_check.run(NOW)["status"], "locked")


if __name__ == "__main__":
	unittest.main()
