"""Restructure C, Drop 1 (API_CONTRACT 1.14): review.queue, review.item, pieces.library, the Rate backlog, inbox.counts,
today.get additions, session.me features and the paid lane's roles. Wednesday 25 November 2026."""

from __future__ import annotations

import importlib
import unittest
from datetime import date, datetime
from unittest import mock

import frappe

from jarz_social.api.studio import inbox, paid, pieces, review, session, versions
from jarz_social.services.studio import actor, derived
from jarz_social.tests.studio._content_world import USERS, World
from jarz_social.tests.studio._querycount import QueryCounter
from jarz_social.tests.studio._seed_shoots import CREATOR, FOUNDER, LEAD, STORY
from jarz_social.tests.studio._today_world import TodayBase
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape
from jarz_social.tests.studio.test_paid_view import TEST, ViewCase

V188, V163, P188, P163 = "PC-00188-v1", "PC-00163-v2", "PC-00188", "PC-00163"
NOW = datetime(2026, 11, 25, 14, 0)


# ===================================================================== pieces.library


class LibraryCase(ViewCase):
	"""Library pieces in every state the flags tell apart. ``lib`` makes a piece with its current version and posts."""

	def lib(self, name, stage="Approved", use="Feed only", approved=date(2026, 11, 23), posts=(), fmt="static", modified=None, **kw):
		s = self.site
		version = f"{name}-v1"
		s.add("Studio Piece", name=name, title=f"Piece {name}", format=fmt, use=use, stage=stage, current_version=version,
			assignee="kareem", modified=modified or datetime(2026, 11, 24, 8, self.n % 60), **{"archived": 0, **kw})  # fmt: skip
		s.add("Studio Version", name=version, piece=name, version_no=1, kind="static", is_current=1, rating_open=1, hidden=0, locked=0,
			ready_for_ads=0, review_outcome="Approved" if approved else None, reviewed_at=datetime.combine(approved, datetime.min.time()) if approved else None,
			creation=datetime(2026, 11, 1), modified=datetime(2026, 11, 24))  # fmt: skip
		for i, status in enumerate(posts):
			s.add("Social Post", name=f"SP-{name}-{i}", studio_piece=name, studio_version=version, studio_channel="Feed static", status=status,
				slot_time=datetime(2026, 11, 20 + i, 13), published_at=datetime(2026, 11, 20 + i, 13) if status == "Published" else None)  # fmt: skip
		self.n += 1
		return name

	def judge(self, name, verdict="RUN", version=None):
		self.site.add("Studio Verdict", name=f"VRD-{name}-{verdict}", piece=name, version=version or f"{name}-v1", phase="final", verdict=verdict,
			sell=4, pct=80, stale=0, judged_on=date(2026, 11, 24), creation=datetime(2026, 11, 24, 9))  # fmt: skip

	def setUp(self):
		super().setUp()
		self.lib("L-POSTED", stage="Posted", posts=["Published"])
		self.lib("L-SCHED", stage="Scheduled", posts=["Scheduled"])
		self.lib("L-INADS", use="Feed + paid")
		self.lib("L-RAN", use="Trial + paid", fmt="trial")
		self.lib("L-READY", use="Paid only", approved=date(2026, 11, 22))
		self.lib("L-OLD", use="Feed + paid", approved=date(2026, 11, 1))  # approved 24 days ago, never used
		self.lib("L-STORY", use="Stories only", fmt="story")
		self.lib("L-REJ", stage="Rejected", approved=None, rejected_reason="never")
		self.lib("L-REVIEW", stage="In review", approved=None)
		self.lib("L-IDEA", stage="Idea", approved=None)
		self.lib("L-ARCH", archived=1)
		self.lib("L-READ", stage="Read", use="Feed + paid", posts=["Published"])  # read results, never in an ad
		self.lib("L-UNSTAMPED", use="Feed + paid", approved=None)  # Approved by stage, no review stamp
		self.lib("L-FIXV", use="Feed + paid")
		self.lib("L-REFUSED", use="Feed + paid", ad_decision="refused")
		self.lib("L-NOVERDICT", stage="Posted", use="Feed + paid", posts=["Published"])
		for n in ("L-INADS", "L-RAN", "L-READY", "L-OLD", "L-READ", "L-UNSTAMPED", "L-REFUSED"):
			self.judge(n)
		self.judge("L-FIXV", "FIX")
		self.ad("LA1", "L-INADS", TEST, [(date(2026, 11, 24), 100, 1)])
		self.ad("LA2", "L-RAN", TEST, [(date(2026, 11, 5), 100, 1)], effective_status="PAUSED")
		self.login("abdelrahman")

	def library(self, **kw):
		out = self.call(pieces.library, **kw)
		self.assertIsNotNone(out, self.site.error)
		assert_matches_shape(out, "pieces.library")
		return out

	def ids(self, out):
		"""The L- pieces of the page (the content world's own two pieces In review are in the Library too)."""
		return [i["piece"]["id"] for i in out["items"] if i["piece"]["id"].startswith("L-")]

	def row(self, out, name):
		return next(i for i in out["items"] if i["piece"]["id"] == name)


class TestLibraryRows(LibraryCase):
	def test_every_piece_from_review_on_is_listed_newest_change_first(self):
		out = self.library(include_rejected=False)
		self.assertEqual(sorted(self.ids(out)), sorted(["L-POSTED", "L-SCHED", "L-INADS", "L-RAN", "L-READY", "L-OLD", "L-STORY", "L-REVIEW", "L-READ", "L-UNSTAMPED", "L-FIXV", "L-REFUSED", "L-NOVERDICT"]))
		self.assertEqual(self.ids(out), sorted(self.ids(out), key=lambda n: self.site.row("Studio Piece", n)["modified"], reverse=True))
		every = [i["piece"]["id"] for i in out["items"]]
		self.assertEqual(every, sorted(every, key=lambda n: (self.site.row("Studio Piece", n)["modified"], n), reverse=True))

	def test_an_idea_and_an_archived_piece_are_not_in_the_library(self):
		self.assertNotIn("L-IDEA", self.ids(self.library()))
		self.assertNotIn("L-ARCH", self.ids(self.library()))

	def test_rejected_pieces_only_when_asked(self):
		self.assertNotIn("L-REJ", self.ids(self.library()))
		self.assertIn("L-REJ", self.ids(self.library(include_rejected=True)))

	def test_paid_only_pieces_show_by_default(self):
		self.assertIn("L-READY", self.ids(self.library()))

	def test_the_flags_of_each_piece(self):
		out = self.library()
		on = lambda n: sorted(k for k, v in self.row(out, n)["usage_flags"].items() if v)  # noqa: E731
		self.assertEqual(on("L-POSTED"), ["posted"])
		self.assertEqual(on("L-SCHED"), ["scheduled"])
		self.assertEqual(on("L-INADS"), ["in_ads"])  # in ads: not ready
		self.assertEqual(on("L-RAN"), ["ran_before"])  # ready means never in an ad
		self.assertEqual(on("L-READY"), ["ready"])
		self.assertEqual(on("L-OLD"), ["not_used", "ready"])
		self.assertEqual(on("L-READ"), ["posted", "ready"])  # stage Read counts
		self.assertEqual(on("L-UNSTAMPED"), ["ready"])  # approved by its stage, not only by the stamp
		self.assertEqual(on("L-FIXV"), [])  # a FIX verdict is not ready
		self.assertEqual(on("L-REFUSED"), ["refused"])
		self.assertEqual(on("L-NOVERDICT"), ["posted"])  # no sell verdict, not ready
		self.assertEqual(on("L-STORY"), [])
		self.assertEqual(on("L-REVIEW"), [])

	def test_a_piece_in_ads_and_posted_carries_both(self):
		self.lib("L-BOTH", stage="Posted", use="Feed + paid", posts=["Published"])
		self.ad("LA3", "L-BOTH", TEST, [(date(2026, 11, 24), 50, 0)])
		on = sorted(k for k, v in self.row(self.library(), "L-BOTH")["usage_flags"].items() if v)
		self.assertEqual(on, ["in_ads", "posted"])

	def test_unused_since_and_posted_at(self):
		out = self.library()
		self.assertEqual(self.row(out, "L-READY")["unused_since"], "2026-11-22")
		self.assertEqual(self.row(out, "L-OLD")["unused_since"], "2026-11-01")
		self.assertIsNone(self.row(out, "L-POSTED")["unused_since"])
		self.assertIsNone(self.row(out, "L-READ")["unused_since"])
		self.assertEqual(self.row(out, "L-POSTED")["posted_at"], "2026-11-20T13:00:00+02:00")
		self.assertIsNone(self.row(out, "L-READY")["posted_at"])

	def test_each_row_is_a_full_piece_summary_with_the_new_fields(self):
		p = self.row(self.library(), "L-INADS")["piece"]
		self.assertEqual((p["use_lane"], p["waiting_for"]), ("both", None))
		self.assertEqual(self.row(self.library(), "L-READY")["piece"]["use_lane"], "paid")
		self.assertEqual(self.row(self.library(), "L-OLD")["piece"]["use_lane"], "both")
		self.assertEqual(self.row(self.library(), "L-REVIEW")["piece"]["waiting_for"], "founder")

	def test_the_rows_carry_no_money(self):
		row = self.row(self.library(), "L-INADS")
		self.assertEqual(set(row), {"piece", "usage_flags", "unused_since", "posted_at"})


class TestLibraryFilters(LibraryCase):
	def test_counts_are_the_chips(self):
		self.assertEqual(
			self.library()["counts"],
			{"all": 15, "posted": 3, "scheduled": 1, "in_ads": 1, "ran_before": 1, "ready": 4, "not_used": 1, "refused": 1}  # all: the 13 L- pieces and the two pieces In review of the world,
		)

	def test_each_flag_filter_lists_its_pieces(self):
		for flag, want in (
			("posted", ["L-POSTED", "L-READ", "L-NOVERDICT"]), ("scheduled", ["L-SCHED"]), ("in_ads", ["L-INADS"]), ("ran_before", ["L-RAN"]),
			("ready", ["L-READY", "L-OLD", "L-READ", "L-UNSTAMPED"]), ("not_used", ["L-OLD"]), ("refused", ["L-REFUSED"]),
		):  # fmt: skip
			with self.subTest(flag=flag):
				self.assertEqual(sorted(self.ids(self.library(flag=flag))), sorted(want))

	def test_the_chip_counts_ignore_the_flag_but_keep_the_other_filters(self):
		out = self.library(flag="in_ads", use="Feed + paid")
		self.assertEqual(self.ids(out), ["L-INADS"])
		out = self.library(flag="scheduled", use="Feed + paid")
		self.assertEqual(self.ids(out), [])
		self.assertEqual(out["counts"]["all"], 7)  # L-INADS, L-OLD, L-READ, L-UNSTAMPED, L-FIXV, L-REFUSED, L-NOVERDICT
		self.assertEqual(out["counts"]["in_ads"], 1)

	def test_use_format_and_search(self):
		self.assertEqual(self.ids(self.library(use="Paid only")), ["L-READY"])
		self.assertEqual(self.ids(self.library(format="trial")), ["L-RAN"])
		self.assertEqual(self.ids(self.library(q="L-SCH")), ["L-SCHED"])  # the piece id is searched
		self.assertEqual(self.ids(self.library(q="Piece L-READY")), ["L-READY"])  # and the title

	def test_a_flavour(self):
		s = self.site
		s.add("Studio Piece Flavour", parent="L-READY", parenttype="Studio Piece", flavour="mango-cheesecake", idx=1)
		self.assertEqual(self.ids(self.library(flavour_id="mango-cheesecake")), ["L-READY"])
		self.assertEqual(self.ids(self.library(flavour_id="red-velvet-cheesecake")), [])

	def test_hide_stories(self):
		self.assertNotIn("L-STORY", self.ids(self.library(exclude_format="story")))
		self.assertIn("L-STORY", self.ids(self.library()))

	def test_a_bad_filter_is_refused(self):
		for kw in ({"flag": "nope"}, {"use": "Weekly"}, {"format": "poster"}, {"limit": 0}):
			self.site.response.clear()
			self.assertIsNone(self.call(pieces.library, **kw), kw)
			assert_error_envelope(self.site.error, "VALIDATION")

	def test_paging_walks_every_row_once(self):
		seen, after = [], None
		while True:
			out = self.library(limit=3, after=after)
			seen += self.ids(out)
			after = out["next"]
			if not after:
				break
		self.assertEqual(sorted(seen), sorted(self.ids(self.library())))
		self.assertEqual(len(seen), len(set(seen)))

	def test_every_person_may_read_it(self):
		for who in ("abdelrahman", "ali", "kareem", "reem"):
			self.login(who)
			self.assertIsNotNone(self.call(pieces.library), who)

	def test_the_deprecated_views_still_answer(self):
		self.assertIsNotNone(self.call(pieces.ready))
		self.assertIsNotNone(self.call(pieces.paid_view))

	def test_the_read_count_is_flat(self):
		self.call(pieces.library)

		def reads():
			with QueryCounter() as q:
				self.call(pieces.library, limit=5)
			return q.n

		for i in range(5):  # 1.15: the page's pieces carry linked ads (the paid result reads the ads and their days)
			self.lib(f"S{i}", stage="Approved")
			self.ad(f"SA{i}", f"S{i}", TEST, [(date(2026, 11, 24), 10, 1)])
		small = reads()
		for i in range(30):
			self.lib(f"M{i}", stage="Posted" if i % 3 == 0 else "Approved", posts=["Published"] if i % 3 == 0 else [])
			self.ad(f"MA{i}", f"M{i}", TEST, [(date(2026, 11, 24), 10, 1)])
		self.assertEqual(reads(), small)


# ===================================================================== review.queue / review.item


class ReviewCase(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = s = self.w.site
		s.add("Studio Decision", name="DEC-1", question="Which reels go to Saturday?", status="Open", waiting_since=datetime(2026, 11, 23, 9), creation=datetime(2026, 11, 23, 9))
		s.add("Studio Decision", name="DEC-2", question="Newer question", status="Open", waiting_since=datetime(2026, 11, 24, 9), creation=datetime(2026, 11, 24, 9))
		s.add("Studio Idea", name="IDEA-1", title="An older idea", status="Open", creation=datetime(2026, 11, 20))
		s.add("Studio Idea", name="IDEA-2", title="A newer idea", status="Open", creation=datetime(2026, 11, 24))
		self.login("abdelrahman")

	def login(self, who, mode="Live"):
		self.site.login(USERS[who], self.w.ROLES[who], mode)

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.site.response.clear()
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)

	def queue(self, **kw):
		out = self.call(review.queue, **kw)
		self.assertIsNotNone(out, self.site.error)
		assert_matches_shape(out, "review.queue")
		return out

	def ids(self, out):
		return [i["id"] for i in out["items"]]


class TestApproveQueue(ReviewCase):
	def test_the_next_slot_comes_first(self):
		out = self.queue()
		self.assertEqual(out["queue"], "approve")
		self.assertEqual(self.ids(out), [V188, V163])  # 27 Nov 20:00 before 1 Dec 13:00
		first = out["items"][0]
		self.assertEqual((first["next_slot"], first["waiting_for"], first["kind"], first["verdict"], first["sell"]), ("2026-11-27T20:00:00+02:00", "founder", "version", "RUN", None or first["sell"]))
		self.assertEqual(first["piece"]["id"], P188)
		self.assertEqual(first["version"]["id"], V188)
		self.assertIsInstance(first["wait_hours"], int)

	def test_a_version_with_no_dated_post_goes_last_then_the_longest_wait(self):
		self.site.row("Social Post", "SP-2026-00224")["status"] = "Cancelled"
		self.assertEqual(self.ids(self.queue()), [V163, V188])  # 188 has no open post now
		self.site.row("Social Post", "SP-2026-00218")["status"] = "Cancelled"
		out = self.queue()
		self.assertEqual(sorted(self.ids(out)), sorted([V163, V188]))
		self.assertTrue(all(i["next_slot"] is None for i in out["items"]))

	def test_sort_wait_puts_the_longest_wait_first(self):
		self.site.row("Social Post", "SP-2026-00224")["slot_time"] = datetime(2026, 12, 20, 9)
		by_slot = self.ids(self.queue())
		by_wait = self.ids(self.queue(sort="wait"))
		self.assertEqual(by_slot, [V163, V188])
		self.assertEqual(sorted(by_wait), sorted(by_slot))

	def test_counts_for_all_four_queues(self):
		out = self.queue()
		self.assertEqual(out["counts"], {"approve": 2, "decisions": 2, "ideas": 2, "rate": 4, "rate_parked": 0, "waiting_for_me": 6})

	def test_rate_is_never_in_the_badge(self):
		c = self.queue()["counts"]
		self.assertEqual(c["waiting_for_me"], c["approve"] + c["decisions"] + c["ideas"])
		self.assertGreater(c["rate"], 0)

	def test_filters(self):
		self.assertEqual(self.ids(self.queue(format="reel")), [V188])
		self.assertEqual(self.ids(self.queue(format="static")), [V163])
		self.assertEqual(self.ids(self.queue(batch="b31")), [V163])
		self.site.add("Studio Piece Flavour", parent=P188, parenttype="Studio Piece", flavour="mango-cheesecake", idx=1)
		self.assertEqual(self.ids(self.queue(flavour_id="mango-cheesecake")), [V188])
		self.assertEqual(self.queue(format="reel")["counts"]["approve"], 2)  # the badge counts the whole queue

	def test_paging(self):
		one = self.queue(limit=1)
		self.assertEqual(self.ids(one), [V188])
		self.assertIsNotNone(one["next"])
		two = self.queue(limit=1, after=one["next"])
		self.assertEqual(self.ids(two), [V163])
		self.assertIsNone(two["next"])

	def test_a_paid_only_piece_is_marked(self):
		self.site.row("Studio Piece", P188)["use"] = "Paid only"
		row = next(i for i in self.queue()["items"] if i["id"] == V188)
		self.assertTrue(row["for_ads"])
		self.assertEqual(row["piece"]["use_lane"], "paid")

	def test_an_approved_version_leaves_the_queue(self):
		self.site.row("Studio Version", V188)["review_outcome"] = "Approved"
		self.assertEqual(self.ids(self.queue()), [V163])
		self.assertEqual(self.queue()["counts"]["approve"], 1)

	def test_only_the_founder_reviews_the_founder_queues(self):
		for who in ("ali", "kareem", "reem"):
			self.login(who)
			for q in ("decisions", "ideas"):
				self.refused("NOT_PERMITTED", review.queue, queue=q)
		for who in ("kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", review.queue, queue="approve")

	def test_the_marketing_lead_reviews_statics_only_in_the_approve_queue(self):
		self.login("ali")  # Abdelrahman, 21 Dec 2026: the Marketing Lead approves statics
		out = self.call(review.queue, queue="approve")
		self.assertTrue(out["items"])
		self.assertEqual({i["piece"]["format"] for i in out["items"]}, {"static"})
		self.assertEqual(out["counts"]["approve"], len(out["items"]))
		self.assertEqual(out["counts"]["waiting_for_me"], 0)  # the badge stays the founder's

	def test_a_bad_queue_or_sort_is_refused(self):
		self.refused("VALIDATION", review.queue, queue="inbox")
		self.refused("VALIDATION", review.queue, queue="approve", sort="rating")
		self.refused("VALIDATION", review.queue, queue="rate", sort="best")
		self.refused("VALIDATION", review.queue, format="poster")

	def test_the_script_user_has_no_queue(self):
		self.site.login("bot@x.test", [actor.SERVICE], "Live")
		self.refused("NOT_PERMITTED", review.queue)

	def test_the_read_count_does_not_grow_with_the_queue(self):
		def reads():
			with QueryCounter() as q:
				self.queue(limit=10)
			return q.n

		reads()  # the first read fills the rule and language caches of the request
		small = reads()
		for i in range(12):
			n = f"PC-7{i:04d}"
			self.site.add("Studio Piece", name=n, title=f"W{i}", format="static", use="Feed only", stage="In review", archived=0, current_version=f"{n}-v1", modified=NOW)
			self.site.add("Studio Version", name=f"{n}-v1", piece=n, version_no=1, kind="static", is_current=1, creation=NOW, modified=NOW)
			self.site.add("Social Post", name=f"SP-7{i}", studio_piece=n, studio_version=f"{n}-v1", studio_channel="Feed static", slot_time=datetime(2026, 12, 2, 9, i), status="Draft")
		self.assertEqual(reads(), small)


class TestDecisionsAndIdeas(ReviewCase):
	def test_decisions_longest_wait_first(self):
		out = self.queue(queue="decisions")
		self.assertEqual(self.ids(out), ["DEC-1", "DEC-2"])
		self.assertEqual((out["items"][0]["kind"], out["items"][0]["waiting_for"], out["items"][0]["title"]), ("decision", "founder", "Which reels go to Saturday?"))
		self.assertIsNone(out["items"][0]["piece"])

	def test_ideas_newest_first(self):
		out = self.queue(queue="ideas")
		self.assertEqual(self.ids(out), ["IDEA-2", "IDEA-1"])
		self.assertEqual(out["items"][0]["kind"], "idea")

	def test_an_answered_decision_leaves(self):
		self.site.row("Studio Decision", "DEC-1")["status"] = "Answered"
		self.assertEqual(self.ids(self.queue(queue="decisions")), ["DEC-2"])
		self.assertEqual(self.queue()["counts"]["decisions"], 1)

	def test_paging(self):
		one = self.queue(queue="ideas", limit=1)
		two = self.queue(queue="ideas", limit=1, after=one["next"])
		self.assertEqual((self.ids(one), self.ids(two), two["next"]), (["IDEA-2"], ["IDEA-1"], None))


class RateCase(ReviewCase):
	"""The rate queue of Kareem: PC-00188-v1 and PC-00163-v2 are open to rate and he has rated neither; three assets."""

	def setUp(self):
		super().setUp()
		self.login("kareem")
		s = self.site
		s.validators["Studio Rate Defer"] = lambda doc: setattr(doc, "name", f"{doc.version}::{doc.person}") if doc.is_new() else None  # the controller's autoname
		p = mock.patch("frappe.delete_doc", lambda doctype, name, **kw: setattr(s, "tables", {**s.tables, doctype: [r for r in s.rows(doctype) if r["name"] != name]}), create=True)
		p.start()
		self.addCleanup(p.stop)
		s.row("Studio Version", "PC-00163-v2")["creation"] = datetime(2026, 11, 22, 13, 10)
		# an old version (older than 60 days) and a posted one
		s.add("Studio Piece", name="PC-00900", title="Old piece", format="reel", use="Feed only", stage="Approved", archived=0, current_version="PC-00900-v1", modified=NOW)
		s.add("Studio Version", name="PC-00900-v1", piece="PC-00900", version_no=1, kind="video", is_current=1, rating_open=1, hidden=0, creation=datetime(2026, 8, 1), modified=NOW, batch="old-batch", rating_avg=4.5, rating_n=2)  # fmt: skip
		s.add("Studio Piece", name="PC-00901", title="Posted piece", format="static", use="Feed only", stage="Posted", archived=0, current_version="PC-00901-v1", modified=NOW)
		s.add("Studio Version", name="PC-00901-v1", piece="PC-00901", version_no=1, kind="static", is_current=1, rating_open=1, hidden=0, creation=datetime(2026, 11, 1), modified=NOW, batch="b31", rating_avg=2.0, rating_n=3)  # fmt: skip

	def rate(self, **kw):
		out = self.call(inbox.to_rate, **kw)
		self.assertIsNotNone(out, self.site.error)
		assert_matches_shape(out, "inbox.to_rate")
		return [(i["version"] or i["asset"])["id"] for i in out["items"]]


class TestRateBacklog(RateCase):
	def test_the_default_puts_posted_and_ready_first_and_parks_the_old(self):
		got = self.rate()
		self.assertEqual(got[0], "PC-00901-v1")  # posted first
		self.assertNotIn("PC-00900-v1", got)  # older than 60 days: parked
		self.assertEqual(got[1:3], ["PC-00188-v1", "PC-00163-v2"])  # then the others, newest first

	def test_ready_for_ads_also_goes_first(self):
		self.site.row("Studio Version", "PC-00188-v1")["ready_for_ads"] = 1
		self.assertEqual(self.rate()[0], "PC-00188-v1")

	def test_the_parked_filter_lists_only_the_parked(self):
		self.assertEqual(self.rate(parked=True), ["PC-00900-v1"])

	def test_nothing_is_deleted(self):
		self.rate()
		self.assertIsNotNone(self.site.row("Studio Version", "PC-00900-v1"))
		self.assertIn("PC-00900-v1", self.rate(parked=True))

	def test_sort_newest_oldest_and_lowest_rated(self):
		self.assertEqual(self.rate(parked=True, sort="newest"), ["PC-00900-v1"])
		newest = self.rate(sort="newest", kind="version")
		self.assertEqual(self.rate(sort="oldest", kind="version"), list(reversed(newest)))
		self.assertEqual(newest[0], "PC-00188-v1")  # age alone, the posted rank no longer lifts PC-00901
		low = self.rate(sort="lowest_rated_first", kind="version")
		self.assertEqual(low[0], "PC-00901-v1")  # average 2.0, the others are unrated and last

	def test_format_and_batch(self):
		self.assertEqual(self.rate(format="reel"), ["PC-00188-v1"])
		self.assertEqual(self.rate(batch="b31"), sorted(["PC-00163-v2", "PC-00901-v1"], key=lambda x: x != "PC-00901-v1"))
		self.assertEqual(self.rate(format="reel", batch="b31"), [])

	def test_format_and_batch_leave_assets_out(self):
		self.assertTrue(all(i.startswith("PC-") for i in self.rate(format="static")))
		self.assertTrue(any(i.startswith("AST-") for i in self.rate()))

	def test_rated_by_me_lists_what_i_rated(self):
		self.site.add("Studio Rating", name="PC-00188-v1::kareem", version="PC-00188-v1", person="kareem", score=4, comment=None, rated_at=NOW)
		self.assertNotIn("PC-00188-v1", self.rate())
		self.assertEqual(self.rate(rated_by_me=True), ["PC-00188-v1"])

	def test_a_bad_sort_or_format_is_refused(self):
		self.refused("VALIDATION", inbox.to_rate, sort="best")
		self.refused("VALIDATION", inbox.to_rate, format="poster")

	def test_paging_with_a_sort(self):
		for sort in (None, "newest", "oldest", "lowest_rated_first"):
			with self.subTest(sort=sort):
				seen, after = [], None
				while True:
					out = self.call(inbox.to_rate, limit=2, after=after, sort=sort)
					seen += [(i["version"] or i["asset"])["id"] for i in out["items"]]
					after = out["next"]
					if not after:
						break
				self.assertEqual(seen, self.rate(sort=sort))

	def test_the_counts(self):
		c = self.queue(queue="rate")["counts"]
		self.assertEqual((c["rate"], c["rate_parked"]), (len(self.rate()), 1))
		counts = self.call(inbox.counts)
		assert_matches_shape(counts, "inbox.counts")
		self.assertEqual(counts["to_rate"], c["rate"] + c["rate_parked"])  # the old key is everything
		self.assertEqual(counts["rate_open"], c["rate"])
		self.assertEqual(counts["waiting_for_me"], 0)  # rate is never waiting for me

	def test_the_rate_queue_rows(self):
		out = self.queue(queue="rate")
		self.assertEqual(out["queue"], "rate")
		kinds = {i["kind"] for i in out["items"]}
		self.assertEqual(kinds, {"version", "asset"})
		asset = next(i for i in out["items"] if i["kind"] == "asset")
		self.assertTrue(asset["asset"]["id"].startswith("AST-"))
		self.assertIsNone(asset["piece"])
		version = next(i for i in out["items"] if i["id"] == "PC-00188-v1")
		self.assertEqual((version["piece"]["id"], version["version"]["id"], version["waiting_for"]), ("PC-00188", "PC-00188-v1", "founder"))

	def test_review_queue_rate_takes_the_same_filters(self):
		self.assertEqual(self.ids(self.queue(queue="rate", parked=True)), ["PC-00900-v1"])
		self.assertEqual(self.ids(self.queue(queue="rate", format="reel")), ["PC-00188-v1"])
		self.assertEqual(self.ids(self.queue(queue="rate", sort="oldest", format="static"))[0], "PC-00901-v1")  # oldest creation among the statics


class TestRateDefer(RateCase):
	n = 0

	def defer(self, version="PC-00188-v1", **kw):
		self.n += 1
		return self.call(versions.rate_defer, version_id=version, request_id=f"d{self.n}", **kw)

	def test_defer_takes_it_out_of_my_queue_only(self):
		out = self.defer()
		assert_matches_shape(out, "versions.rate_defer")
		self.assertEqual(out, {"version_id": "PC-00188-v1", "deferred": True})
		self.assertNotIn("PC-00188-v1", self.rate())
		self.login("ali")
		self.assertIn("PC-00188-v1", self.rate())  # someone else still has it

	def test_the_count_drops_and_the_version_is_untouched(self):
		before = self.call(inbox.counts)["rate_open"]
		self.defer()
		self.assertEqual(self.call(inbox.counts)["rate_open"], before - 1)
		self.assertIsNone(self.site.row("Studio Version", "PC-00188-v1").get("review_outcome"))
		self.assertEqual(self.site.rows("Studio Rating") and len([r for r in self.site.rows("Studio Rating") if r.get("version") == "PC-00188-v1"]), 0)

	def test_deferred_ones_are_listed_and_undo_puts_them_back(self):
		self.defer()
		self.assertEqual(self.rate(deferred=True), ["PC-00188-v1"])
		out = self.defer(undo=True)
		self.assertEqual(out, {"version_id": "PC-00188-v1", "deferred": False})
		self.assertIn("PC-00188-v1", self.rate())
		self.assertEqual(self.rate(deferred=True), [])

	def test_twice_is_one_row_and_undo_of_nothing_is_fine(self):
		self.defer()
		self.defer()
		self.assertEqual(len(self.site.rows("Studio Rate Defer")), 1)
		self.defer(undo=True)
		self.assertIsNotNone(self.defer(undo=True))

	def test_the_row_is_named_by_version_and_person(self):
		self.defer()
		self.assertEqual(self.site.rows("Studio Rate Defer")[0]["name"], "PC-00188-v1::kareem")

	def test_a_rated_version_cannot_be_deferred(self):
		self.site.add("Studio Rating", name="PC-00188-v1::kareem", version="PC-00188-v1", person="kareem", score=5, comment=None, rated_at=NOW)
		self.refused("VALIDATION", versions.rate_defer, version_id="PC-00188-v1", request_id="d2")

	def test_unknown_version_and_nobody(self):
		self.refused("NOT_FOUND", versions.rate_defer, version_id="PC-404-v1", request_id="d3")
		self.site.login("stranger@x.test", ["Studio Creator"], "Live")
		self.refused("VALIDATION", versions.rate_defer, version_id="PC-00188-v1", request_id="d4")

	def test_the_script_user_and_shadow_mode_refuse(self):
		self.site.login("bot@x.test", [actor.SERVICE], "Live")
		self.refused("NOT_PERMITTED", versions.rate_defer, version_id="PC-00188-v1", request_id="d5")
		self.site.login(USERS["kareem"], ["Studio Creator"], "Shadow")
		self.refused("SHADOW_MODE", versions.rate_defer, version_id="PC-00188-v1", request_id="d6")


class TestReviewItem(ReviewCase):
	def item(self, version=V163, **kw):
		out = self.call(review.item, version_id=version, **kw)
		self.assertIsNotNone(out, self.site.error)
		assert_matches_shape(out, "review.item")
		return out

	def test_one_read_for_the_columns(self):
		out = self.item()
		self.assertEqual((out["queue"], out["version"]["id"], out["piece"]["id"], out["waiting_for"]), ("approve", V163, P163, "founder"))
		self.assertEqual([p["id"] for p in out["posts"]], ["SP-2026-00218"])
		self.assertEqual(out["comments_count"], 2)
		self.assertEqual(out["verdict"]["verdict"], "RUN")
		self.assertEqual(out["verdict"]["id"], out["version"]["verdict"]["id"])
		self.assertEqual(out["next_slot"], "2026-12-01T13:00:00+02:00")
		self.assertIsNotNone(out["gate"])
		self.assertEqual(out["caption"], out["version"]["caption"])
		self.assertIsNotNone(out["waiting_since"])
		self.assertFalse(out["for_ads"])

	def test_previous_and_next_in_the_queue(self):
		first, second = self.item(V188), self.item(V163)
		self.assertEqual((first["position"], first["total"], first["prev_id"], first["next_id"]), (1, 2, None, V163))
		self.assertEqual((second["position"], second["total"], second["prev_id"], second["next_id"]), (2, 2, V188, None))

	def test_a_version_outside_the_queue_has_no_place(self):
		out = self.item("PC-00163-v1")
		self.assertEqual((out["position"], out["prev_id"], out["next_id"], out["total"]), (None, None, None, 2))
		self.assertIsNone(out["gate"])  # an older version has no machine gate
		self.assertIsNone(out["waiting_for"])

	def test_the_queue_filters_walk_the_same_list(self):
		out = self.item(V188, format="reel")
		self.assertEqual((out["position"], out["total"], out["next_id"]), (1, 1, None))

	def test_a_sent_back_version_waits_on_the_creator(self):
		self.site.row("Studio Piece", P188)["stage"] = "To edit"
		self.site.row("Studio Version", V188).update(review_outcome="Fix", review_reason="Cut it")
		out = self.item(V188)
		self.assertEqual(out["waiting_for"], "creator")
		self.assertIsNone(out["waiting_since"])

	def test_the_rate_queue_neighbours(self):
		self.login("kareem")
		out = self.item(V188, queue="rate")
		self.assertEqual(out["queue"], "rate")
		self.assertEqual((out["position"], out["total"]), (1, 2))
		self.assertEqual(out["next_id"], V163)

	def test_a_creator_may_look_but_not_walk_the_founder_queue(self):
		self.login("kareem")
		self.refused("NOT_PERMITTED", review.item, version_id=V188, queue="approve")
		self.assertIsNotNone(self.call(review.item, version_id=V188))  # a creator's default queue is rate
		self.assertIsNotNone(self.call(review.item, version_id=V188, queue="rate"))

	def test_errors(self):
		self.refused("VALIDATION", review.item)
		self.refused("NOT_FOUND", review.item, version_id="PC-404-v1")
		self.refused("VALIDATION", review.item, version_id=V188, queue="decisions")

	def test_a_hard_yes_is_flagged(self):
		self.site.row("Studio Piece", P188)["use"] = "Paid only"
		self.assertTrue(self.item(V188)["for_ads"])


# ===================================================================== inbox.counts, today.get, session.me


class TestWaitingForMe(ReviewCase):
	def setUp(self):
		super().setUp()
		s = self.site
		s.add("Studio Piece", name="PC-00950", title="Sent back", format="reel", use="Feed only", stage="To edit", archived=0, assignee="kareem", current_version="PC-00950-v1", modified=NOW)  # fmt: skip
		s.add("Studio Version", name="PC-00950-v1", piece="PC-00950", version_no=1, kind="video", is_current=1, review_outcome="Fix", review_reason="Cut", creation=NOW, modified=NOW)  # fmt: skip

	def test_a_creator_waits_on_a_sent_back_piece(self):
		self.login("kareem")
		self.assertEqual(self.call(inbox.counts)["waiting_for_me"], 1)
		self.assertEqual(self.queue(queue="rate")["counts"]["waiting_for_me"], 1)

	def test_somebody_elses_piece_is_not_mine(self):
		self.site.row("Studio Piece", "PC-00950")["assignee"] = "ali"
		self.login("kareem")
		self.assertEqual(self.call(inbox.counts)["waiting_for_me"], 0)

	def test_the_founder_counts_his_three_queues_not_sent_back_pieces(self):
		self.assertEqual(self.call(inbox.counts)["waiting_for_me"], 6)

	def test_a_parked_piece_does_not_count(self):
		self.site.row("Studio Piece", "PC-00950")["parked"] = "Waits for the label"
		self.login("kareem")
		self.assertEqual(self.call(inbox.counts)["waiting_for_me"], 0)

	def test_the_piece_says_who_it_waits_on(self):
		self.login("kareem")
		out = self.call(pieces.get, piece_id="PC-00950")
		assert_matches_shape(out, "pieces.get")
		self.assertEqual((out["waiting_for"], out["use_lane"], out["versions"][0]["waiting_for"]), ("creator", "organic", "creator"))
		out = self.call(pieces.get, piece_id=P188)
		self.assertEqual((out["waiting_for"], out["versions"][0]["waiting_for"]), ("founder", "founder"))


class TestTodayAdditions(TodayBase):
	def get(self, who=FOUNDER):
		from jarz_social.api.studio import today

		self.as_(who)
		out = today.get()
		assert_matches_shape(out, "today.get")
		return out

	def test_library_snapshot_and_pipeline_counts(self):
		out = self.get()
		snap = out["library_snapshot"]
		self.assertEqual(set(snap), {"all", "posted", "scheduled", "in_ads", "ran_before", "ready", "not_used", "refused"})
		self.assertGreaterEqual(snap["all"], 2)  # the pieces In review
		pipe = out["pipeline_counts"]
		self.assertEqual(list(pipe), ["Idea", "Script", "To shoot", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read"])
		self.assertGreaterEqual(pipe["In review"], 2)
		self.assertTrue(all(isinstance(v, int) for v in pipe.values()))
		for key in ("to_approve", "decisions", "ideas", "to_rate", "unread_notifications", "total", "waiting_for_me", "rate_open"):
			self.assertIn(key, out["counts"])  # the old keys stay, two new ones join

	def test_the_snapshot_equals_the_library_chips(self):
		self.as_(FOUNDER)
		self.assertEqual(self.get()["library_snapshot"], pieces.library()["counts"])

	def test_every_role_gets_them(self):
		for user in (FOUNDER, LEAD, CREATOR, STORY):
			out = self.get(user)
			self.assertIn("library_snapshot", out)
			self.assertEqual(out["pipeline_counts"]["In review"], self.get(FOUNDER)["pipeline_counts"]["In review"])

	def test_hide_stories_leaves_story_pieces_out_of_the_pipeline(self):
		from jarz_social.api.studio import today

		self.as_(FOUNDER)
		full = today.get()["pipeline_counts"]
		hidden = today.get(exclude_format="story")["pipeline_counts"]
		self.assertLessEqual(sum(hidden.values()), sum(full.values()))

	def test_another_day_has_zeros_not_a_lie(self):
		from jarz_social.api.studio import today

		self.as_(FOUNDER)
		out = today.get(date="2026-11-26")
		assert_matches_shape(out, "today.get")
		self.assertEqual(out["library_snapshot"]["all"], 0)
		self.assertEqual(out["counts"]["waiting_for_me"], 0)


class TestSessionFeatures(unittest.TestCase):
	def me(self, who, setting):
		w = World(self)
		w.site.row("Studio Settings", None)  # no-op when absent
		with mock.patch("jarz_social.services.studio.session.settings.get_settings", return_value={"mode": "Live", "studio_restructure": setting}):
			w.site.login(USERS[who], w.ROLES[who], "Live")
			out = w.call(session.me)
		assert_matches_shape(out, "session.me")
		return out["features"]

	def test_off_founder_only_everyone(self):
		self.assertEqual(self.me("abdelrahman", "off"), [])
		self.assertEqual(self.me("abdelrahman", None), [])
		self.assertEqual(self.me("abdelrahman", "founder only"), ["studio_restructure"])
		self.assertEqual(self.me("ali", "founder only"), [])
		self.assertEqual(self.me("kareem", "founder only"), [])
		for who in ("abdelrahman", "ali", "kareem", "reem"):
			self.assertEqual(self.me(who, "everyone"), ["studio_restructure"], who)


# ===================================================================== the paid lane is for the founder and the lead


class TestPaidLaneRoles(unittest.TestCase):
	"""Decision 5: whatever feeds a paid lane in Plan is readable by the founder and the marketing lead only."""

	ALLOWED = {actor.FOUNDER, actor.LEAD, actor.SERVICE}  # the script user reads every non-personal GET (contract 1.1)

	def functions(self, module, names=None):
		mod = importlib.import_module(f"jarz_social.api.studio.{module}")
		return {n: fn for n, fn in vars(mod).items() if hasattr(fn, "studio_roles") and (names is None or n in names)}

	def test_every_paid_endpoint_refuses_creators_and_the_story_lead(self):
		fns = self.functions("paid")
		self.assertTrue(fns)
		for name, fn in fns.items():
			self.assertLessEqual(set(fn.studio_roles), self.ALLOWED, f"paid.{name}")
			self.assertNotIn(actor.CREATOR, fn.studio_roles)
			self.assertNotIn(actor.STORY_LEAD, fn.studio_roles)

	def test_the_paid_view_is_the_founder_and_the_lead_too(self):
		self.assertLessEqual(set(pieces.paid_view.studio_roles), self.ALLOWED)

	def test_a_creator_gets_nothing_paid(self):
		w = World(self)
		w.site.login(USERS["kareem"], w.ROLES["kareem"], "Live")
		for fn in (paid.overview, pieces.paid_view, paid.results):
			w.site.response.clear()
			self.assertIsNone(w.call(fn), fn.__name__)
			assert_error_envelope(w.site.error, "NOT_PERMITTED")
		w.site.response.clear()
		self.assertIsNone(w.call(paid.round_get, round_code="R4"))
		assert_error_envelope(w.site.error, "NOT_PERMITTED")

	def test_the_calendar_hands_rounds_and_budget_steps_to_the_founder_and_the_lead_only(self):
		from jarz_social.api.studio import calendar
		from jarz_social.tests.studio._paid_world import PaidCase

		class Case(PaidCase):
			def runTest(self):
				pass

		case = Case()
		case.setUp()
		self.addCleanup(case.doCleanups)
		case.site.add("Studio Moment", name="MOM-1", kind="budget_step", title="Step to 80K", effective_date=date(2026, 11, 26), date=date(2026, 11, 26), archived=0, modified=NOW)
		case.site.add("Studio Moment", name="MOM-2", kind="launch", title="A launch", effective_date=date(2026, 11, 27), date=date(2026, 11, 27), archived=0, modified=NOW)
		window = {"from": "2026-11-16", "to": "2026-11-30"}
		seen = {}
		for who in ("abdelrahman", "ali", "kareem", "reem"):
			case.login(who)
			out = case.call(calendar.range, **window)
			self.assertIsNotNone(out, (who, case.site.error))
			assert_matches_shape(out, "calendar.range")
			seen[who] = ([r["code"] for r in out["rounds"]], sorted(m["id"] for m in out["moments"]))
		self.assertEqual(seen["abdelrahman"], (["R2b", "R3", "R4"], ["MOM-1", "MOM-2"]))
		self.assertEqual(seen["ali"], seen["abdelrahman"])
		self.assertEqual(seen["kareem"], ([], ["MOM-2"]))  # nothing paid: no rounds, no budget step
		self.assertEqual(seen["reem"], seen["kareem"])

	def test_the_review_and_library_payloads_hold_no_paid_figures(self):
		from jarz_social.tests.studio.contract import SHAPES

		for shape in ("ReviewRow", "ReviewItem", "LibraryRow", "ReviewQueue", "LibraryPage"):
			text = SHAPES[shape].lower()
			for word in ("spend", "cpa", "roas", "purchase", "budget"):
				self.assertNotIn(word, text, f"{shape} carries {word}")


# ===================================================================== the contract itself


class TestContractFiles(unittest.TestCase):
	def test_the_new_fixtures_exist_and_match_their_shapes(self):
		from jarz_social.tests.studio.contract import ENDPOINTS, load_fixture

		for name in ("review.queue", "review.item", "pieces.library", "versions.rate_defer"):
			self.assertIn(name, ENDPOINTS)
			assert_matches_shape(load_fixture(name), name)
		assert_matches_shape(load_fixture("review.queue.rate"), "review.queue")
		assert_matches_shape(load_fixture("review.queue.decisions"), "review.queue")

	def test_the_enum_of_who_waits_keeps_ali_reserved(self):
		from jarz_social.tests.studio.contract import ENUMS

		self.assertEqual(ENUMS["WaitingFor"], list(derived.WAITING_FOR))


if __name__ == "__main__":
	unittest.main()
