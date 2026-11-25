"""Contract v1.4: results.ratings, competitors and feasibility by a person, today.get as another person or day, the
piece filters, calendar.changes and the rule-change line on Today."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime
from unittest import mock

import frappe

from jarz_social.api.studio import calendar as calendar_api
from jarz_social.api.studio import pieces, results, settings
from jarz_social.api.studio import references as refs
from jarz_social.api.studio import today as today_api
from jarz_social.services.studio import calendar_changes, words
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio._inbox_common import BOT_USER, CREATOR_USER, FOUNDER_USER, LEAD_USER, STORY_USER
from jarz_social.tests.studio._seed_shoots import CREATOR, FOUNDER, LEAD, STORY
from jarz_social.tests.studio._today_world import TodayBase, dt
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape, load_fixture
from jarz_social.tests.studio.test_api_references import RefBase
from jarz_social.tests.studio.test_words import set_lang


class WorldCase(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site

	def login(self, who):
		self.site.login(USERS[who], ROLES[who])

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)


def rate(site, version, person, score, comment=None, at=None):
	site.add(
		"Studio Rating", name=f"{version}::{person}", version=version, person=person, score=score, comment=comment,
		rated_at=at or datetime(2026, 11, 23, 9),
	)  # fmt: skip


# ---- 1. results.ratings --------------------------------------------------------------------------------


class TestRatings(WorldCase):
	def setUp(self):
		super().setUp()
		s = self.site
		rate(s, "PC-00163-v2", "kareem", 4, "Love it", datetime(2026, 11, 24, 12))
		for person, score in (("abdelrahman", 1), ("ali", 5), ("kareem", 5)):
			rate(s, "PC-00188-v1", person, score)
		s.row("Studio Piece", "PC-00004").update(current_version="PC-00004-v1", stage="To shoot")
		s.add("Studio Version", name="PC-00004-v1", piece="PC-00004", version_no=1, kind="static", is_current=1, rating_open=1, hidden=0, creation=datetime(2026, 11, 22))  # fmt: skip
		for person, score, comment in (("abdelrahman", 2, "Slow"), ("ali", 2, None), ("kareem", 3, None)):
			rate(s, "PC-00004-v1", person, score, comment, datetime(2026, 11, 23, 8))
		self.login("ali")

	def test_rollup_by_the_old_definitions(self):
		out = self.call(results.ratings)
		assert_matches_shape(out, "results.ratings")
		self.assertEqual((out["open_count"], out["fully_rated"], out["required_count"]), (3, 3, 3))
		self.assertEqual(out["thresholds"]["min_ratings"], 3)
		self.assertEqual([r["version_id"] for r in out["ready_to_run"]], ["PC-00163-v2"])
		self.assertEqual(out["ready_to_run"][0]["avg"], 4.33)
		self.assertEqual([r["version_id"] for r in out["team_split"]], ["PC-00188-v1"])
		self.assertEqual(out["team_split"][0]["sd"], 1.89)
		self.assertEqual([r["version_id"] for r in out["drop_or_rework"]], ["PC-00004-v1"])
		self.assertEqual(out["counts"], {"ready_to_run": 1, "team_split": 1, "drop_or_rework": 1})
		self.assertEqual(out["ready_to_run"][0]["piece"]["id"], "PC-00163")

	def test_progress_and_comments(self):
		out = self.call(results.ratings)
		by = {p["person"]["key"]: p for p in out["progress"]}
		self.assertEqual((by["abdelrahman"]["rated"], by["abdelrahman"]["left"], by["abdelrahman"]["required"]), (3, 0, True))
		self.assertEqual((by["reem"]["rated"], by["reem"]["left"], by["reem"]["required"]), (0, 3, False))
		self.assertEqual([p["person"]["key"] for p in out["progress"]][-1], "reem")  # the optional one last
		self.assertEqual(out["ratings_count"], 9)
		self.assertEqual(out["comments_count"], 3)
		self.assertEqual([c["comment"] for c in out["latest_comments"]], ["Love it", "Strong", "Slow"])
		self.assertEqual(out["latest_comments"][0]["person"]["key"], "kareem")

	def test_someone_who_has_not_rated_is_waiting(self):
		self.site.rows("Studio Rating").remove(self.site.row("Studio Rating", "PC-00163-v2::kareem"))
		out = self.call(results.ratings)
		self.assertEqual(out["fully_rated"], 2)
		self.assertEqual(out["ready_to_run"], [])  # two ratings are fewer than the three it needs
		self.assertEqual({p["person"]["key"]: p["left"] for p in out["progress"]}["kareem"], 1)

	def test_a_hidden_or_closed_version_is_not_open(self):
		self.site.row("Studio Version", "PC-00004-v1")["hidden"] = 1
		self.site.row("Studio Version", "PC-00188-v1")["rating_open"] = 0
		out = self.call(results.ratings)
		self.assertEqual(out["open_count"], 1)
		self.assertEqual((out["team_split"], out["drop_or_rework"]), ([], []))
		self.assertEqual(out["ratings_count"], 9)  # every rating still counts

	def test_who_may_call(self):
		self.login("kareem")
		self.refused("NOT_PERMITTED", results.ratings)
		self.login("reem")
		self.refused("NOT_PERMITTED", results.ratings)
		self.login("abdelrahman")
		self.assertIsNotNone(self.call(results.ratings))
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.assertIsNotNone(self.call(results.ratings))

	def test_the_fixture_matches(self):
		assert_matches_shape(load_fixture("results.ratings"), "results.ratings")


# ---- 5. piece filters ----------------------------------------------------------------------------------


class TestPieceFilters(WorldCase):
	def setUp(self):
		super().setUp()
		s = self.site
		s.row("Studio Piece", "PC-00163")["batch"] = "b1"
		s.row("Studio Piece", "PC-00188").update(route="Real shoot", batch="b2")
		s.row("Studio Version", "PC-00188-v1").update(ready_for_ads=1, rating_n=3, rating_avg=3.67)
		s.row("Studio Version", "PC-00163-v2").update(rating_n=3, rating_avg=4.33)
		s.add("Studio Verdict", name="VRD-9", piece="PC-00004", version="PC-00004-v1", phase="script", verdict="FIX", judged_on=date(2026, 11, 20), creation=datetime(2026, 11, 20))  # fmt: skip
		s.row("Studio Piece", "PC-00004")["current_version"] = "PC-00004-v1"
		s.add("Studio Version", name="PC-00004-v1", piece="PC-00004", version_no=1, kind="static", is_current=1, rating_open=1, hidden=0, ready_for_ads=0, creation=datetime(2026, 11, 22))  # fmt: skip
		self.login("ali")

	def ids(self, **kw):
		out = self.call(pieces.list, **kw)
		self.assertIsNotNone(out, self.site.error)
		return [i["id"] for i in out["items"]]

	def test_verdict_is_the_current_versions_final_one(self):
		self.assertEqual(self.ids(verdict="RUN"), ["PC-00163", "PC-00188"])
		self.assertEqual(self.ids(verdict="FIX"), [])  # PC-00004 has only a script verdict
		self.assertEqual(self.ids(verdict="none"), ["PC-00004", "PC-00003", "PC-00002", "PC-00001"])
		self.site.add("Studio Verdict", name="VRD-10", piece="PC-00004", version="PC-00004-v1", phase="final", verdict="FIX", judged_on=date(2026, 11, 24), creation=datetime(2026, 11, 24))  # fmt: skip
		self.assertEqual(self.ids(verdict="FIX"), ["PC-00004"])
		self.refused("VALIDATION", pieces.list, verdict="MAYBE")
		self.assertEqual(self.site.error["error"]["field"], "verdict")

	def test_needs_verdict(self):
		self.assertEqual(self.ids(needs_verdict=True), ["PC-00004", "PC-00003", "PC-00002", "PC-00001"])
		self.assertEqual(self.ids(needs_verdict=False), ["PC-00163", "PC-00188"])
		self.site.login("bot@jarz.test", ["Studio Service"])  # Claude's routine finds what to judge
		self.assertEqual(self.ids(needs_verdict=True, stage="To shoot"), ["PC-00004"])

	def test_ready_for_ads(self):
		self.assertEqual(self.ids(ready_for_ads=True), ["PC-00188"])
		self.assertIn("PC-00163", self.ids(ready_for_ads=False))
		self.assertNotIn("PC-00188", self.ids(ready_for_ads=False))

	def test_batch_situation_route(self):
		self.assertEqual(self.ids(batch="b1"), ["PC-00163"])
		self.assertEqual(self.ids(situation="One jar for me"), ["PC-00163"])
		self.assertEqual(self.ids(route="Real shoot"), ["PC-00188"])
		self.assertEqual(self.ids(batch="b2", route="Real shoot"), ["PC-00188"])
		self.assertEqual(self.ids(batch="b1", route="Real shoot"), [])
		self.refused("VALIDATION", pieces.list, route="Teleport")
		self.refused("VALIDATION", pieces.list, situation="Nowhere")

	def test_week_is_the_this_week_week_of_the_next_post(self):
		self.assertEqual(self.ids(week="2026-12-01"), ["PC-00163"])  # Tuesday 1 Dec: week of Saturday 28 Nov
		self.assertEqual(self.ids(week="2026-11-29"), ["PC-00163"])
		self.assertEqual(self.ids(week="2026-11-25"), ["PC-00188"])  # its post is Friday 27 Nov: week of Saturday 21 Nov
		self.assertEqual(self.ids(week="2026-12-13"), [])

	def test_sort_by_rating_puts_the_unrated_last(self):
		got = self.ids(sort="rating")
		self.assertEqual(got[:2], ["PC-00163", "PC-00188"])
		self.assertEqual(sorted(got), sorted(self.ids()))
		self.assertEqual(self.ids(sort="recent"), self.ids())
		self.refused("VALIDATION", pieces.list, sort="loud")

	def test_combinations_and_paging(self):
		self.assertEqual(self.ids(verdict="RUN", ready_for_ads=True), ["PC-00188"])
		self.assertEqual(self.ids(verdict="RUN", batch="b2", needs_verdict=False), ["PC-00188"])
		self.assertEqual(self.ids(verdict="RUN", batch="b1", ready_for_ads=True), [])
		first = self.call(pieces.list, sort="rating", limit=1)
		self.assertEqual([i["id"] for i in first["items"]], ["PC-00163"])
		second = self.call(pieces.list, sort="rating", limit=1, after=first["next"])
		self.assertEqual([i["id"] for i in second["items"]], ["PC-00188"])
		rest = self.call(pieces.list, sort="rating", limit=10, after=second["next"])
		self.assertEqual(len(rest["items"]), 4)
		self.assertIsNone(rest["next"])
		assert_matches_shape(first, "pieces.list")

	def test_the_board_takes_the_same_filters(self):
		out = self.call(pieces.board, verdict="RUN")
		assert_matches_shape(out, "pieces.board")
		self.assertEqual(out["total"], 2)
		col = next(c for c in out["columns"] if c["stage"] == "In review")
		self.assertEqual([i["id"] for i in col["items"]], ["PC-00163", "PC-00188"])
		small = self.call(pieces.board, verdict="RUN", limit_per_stage=1)
		col = next(c for c in small["columns"] if c["stage"] == "In review")
		self.assertEqual(col["count"], 2)
		more = self.call(pieces.list, stage="In review", verdict="RUN", after=col["next"])
		self.assertEqual([i["id"] for i in more["items"]], ["PC-00188"])
		by_rating = self.call(pieces.board, sort="rating", needs_verdict=False)
		col = next(c for c in by_rating["columns"] if c["stage"] == "In review")
		self.assertEqual([i["id"] for i in col["items"]], ["PC-00163", "PC-00188"])
		self.assertEqual(self.call(pieces.board, ready_for_ads=True, batch="b2")["total"], 1)
		self.assertEqual(self.call(pieces.board, week="2026-12-01")["total"], 1)
		self.assertEqual(self.call(pieces.board, route="Real shoot")["total"], 1)
		self.assertEqual(self.call(pieces.board, situation="One jar for me")["total"], 1)

	def test_queries_stay_flat(self):
		def count():
			n = {"q": 0}
			real = frappe.get_all

			def wrap(*a, **k):
				n["q"] += 1
				return real(*a, **k)

			with mock.patch.object(frappe, "get_all", wrap):
				self.call(pieces.board, verdict="RUN", sort="rating", week="2026-12-01", ready_for_ads=True, limit_per_stage=1)
				self.call(pieces.list, needs_verdict=True, sort="rating", limit=1)
			return n["q"]

		small = count()
		for i in range(15):
			self.site.add("Studio Piece", name=f"PC-9{i}", title=f"P{i}", format="static", stage="In review", archived=0, current_version=f"PC-9{i}-v1", modified=datetime(2026, 11, 20, 9, i))  # fmt: skip
			self.site.add("Studio Version", name=f"PC-9{i}-v1", piece=f"PC-9{i}", kind="static", is_current=1, rating_n=1, rating_avg=3)  # fmt: skip
		self.assertLessEqual(count(), small)  # 15 more pieces cost no more reads (the page shown is one piece either way)

	def test_options_list_what_the_filter_sheet_needs(self):
		lists = self.call(settings.options)["lists"]
		self.assertEqual(lists["batches"], ["b1", "b2"])
		self.assertEqual(lists["verdicts"], ["RUN", "FIX", "DROP", "none"])
		self.assertIn("Real shoot", lists["routes"])
		self.assertIn("One jar for me", lists["situations"])
		assert_matches_shape(self.call(settings.options), "settings.options")


# ---- 2 and 3. competitors and feasibility by a person -----------------------------------------------------


class TestCompetitors(RefBase):
	def seed(self):
		super().seed()
		self.site.validators["Studio Competitor"] = self._name_comp

	@staticmethod
	def _name_comp(doc):
		if doc.is_new():
			doc.name = doc.competitor_key

	def add(self, **kw):
		kw.setdefault("request_id", self.rid())
		kw.setdefault("name", "Brownie Box")
		kw.setdefault("ig_handle", "brownie.box")
		return refs.competitor_add(**kw)

	def test_add(self):
		out = self.add(ig_handle="https://www.instagram.com/Brownie.Box/?hl=en", market="EG", note="Copies our layers")
		assert_matches_shape(out, "references.competitor_add")
		self.assertEqual((out["key"], out["ig_handle"], out["competitor_group"], out["market"]), ("brownie-box", "brownie.box", "eg-dessert", "EG"))
		self.assertEqual((out["status"], out["actions"], out["references_count"]), ("Active", ["remove"], 0))
		self.assertEqual(out["notes"][0]["text"], "Copies our layers")
		self.assertEqual(out["notes"][0]["author"]["key"], "abdelrahman")
		self.assertEqual(self.site.row("Studio Competitor", "brownie-box")["added_by"], "abdelrahman")

	def test_add_with_a_link_only_and_a_market_outside_egypt(self):
		out = self.add(name="Sweet Co", ig_handle=None, adlib_url="https://ads.example.test/library/?view_all_page_id=1234567890", market="UK")
		self.assertEqual((out["key"], out["competitor_group"]), ("sweet-co", "oom"))
		self.assertFalse(self.site.row("Studio Competitor", "sweet-co")["needs_page_id"])
		out = self.add(name="Other Co", ig_handle=None, adlib_url="https://ads.example.test/library/")
		self.assertTrue(self.site.row("Studio Competitor", out["key"])["needs_page_id"])

	def test_add_refusals(self):
		for kw, field in (
			({"name": " "}, "name"), ({"ig_handle": "bad handle!"}, "ig_handle"),
			({"ig_handle": None}, "ig_handle"), ({"adlib_url": "not a link"}, "adlib_url"),
			({"market": "MARS"}, "market"),
		):  # fmt: skip
			self.reset_response()
			self.assertIsNone(self.add(**kw), kw)
			self.assertFails("VALIDATION", 422, field)

	def test_adding_a_known_one_does_not_duplicate_and_brings_a_removed_one_back(self):
		first = self.add()
		refs.competitor_remove(key=first["key"], reason="Closed", request_id=self.rid())
		again = self.add(note="Back in business")
		self.assertEqual((again["key"], again["status"], again["removed_why"]), (first["key"], "Active", None))
		self.assertEqual(len([r for r in self.site.rows("Studio Competitor") if r["competitor_key"] == first["key"]]), 1)
		self.assertEqual(again["notes"][-1]["text"], "Back in business")

	def test_remove_and_restore(self):
		out = refs.competitor_remove(key="crumbl", reason="  Stopped  posting ", request_id=self.rid())
		assert_matches_shape(out, "references.competitor_remove")
		self.assertEqual((out["status"], out["removed_why"], out["actions"]), ("Removed", "Stopped posting", ["restore"]))
		row = self.site.row("Studio Competitor", "crumbl")
		self.assertEqual(row["removed_by"], "abdelrahman")
		self.assertIsNone(refs.competitor_remove(key="crumbl", reason="again", request_id=self.rid()))
		self.assertFails("ALREADY_DONE", 409)
		back = refs.competitor_restore(key="crumbl", request_id=self.rid())
		assert_matches_shape(back, "references.competitor_restore")
		self.assertEqual((back["status"], back["removed_why"], back["actions"]), ("Active", None, ["remove"]))
		self.assertIsNone(self.site.row("Studio Competitor", "crumbl")["removed_by"])
		self.reset_response()
		self.assertIsNone(refs.competitor_restore(key="crumbl", request_id=self.rid()))
		self.assertFails("ALREADY_DONE", 409)

	def test_remove_needs_a_reason_and_a_real_competitor(self):
		self.assertIsNone(refs.competitor_remove(key="crumbl", reason=" ", request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "reason")
		self.reset_response()
		self.assertIsNone(refs.competitor_remove(key="nobody", reason="x", request_id=self.rid()))
		self.assertFails("NOT_FOUND", 404)
		self.reset_response()
		self.assertIsNone(refs.competitor_restore(key=None, request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "key")

	def test_actions_on_the_competitor_wire(self):
		self.as_(FOUNDER_USER)
		items = {c["key"]: c for c in refs.competitors(status="all")["items"]}
		self.assertEqual(items["crumbl"]["actions"], ["remove"])
		self.assertEqual(items["old-co"]["actions"], ["restore"])
		self.assertEqual(refs.competitor_get(key="crumbl")["actions"], ["remove"])
		self.as_(LEAD_USER)
		self.assertEqual(refs.competitor_get(key="crumbl")["actions"], ["remove"])
		for user in (CREATOR_USER, STORY_USER, BOT_USER):
			self.as_(user)
			self.assertEqual(refs.competitor_get(key="crumbl")["actions"], [])

	def test_roles_shadow_and_retry(self):
		for user in (CREATOR_USER, STORY_USER, BOT_USER):
			self.as_(user)
			for call in (
				lambda: self.add(),
				lambda: refs.competitor_remove(key="crumbl", reason="x", request_id=self.rid()),
				lambda: refs.competitor_restore(key="old-co", request_id=self.rid()),
			):
				self.reset_response()
				self.assertRefused(call)
		self.as_(LEAD_USER)
		self.assertIsNotNone(self.add())
		self.assertShadow(self.add)
		self.reset_response()
		self.as_(FOUNDER_USER)
		rid = self.rid()
		first = self.add(name="Retry Co", ig_handle="retry.co", request_id=rid)
		self.assertEqual(self.add(name="Retry Co", ig_handle="retry.co", request_id=rid), first)
		self.assertIsNone(self.add(name="Retry Co", ig_handle="other", request_id=rid))
		self.assertFails("VALIDATION", 422, "request_id")

	def test_the_fixtures_match(self):
		for name in ("competitor_add", "competitor_remove", "competitor_restore"):
			assert_matches_shape(load_fixture(f"references.{name}"), f"references.{name}")


class TestFeasibility(RefBase):
	def set(self, **kw):
		kw.setdefault("request_id", self.rid())
		kw.setdefault("reference_id", "rm-late-shift")
		return refs.set_feasibility(**kw)

	def test_a_person_sets_the_verdict(self):
		out = self.set(feasibility="needs", make="Our version with the Mango jar", block="A rooftop shot")
		assert_matches_shape(out, "references.set_feasibility")
		self.assertEqual((out["feasibility"], out["feasibility_make"], out["feasibility_block"]), ("needs", "Our version with the Mango jar", "A rooftop shot"))
		row = self.site.row("Studio Reference", "rm-late-shift")
		self.assertEqual((row["feasibility_by"], row["locked"]), ("abdelrahman", 1))
		self.assertIn("set_feasibility", out["actions"])

	def test_only_what_was_sent_changes_and_null_clears(self):
		self.set(feasibility="needs", make="Make it", block="Blocked")
		out = self.set(feasibility="can")
		self.assertEqual((out["feasibility"], out["feasibility_make"], out["feasibility_block"]), ("can", "Make it", "Blocked"))
		out = self.set(feasibility="used", block=None)
		self.assertEqual((out["feasibility_make"], out["feasibility_block"]), ("Make it", None))

	def test_refusals(self):
		for kw, field in (
			({"feasibility": "maybe"}, "feasibility"), ({"feasibility": None}, "feasibility"),
			({"feasibility": "can", "make": "x" * 601}, "make"), ({"reference_id": None, "feasibility": "can"}, "reference_id"),
		):  # fmt: skip
			self.reset_response()
			self.assertIsNone(self.set(**kw), kw)
			self.assertFails("VALIDATION", 422, field)
		self.reset_response()
		self.assertIsNone(self.set(reference_id="nope", feasibility="can"))
		self.assertFails("NOT_FOUND", 404)

	def test_stale(self):
		row = self.site.row("Studio Reference", "rm-late-shift")
		row["modified"] = datetime(2026, 11, 25, 9)
		self.assertIsNone(self.set(feasibility="can", base_modified=datetime(2026, 11, 25, 8)))
		self.assertFails("STALE", 409)

	def test_roles_and_shadow_and_actions(self):
		for user in (CREATOR_USER, STORY_USER, BOT_USER):
			self.as_(user)
			self.assertRefused(self.set, feasibility="can")
			self.reset_response()
		self.as_(LEAD_USER)
		self.assertIsNotNone(self.set(feasibility="cant"))
		self.assertShadow(self.set, feasibility="can")
		self.as_(CREATOR_USER)
		self.assertNotIn("set_feasibility", refs.get(reference_id="rm-late-shift")["actions"])

	def test_the_fixture_matches(self):
		assert_matches_shape(load_fixture("references.set_feasibility"), "references.set_feasibility")


# ---- 4 and 7. today.get as another person, another day, the rule-change line -------------------------------


class TestTodayAsAndDay(TodayBase):
	def get(self, role, **kw):
		self.as_(role)
		out = today_api.get(**kw)
		self.assertIsNotNone(out, self.site.error)
		return out

	def test_as_shows_that_persons_today_without_actions(self):
		mine = self.get(CREATOR)
		self.as_(FOUNDER)
		seen = today_api.get(as_="kareem")
		assert_matches_shape(seen, "today.get")
		self.assertEqual(seen["viewing_as"], {"key": "kareem", "full_name": "Kareem"})
		self.assertEqual(seen["role"], "Creator")
		self.assertEqual([b["key"] for b in seen["blocks"]], [b["key"] for b in mine["blocks"]])
		self.assertEqual([[l["id"] for l in b["lines"]] for b in seen["blocks"]], [[l["id"] for l in b["lines"]] for b in mine["blocks"]])
		self.assertTrue(any(l["actions"] for b in mine["blocks"] for l in b["lines"]))
		self.assertTrue(all(l["actions"] == [] for b in seen["blocks"] for l in b["lines"]))
		self.assertEqual(seen["counts"], mine["counts"] | {"unread_notifications": seen["counts"]["unread_notifications"]})

	def test_the_lead_may_and_everyone_else_may_not(self):
		self.assertEqual(self.get(LEAD, as_="reem")["viewing_as"]["key"], "reem")
		self.assertEqual(self.get(LEAD, as_="reem")["role"], "Story Lead")
		for role in (CREATOR, STORY):
			self.as_(role)
			self.assertIsNone(today_api.get(as_="abdelrahman"))
			self.assertFails("NOT_PERMITTED", 403)
		self.site.login("bot@example.test", ["Studio Service"])
		self.assertIsNone(today_api.get(as_="kareem"))
		self.assertFails("NOT_PERMITTED", 403)

	def test_unknown_person_and_a_person_with_no_today(self):
		self.as_(FOUNDER)
		self.assertIsNone(today_api.get(as_="nobody"))
		self.assertFails("NOT_FOUND", 404)
		self.site.add("Studio Person", name="mod", person_key="mod", full_name="Mod", studio_role="Moderator", user=None)
		self.assertIsNone(today_api.get(as_="mod"))
		self.assertFails("VALIDATION", 422, "as")

	def test_a_person_with_no_login_still_has_a_today(self):
		out = self.get(FOUNDER, as_="asmaa")
		self.assertEqual((out["viewing_as"]["key"], out["counts"]["unread_notifications"]), ("asmaa", 0))

	def test_another_day_lists_that_days_posts_tasks_and_shoot(self):
		out = self.get(FOUNDER, date=date(2026, 11, 26))
		assert_matches_shape(out, "today.get")
		self.assertEqual(out["date"], "2026-11-26")
		keys = [b["key"] for b in out["blocks"]]
		self.assertEqual(keys, [k for k in ("day_shoots", "day_posts", "day_tasks") if k in keys])
		self.assertIn("day_posts", keys)
		self.assertIn("SP-2026-00230", [l["id"] for b in out["blocks"] for l in b["lines"]])
		self.assertTrue(all(l["actions"] == [] for b in out["blocks"] for l in b["lines"]))
		self.assertEqual(out["counts"]["total"], 0)
		self.assertIsNone(out["viewing_as"])

	def test_a_day_with_nothing_is_empty_and_valid(self):
		out = self.get(FOUNDER, date=date(2026, 12, 30))
		self.assertEqual(out["blocks"], [])
		assert_matches_shape(out, "today.get")

	def test_a_creator_sees_only_their_own_posts_on_a_day(self):
		self.assertIn("SP-2026-00175", self.ids(self.get(CREATOR, date=date(2026, 11, 24)), "day_posts"))
		self.assertNotIn("SP-2026-00230", self.ids(self.get(CREATOR, date=date(2026, 11, 26)), "day_posts"))
		self.assertEqual(self.get(STORY, date=date(2026, 11, 26))["blocks"], [])  # the TikTok post is not a story

	def test_as_and_another_day_together(self):
		out = self.get(FOUNDER, as_="kareem", date=date(2026, 11, 24))
		self.assertEqual(out["viewing_as"]["key"], "kareem")
		self.assertIn("SP-2026-00175", self.ids(out, "day_posts"))

	def test_the_fixtures_match(self):
		for name in ("today.get.as", "today.get.day", "today.get.story"):
			assert_matches_shape(load_fixture(name), "today.get")
		story = load_fixture("today.get.story")
		miss = next(b for b in story["blocks"] if b["key"] == "didnt_go_out")
		self.assertIn("wont_post", miss["lines"][0]["actions"])


class TestRuleChanges(TodayBase):
	def seed(self):
		super().seed()
		s = self.site
		s.add("Studio Rule", name="retire_new_customer_cpp", rule_key="retire_new_customer_cpp", unit="EGP", default_value=400, meaning="x")
		for i, (when, value) in enumerate(((date(2026, 11, 1), 450), (date(2026, 11, 28), 500)), 1):
			s.add("Studio Rule Value", parent="retire_new_customer_cpp", parenttype="Studio Rule", idx=i, valid_from=when, value=value, archived=0)  # fmt: skip
		for at, row, by in (
			(dt(15, 10), {"valid_from": "2026-11-01", "value": 450}, "ali@example.test"),  # eleven days ago: out
			(dt(23, 9, 30), {"valid_from": "2026-11-28", "value": 500}, "abdelrahman@example.test"),
		):
			s.add("Version", name=f"V-{at:%d}", ref_doctype="Studio Rule", docname="retire_new_customer_cpp", creation=at, owner=by, data=json.dumps({"added": [["dated_values", row]], "changed": [], "removed": [], "row_changed": []}))  # fmt: skip

	def lines(self, role):
		self.as_(role)
		blocks = {b["key"]: b for b in today_api.get()["blocks"]}
		return blocks.get("rules_changed")

	def test_the_founder_and_the_lead_get_a_line_per_change_of_the_last_7_days(self):
		for role in (FOUNDER, LEAD):
			block = self.lines(role)
			self.assertEqual(block["title"], "Rules changed this week")
			self.assertEqual(len(block["lines"]), 1)
			line = block["lines"][0]
			self.assertEqual(line["title"], "Retire new customer cpp: 450 EGP → 500 EGP")
			self.assertEqual(line["subtitle"], "From Sat 28 Nov")
			self.assertEqual((line["route"], line["ref"]), ("/settings?section=rules", {"doctype": "Studio Rule", "name": "retire_new_customer_cpp"}))
			self.assertEqual(line["actions"], ["open"])

	def test_nobody_else_sees_it(self):
		for role in (CREATOR, STORY):
			self.assertIsNone(self.lines(role))

	def test_a_value_set_to_what_it_already_was_is_no_change(self):
		for r in self.site.rows("Studio Rule Value"):
			if r["value"] == 500:
				r["value"] = 450
		self.site.row("Version", "V-23")["data"] = json.dumps({"added": [["dated_values", {"valid_from": "2026-11-28", "value": 450}]]})
		self.assertIsNone(self.lines(FOUNDER))

	def test_the_line_reads_in_arabic(self):
		set_lang(self.site, "abdelrahman", "ar")
		line = self.lines(FOUNDER)["lines"][0]
		self.assertEqual(self.lines(FOUNDER)["title"], words.say("block.rules_changed", "ar"))
		self.assertIn("من", line["title"])
		self.assertIn("500 EGP", line["title"])
		self.assertTrue(line["subtitle"].startswith("ابتداءً من"))


# ---- 6. calendar.changes -----------------------------------------------------------------------------


class TestCalendarChanges(WorldCase):
	def setUp(self):
		super().setUp()
		s = self.site

		def version(name, doc, at, who, *changed):
			s.add("Version", name=name, ref_doctype="Social Post", docname=doc, creation=at, owner=who, data=json.dumps({"changed": [list(c) for c in changed]}))  # fmt: skip

		version("V1", "SP-2026-00224", datetime(2026, 11, 25, 11, 20), USERS["ali"], ("slot_time", "2026-11-26 20:00:00", "2026-11-27 20:00:00"))
		version("V2", "SP-2026-00218", datetime(2026, 11, 24, 18), USERS["abdelrahman"], ("status", "Draft", "Cancelled"), ("skip_reason", None, "Same footage as Sunday"))
		version("V3", "SP-2026-00218", datetime(2026, 11, 23, 9, 40), USERS["ali"], ("status", "Cancelled", "Draft"), ("skip_reason", "Same footage", None))
		version("V4", "SP-2026-00224", datetime(2026, 11, 10, 9), USERS["ali"], ("slot_time", "2026-11-12 20:00:00", "2026-11-13 20:00:00"))  # too old
		version("V5", "SP-2026-00224", datetime(2026, 11, 24, 9), USERS["ali"], ("caption", "a", "b"))  # not a calendar change
		s.row("Social Post", "SP-2026-00224")["creation"] = datetime(2026, 11, 1)
		s.row("Social Post", "SP-2026-00218")["creation"] = datetime(2026, 11, 1)
		s.add("Social Post", name="SP-2026-00300", title=None, studio_piece="PC-00188", studio_channel="Feed reel", slot_time=datetime(2026, 12, 2, 20), status="Draft", posting_mode="By hand", creation=datetime(2026, 11, 22, 10, 15), owner=USERS["reem"], modified=datetime(2026, 11, 22, 10, 15))  # fmt: skip
		self.login("ali")

	def test_what_changed_newest_first(self):
		out = self.call(calendar_api.changes)
		assert_matches_shape(out, "calendar.changes")
		self.assertEqual([i["kind"] for i in out["items"]], ["moved", "wont_post", "put_back", "added"])
		moved, wont, back, added = out["items"]
		self.assertEqual((moved["post"]["id"], moved["old_slot"], moved["new_slot"], moved["by"]["key"]), ("SP-2026-00224", "2026-11-26T20:00:00+02:00", "2026-11-27T20:00:00+02:00", "ali"))
		self.assertEqual(moved["text"], "Moved from Thu 26 Nov, 20:00 to Fri 27 Nov, 20:00")
		self.assertEqual((wont["reason"], wont["by"]["key"], wont["text"]), ("Same footage as Sunday", "abdelrahman", "Marked won't post: Same footage as Sunday"))
		self.assertEqual(back["text"], "Put back on the calendar")
		self.assertEqual((added["post"]["id"], added["by"]["key"], added["new_slot"]), ("SP-2026-00300", "reem", "2026-12-02T20:00:00+02:00"))
		self.assertTrue(added["text"].startswith("Added to the calendar for"))

	def test_a_slot_kept_in_the_site_date_format_is_read_and_an_unreadable_one_is_skipped(self):
		s = self.site
		s.add("Version", name="V6", ref_doctype="Social Post", docname="SP-2026-00224", creation=datetime(2026, 11, 25, 12), owner=USERS["ali"], data=json.dumps({"changed": [["slot_time", "29-11-2026 13:00:00", "30-11-2026 13:00:00"]]}))  # fmt: skip
		s.add("Version", name="V7", ref_doctype="Social Post", docname="SP-2026-00224", creation=datetime(2026, 11, 25, 12, 5), owner=USERS["ali"], data=json.dumps({"changed": [["slot_time", "not a date", "30-11-2026 13:00:00"]]}))  # fmt: skip
		with mock.patch.object(calendar_changes, "_site_date_format", return_value="dd-mm-yyyy"):
			out = self.call(calendar_api.changes)
		first = out["items"][0]
		self.assertEqual((first["kind"], first["old_slot"], first["new_slot"]), ("moved", "2026-11-29T13:00:00+02:00", "2026-11-30T13:00:00+02:00"))
		self.assertEqual(len([i for i in out["items"] if i["kind"] == "moved"]), 2)  # V7 is skipped, never a 500

	def test_a_post_the_import_brought_is_not_added(self):
		self.site.row("Social Post", "SP-2026-00300")["legacy_id"] = "ev-1"
		out = self.call(calendar_api.changes)
		self.assertNotIn("added", [i["kind"] for i in out["items"]])

	def test_version_dt_reads_each_site_format(self):
		self.assertEqual(calendar_changes.version_dt("29-11-2026 13:00:00", "dd-mm-yyyy"), datetime(2026, 11, 29, 13))
		self.assertEqual(calendar_changes.version_dt("11-29-2026 13:00", "mm-dd-yyyy"), datetime(2026, 11, 29, 13))
		self.assertEqual(calendar_changes.version_dt("2026-11-29 13:00:00"), datetime(2026, 11, 29, 13))
		self.assertIsNone(calendar_changes.version_dt("soon", "dd-mm-yyyy"))
		self.assertIsNone(calendar_changes.version_dt(None))

	def test_days_window_and_validation(self):
		week = self.call(calendar_api.changes, days=30)
		self.assertEqual(len(week["items"]), 7)  # the 10 Nov move and the two posts added on 1 Nov are inside 30 days
		self.assertEqual(len(self.call(calendar_api.changes, days=1)["items"]), 2)
		for bad in (0, 31, "x"):
			self.refused("VALIDATION", calendar_api.changes, days=bad)
			self.assertEqual(self.site.error["error"]["field"], "days")

	def test_who_may_call_is_who_may_read_the_calendar(self):
		for who in ("kareem", "reem", "abdelrahman"):
			self.login(who)
			self.assertIsNotNone(self.call(calendar_api.changes))
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.assertIsNotNone(self.call(calendar_api.changes))
		self.site.login("mod@jarz.test", ["Studio Moderator"])
		self.refused("NOT_PERMITTED", calendar_api.changes)

	def test_the_lines_read_in_arabic(self):
		set_lang(self.site, "ali", "ar")
		out = self.call(calendar_api.changes)
		self.assertTrue(out["items"][0]["text"].startswith("اتنقل من"))
		self.assertIn("اتحدد إنه مش هيتنشر", out["items"][1]["text"])
		self.assertEqual(out["items"][2]["text"], words.say("cal.put_back", "ar"))

	def test_the_fixture_matches(self):
		assert_matches_shape(load_fixture("calendar.changes"), "calendar.changes")


if __name__ == "__main__":
	unittest.main()
