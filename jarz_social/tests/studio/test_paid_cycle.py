"""The paid cycle (API_CONTRACT 1.15): Ali's call on a ready creative, results on the creative, link health, variation from
a winner, remake from a reference and what is winning. Wednesday 25 November 2026."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.api.studio import paid, pieces, references, results
from jarz_social.services.studio import actor, approval, lifecycle, lifecycle_facts, paid_cycle, words
from jarz_social.services.studio import paid_view as paid_view_service
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.tests.studio import _facts as F
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape, load_fixture
from jarz_social.tests.studio.test_approval import FOUNDER, LEAD, V1, ApprovalSite
from jarz_social.tests.studio.test_paid_view import TEST, WIN, ViewCase

TODAY = date(2026, 11, 25)
RULES = {"winner_min_purchases": 7, "winner_max_cpp": 150, "again_max_cpp": 185, "one_more_max_spend": 1000}


class TestVerdict(unittest.TestCase):
	"""The verdict is read from the rule numbers it is given; nothing is hard-coded (edges follow paid-rules.md)."""

	def v(self, spend, buys, **over):
		return paid_cycle.verdict_of(spend, buys, {**RULES, **over})[0]

	def test_the_winner_line_includes_its_numbers(self):
		self.assertEqual(self.v(1050, 7), "winner")  # 7 at exactly 150
		self.assertEqual(self.v(700, 7), "winner")  # a winner is a winner under the minimum spend
		self.assertEqual(self.v(1060, 7), "one_more")  # 151 a purchase
		self.assertEqual(self.v(2000, 6), "off")  # 6 at 333: above the one-more line
		self.assertEqual(self.v(1100, 6), "one_more")  # 6 at 183: under the winner count, inside the one-more line

	def test_too_early_is_under_the_minimum_spend(self):
		self.assertEqual(self.v(999, 3), "too_early")
		self.assertEqual(self.v(999, 0), "too_early")
		self.assertEqual(self.v(1000, 0), "off")

	def test_one_more_and_off_lines(self):
		self.assertEqual(self.v(1850, 10, winner_max_cpp=100), "one_more")  # 185 exactly
		self.assertEqual(self.v(1860, 10, winner_max_cpp=100), "off")  # 186
		self.assertEqual(self.v(5000, 0), "off")

	def test_every_number_comes_from_the_rules_given(self):
		self.assertEqual(self.v(1050, 7, winner_max_cpp=149), "one_more")
		self.assertEqual(self.v(1050, 7, winner_min_purchases=8), "one_more")
		self.assertEqual(self.v(900, 5, one_more_max_spend=800), "one_more")  # 180 a purchase, tested (900 is over 800)
		self.assertEqual(self.v(900, 5, one_more_max_spend=1500), "too_early")
		self.assertEqual(self.v(900, 2, one_more_max_spend=800, again_max_cpp=500), "one_more")  # 450
		self.assertEqual(self.v(900, 2, one_more_max_spend=800, again_max_cpp=449), "off")

	def test_the_line_is_in_words_in_both_languages(self):
		_v, line = paid_cycle.verdict_of(1050, 7, RULES)
		self.assertEqual(str(line), "7+ purchases at 150 EGP or less")
		self.assertIn("150", words.render(line, "ar"))
		self.assertNotEqual(str(line), words.render(line, "ar"))

	def test_cost_per_purchase_rounds_and_is_none_without_a_purchase(self):
		self.assertEqual(paid_cycle.cost_per_purchase(1000, 7), 143)
		self.assertIsNone(paid_cycle.cost_per_purchase(1000, 0))

	def test_a_piece_is_in_for_ads_when_approved_paid_and_not_a_story(self):
		ok = {"stage": "Approved", "use": "Feed + paid", "format": "reel", "archived": 0}
		self.assertTrue(paid_cycle.is_for_ads(ok))
		for bad in ({"stage": "In review"}, {"stage": "Rejected"}, {"use": "Feed only"}, {"format": "story"}, {"archived": 1}, {"use": None}):
			self.assertFalse(paid_cycle.is_for_ads({**ok, **bad}), bad)

	def test_the_labels_are_the_content_creator_lists(self):
		self.assertEqual(len(paid_cycle.HOOK_TYPES), 12)
		self.assertEqual(paid_cycle.label_errors("The solo reward", "Sound first"), [])
		self.assertEqual(paid_cycle.label_errors(None, ""), [])
		self.assertEqual(len(paid_cycle.label_errors("nope", "nope")), 2)

	def test_waiting_for_a_maker_only_when_ali_asked(self):
		from jarz_social.services.studio import derived

		self.assertEqual(derived.waiting_for("To edit", "Fix", True), "creator")
		self.assertEqual(derived.waiting_for("To edit", "Fix", True, "edit_asked"), "maker")
		self.assertEqual(derived.waiting_for("To edit", "Fix", True, "refused"), "creator")
		self.assertIsNone(derived.waiting_for("Approved", "Approved", True, "edit_asked"))

	def test_the_fixtures_match_their_shapes(self):
		for name in ("paid.creative_decide", "pieces.variation_from", "references.remake", "results.link_health", "results.winning"):
			assert_matches_shape(load_fixture(name), name)
		assert_matches_shape(load_fixture("paid.creative_decide.edit_asked"), "paid.creative_decide")


class CycleCase(ViewCase):
	def setUp(self):
		super().setUp()
		frappe.flags = SimpleNamespace()  # the lifecycle writes a piece under the service flag
		self.addCleanup(lambda: setattr(frappe, "flags", None))
		for target in ("jarz_social.services.studio.paid_cycle.today_cairo", "jarz_social.services.studio.library_api.today_cairo"):
			p = mock.patch(target, lambda: TODAY, create=True)
			p.start()
			self.addCleanup(p.stop)
		self.login("ali")

	def decide(self, piece, decision, reason=None, **kw):
		return self.call(paid.creative_decide, piece_id=piece, decision=decision, reason=reason, request_id=f"d-{piece}-{decision}-{reason}", **kw)

	def get(self, piece):
		out = self.call(pieces.get, piece_id=piece)
		self.assertIsNotNone(out, self.site.error)
		return out

	def in_for_ads(self, piece):
		self.login("abdelrahman")
		view = self.view()
		self.login("ali")
		return piece in {i["piece"]["id"] for g in ("ready", "needs_fix") for i in view[g]["items"]}

	def row(self, piece):
		return self.site.row("Studio Piece", piece)


class TestWhoMayDecide(CycleCase):
	def setUp(self):
		super().setUp()
		self.piece("P1", "RUN")

	def test_the_lead_and_the_founder_decide(self):
		for who in ("ali", "abdelrahman"):
			self.login(who)
			out = self.decide("P1", "refuse", f"jar is cut off ({who})")
			self.assertIsNotNone(out, self.site.error)
			assert_matches_shape(out, "paid.creative_decide")

	def test_the_script_user_and_a_creator_cannot(self):
		self.site.login("bot@jarz.test", [actor.SERVICE], "Live")
		self.assertIsNone(self.decide("P1", "refuse", "jar is cut off"))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")
		self.login("kareem")
		self.refused("NOT_PERMITTED", paid.creative_decide, piece_id="P1", decision="take", request_id="c1")
		self.assertIsNone(self.row("P1").get("ad_decision"))

	def test_shadow_mode_is_read_only(self):
		self.login("ali", mode="Shadow")
		self.refused("SHADOW_MODE", paid.creative_decide, piece_id="P1", decision="take", request_id="s1")

	def test_a_wrong_decision_or_piece(self):
		self.refused("VALIDATION", paid.creative_decide, piece_id="P1", decision="maybe", request_id="v1")
		self.refused("VALIDATION", paid.creative_decide, piece_id="", decision="take", request_id="v2")
		self.refused("NOT_FOUND", paid.creative_decide, piece_id="P-NONE", decision="take", request_id="v3")

	def test_the_same_request_id_is_one_call(self):
		first = self.call(paid.creative_decide, piece_id="P1", decision="refuse", reason="the jar is cut off", request_id="same")
		again = self.call(paid.creative_decide, piece_id="P1", decision="refuse", reason="the jar is cut off", request_id="same")
		self.assertEqual(first, again)
		self.assertEqual(len(self.site.rows("Studio Decision")), 1)


class TestNotForAds(CycleCase):
	def test_only_a_piece_in_for_ads_can_be_decided(self):
		self.piece("P-REVIEW", "RUN", stage="In review")
		self.piece("P-FEED", "RUN", use="Feed only")
		self.piece("P-REJ", "RUN", stage="Rejected", rejected_reason="never")
		self.piece("P-STORY", "RUN", use="Stories only", fmt="story")
		for name in ("P-REVIEW", "P-FEED", "P-REJ", "P-STORY"):
			self.assertIsNone(self.decide(name, "take"), name)
			assert_error_envelope(self.site.error, "NOT_FOR_ADS")
			self.assertEqual(self.site.response["http_status_code"], 422)
			self.assertEqual(self.site.error["error"]["field"], "piece_id")


class TestReasonRequired(CycleCase):
	def setUp(self):
		super().setUp()
		self.piece("P1", "RUN")

	def test_refuse_and_ask_edit_need_five_characters(self):
		for decision in ("refuse", "ask_edit"):
			for reason in (None, "", "   ", "abcd", " ab "):
				self.assertIsNone(self.decide("P1", decision, reason), (decision, reason))
				assert_error_envelope(self.site.error, "REASON_REQUIRED")
				self.assertEqual((self.site.response["http_status_code"], self.site.error["error"]["field"]), (422, "reason"))
		self.assertIsNone(self.row("P1").get("ad_decision"))

	def test_take_needs_no_reason(self):
		out = self.decide("P1", "take")
		self.assertIsNotNone(out, self.site.error)
		self.assertEqual(out["ad_decision"]["decision"], "taken")
		self.assertIsNone(out["ad_decision"]["reason"])


class TestTake(CycleCase):
	def test_every_format_joins_the_queue(self):
		self.piece("P-STATIC", "RUN")
		self.piece("P-REEL", "RUN", fmt="reel", use="Feed + paid", stage="Posted")
		self.piece("P-CAR", "RUN", fmt="carousel", use="Paid only")
		for name in ("P-STATIC", "P-REEL", "P-CAR"):
			out = self.decide(name, "take", "go")
			self.assertIsNotNone(out, (name, self.site.error))
			self.assertEqual(out["ad_decision"]["decision"], "taken")
			self.assertEqual((out["ad_decision"]["by"]["key"], out["ad_decision"]["reason"]), ("ali", "go"))
		queued = [r for r in self.site.rows("Studio Ad") if r.get("state") == "Queued"]
		self.assertEqual(sorted(r["piece"] for r in queued), ["P-CAR", "P-REEL", "P-STATIC"])
		self.assertEqual(sorted(r["queue_rank"] for r in queued), [1, 2, 3])
		self.assertEqual({r["queue_note"] for r in queued}, {"go"})

	def test_taking_twice_is_already_done(self):
		self.piece("P1", "RUN")
		self.assertIsNotNone(self.decide("P1", "take"))
		self.assertIsNone(self.call(paid.creative_decide, piece_id="P1", decision="take", request_id="again"))
		assert_error_envelope(self.site.error, "ALREADY_DONE")

	def test_the_decision_is_on_every_read(self):
		self.piece("P1", "RUN")
		self.decide("P1", "take")
		got = self.get("P1")["ad_decision"]
		self.assertEqual((got["decision"], got["by"]["full_name"]), ("taken", "Ali"))
		self.assertTrue(got["at"])
		lib = self.call(pieces.library)
		self.assertEqual(lib["items"][0]["piece"]["ad_decision"]["decision"], "taken")


class TestRefuse(CycleCase):
	def setUp(self):
		super().setUp()
		self.piece("P1", "RUN")
		self.piece("P2", "RUN")

	def test_the_piece_leaves_for_ads_and_keeps_its_use_and_stage(self):
		self.assertTrue(self.in_for_ads("P1"))
		out = self.decide("P1", "refuse", "The jar is cut off in the first second")
		self.assertIsNotNone(out, self.site.error)
		d = out["ad_decision"]
		self.assertEqual((d["decision"], d["reason"], d["by"]["key"]), ("refused", "The jar is cut off in the first second", "ali"))
		self.assertFalse(self.in_for_ads("P1"))
		self.assertTrue(self.in_for_ads("P2"))
		self.assertEqual((out["stage"], out["use"]), ("Approved", "Feed + paid"))

	def test_it_shows_in_the_library_under_the_refused_filter(self):
		self.decide("P1", "refuse", "The jar is cut off")
		lib = self.call(pieces.library, flag="refused")
		self.assertEqual([i["piece"]["id"] for i in lib["items"]], ["P1"])
		self.assertTrue(lib["items"][0]["usage_flags"]["refused"])
		self.assertEqual(lib["counts"]["refused"], 1)
		assert_matches_shape(lib, "pieces.library")
		self.assertEqual(self.call(pieces.library, flag="ready")["counts"]["refused"], 1)  # the chip counts ignore the flag asked

	def test_the_founder_gets_one_decisions_line_and_can_dismiss_it(self):
		self.decide("P1", "refuse", "The jar is cut off")
		rows = self.site.rows("Studio Decision")
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["question"], "Ali refused Piece P1: The jar is cut off")
		self.assertEqual((rows[0]["status"], rows[0]["answer_kind"]), ("Open", "Option"))
		self.assertEqual(len(rows[0]["options"]), 2)
		self.assertIn("P1", rows[0]["context"])

	def test_the_founder_refusing_himself_gets_no_line(self):
		self.login("abdelrahman")
		self.assertIsNotNone(self.decide("P1", "refuse", "The jar is cut off"))
		self.assertEqual(self.site.rows("Studio Decision"), [])

	def test_a_new_decision_replaces_the_old_one(self):
		self.decide("P1", "refuse", "The jar is cut off")
		out = self.decide("P1", "take", "Fine after all")  # a refused piece can still be decided: its use and stage did not change
		self.assertIsNotNone(out, self.site.error)
		self.assertEqual(out["ad_decision"]["decision"], "taken")
		self.assertEqual(out["ad_decision"]["reason"], "Fine after all")
		self.assertEqual(self.call(pieces.library, flag="refused")["items"], [])

	def test_the_history_says_what_was_decided(self):
		people = SimpleNamespace(key=lambda k: None, user=lambda u: None)
		for new, text in (("taken", "Taken into ads"), ("refused", "Refused for ads"), ("edit_asked", "Edit asked before ads")):
			self.assertEqual(str(piece_wire._history_summary("ad_decision", None, new, people)), text)
		self.assertEqual(str(piece_wire._history_summary("ad_decision", "refused", None, people)), "Ad call closed")
		self.assertEqual(str(piece_wire._history_summary("ad_decision_reason", None, "Too dark", people)), "Reason: Too dark")


class TestAskEdit(CycleCase):
	def setUp(self):
		super().setUp()
		self.piece("P1", "RUN")
		self.calls = []

		def fix(version, actor_, reason=None, ask_ads=False):
			"""What the real call does to the rows: the version carries the fix note and the piece goes to To edit."""
			self.calls.append((version, reason, ask_ads))
			self.site.row("Studio Version", version).update(review_outcome="Fix", review_reason=reason)
			self.site.row("Studio Piece", "P1")["stage"] = "To edit"
			return {"version": version, "stage": "To edit"}

		p = mock.patch.object(approval, "fix", fix)
		p.start()
		self.addCleanup(p.stop)

	def test_a_fix_request_goes_on_the_current_version_and_the_piece_waits_on_its_maker(self):
		out = self.decide("P1", "ask_edit", "Open on the spoon, not the jar")
		self.assertIsNotNone(out, self.site.error)
		self.assertEqual(self.calls, [("P1-v1", "Open on the spoon, not the jar", True)])
		self.assertEqual((out["stage"], out["waiting_for"]), ("To edit", "maker"))
		self.assertEqual(out["ad_decision"]["decision"], "edit_asked")
		self.assertEqual(out["ad_decision"]["reason"], "Open on the spoon, not the jar")
		assert_matches_shape(out, "paid.creative_decide")

	def test_it_leaves_for_ads_until_a_new_version_is_approved(self):
		self.decide("P1", "ask_edit", "Open on the spoon, not the jar")
		self.assertFalse(self.in_for_ads("P1"))
		self.assertEqual(self.call(pieces.paid_view)["ready"]["count"], 0)
		again = self.call(paid.creative_decide, piece_id="P1", decision="take", request_id="t")
		self.assertIsNone(again)  # To edit: not in For ads
		assert_error_envelope(self.site.error, "NOT_FOR_ADS")

	def test_the_sent_back_count_of_the_maker_still_counts_it(self):
		self.decide("P1", "ask_edit", "Open on the spoon, not the jar")
		self.site.row("Studio Piece", "P1")["assignee"] = "ali"
		self.login("abdelrahman")
		self.assertEqual(self.call(pieces.get, piece_id="P1")["waiting_for"], "maker")


class TestAskEditAndApprove(ApprovalSite):
	"""The real approval glue: Ali sends the current version back, and a new approved version closes the request."""

	def setUp(self):
		super().setUp()
		approval.approve(V1, FOUNDER)  # Approved

	def asked(self, version=V1):
		self.site.row("Studio Piece", "PC-00001").update(ad_decision="edit_asked", ad_decision_reason="Open on the spoon", ad_decision_version=version)

	def test_the_lead_may_send_it_back_for_ads_and_nobody_else_but_the_founder_may_otherwise(self):
		from jarz_social.services.studio.errors import StudioNotPermittedError

		with self.assertRaises(StudioNotPermittedError):
			approval.fix(V1, LEAD, "Open on the spoon")  # an ordinary fix stays the founder's
		out = approval.fix(V1, LEAD, "Open on the spoon", ask_ads=True)
		self.assertEqual(out["stage"], "To edit")
		self.assertEqual((self.outcome(), self.site.row("Studio Version", V1)["review_reason"]), ("Fix", "Open on the spoon"))

	def test_a_published_version_cannot_be_sent_back(self):
		from jarz_social.services.studio.errors import StudioGateError

		with mock.patch("jarz_social.services.studio.versions.is_published", lambda v: True):
			with self.assertRaises(StudioGateError):
				approval.fix(V1, LEAD, "Open on the spoon", ask_ads=True)

	def test_a_new_approved_version_returns_the_piece_to_ready(self):
		approval.fix(V1, LEAD, "Open on the spoon", ask_ads=True)
		self.asked("PC-00001-v0")  # the request was made on an older version than the one now approved
		self.assertEqual(self.stage(), "To edit")
		approval.approve(V1, FOUNDER)
		row = self.site.row("Studio Piece", "PC-00001")
		self.assertEqual(self.stage(), "Approved")
		for field in ("ad_decision", "ad_decision_reason", "ad_decision_by", "ad_decision_at", "ad_decision_version"):
			self.assertFalse(row.get(field), field)

	def test_approving_the_same_version_again_does_not_close_it(self):
		approval.fix(V1, LEAD, "Open on the spoon", ask_ads=True)
		self.asked(V1)
		approval.approve(V1, FOUNDER)  # he changed his mind on the version Ali sent back
		self.assertEqual(self.site.row("Studio Piece", "PC-00001")["ad_decision"], "edit_asked")

	def test_only_an_edit_request_is_closed(self):
		self.site.row("Studio Piece", "PC-00001").update(ad_decision="refused", ad_decision_version="PC-00001-v0")
		self.assertFalse(paid_cycle.close_edit_request("PC-00001", V1))
		self.assertEqual(self.site.row("Studio Piece", "PC-00001")["ad_decision"], "refused")


class TestPaidResult(CycleCase):
	def setUp(self):
		super().setUp()
		self.piece("P-WIN", "RUN")
		self.piece("P-ONE", "RUN")
		self.piece("P-OFF", "RUN")
		self.piece("P-EARLY", "RUN")
		self.piece("P-NEVER", "RUN")
		self.ad("W1", "P-WIN", TEST, [(date(2026, 11, 10), 700, 5), (date(2026, 11, 24), 350, 2)], first_spend_date=date(2026, 11, 10))
		self.ad("W2", "P-WIN", WIN, [(date(2026, 11, 20), 100, 1)])
		self.ad("O1", "P-ONE", TEST, [(date(2026, 11, 12), 1200, 7)])
		self.ad("X1", "P-OFF", TEST, [(date(2026, 11, 12), 2000, 2)])
		self.ad("E1", "P-EARLY", TEST, [(date(2026, 11, 22), 400, 2)])

	def result(self, piece):
		return self.get(piece)["paid_result"]

	def test_the_totals_over_every_linked_ad(self):
		r = self.result("P-WIN")
		self.assertEqual((r["ads_count"], r["spend"], r["purchases"], r["cost_per_purchase"]), (2, 1150, 8, 144))
		self.assertEqual((r["first_ran"], r["last_ran"], r["in_ads_now"]), ("2026-11-10", "2026-11-24", True))
		assert_matches_shape(r, "PaidResult")

	def test_in_ads_now_is_the_last_seven_days(self):
		self.assertFalse(self.result("P-ONE")["in_ads_now"])  # last spend 12 Nov
		self.assertTrue(self.result("P-EARLY")["in_ads_now"])  # 22 Nov, inside 19-25 Nov

	def test_the_verdict_comes_from_the_rule_table(self):
		self.assertEqual(self.result("P-WIN")["verdict"], "winner")  # 8 purchases at 144
		self.assertEqual(self.result("P-WIN")["verdict_line"], "7+ purchases at 150 EGP or less")
		self.assertEqual(self.result("P-ONE")["verdict"], "one_more")  # 7 at 171: not a winner, inside the 185 line
		self.assertEqual(self.result("P-OFF")["verdict"], "off")  # 2 at 1000
		self.assertEqual(self.result("P-EARLY")["verdict"], "too_early")  # 400 spent
		self.assertIsNone(self.result("P-NEVER"))

	def test_a_changed_rule_changes_the_verdict(self):
		def set_rule(key, value):
			self.site.add("Studio Rule", name=key, rule_key=key, unit="EGP", default_value=value)
			frappe.local.studio_rule_cache = {}

		set_rule("winner_max_cpp", 140)  # 144 is no longer under the winner line
		self.assertEqual(self.result("P-WIN")["verdict"], "one_more")
		self.assertEqual(self.result("P-WIN")["verdict_line"], "At 185 EGP or less with a purchase: one more round")
		set_rule("winner_max_cpp", 144)  # the line moves with the rule
		self.assertEqual(self.result("P-WIN")["verdict"], "winner")
		self.assertEqual(self.result("P-WIN")["verdict_line"], "7+ purchases at 144 EGP or less")
		set_rule("winner_max_cpp", 150)
		set_rule("one_more_max_spend", 5000)  # nothing under 5,000 is tested yet
		self.assertEqual(self.result("P-ONE")["verdict"], "too_early")
		self.assertEqual(self.result("P-WIN")["verdict"], "winner")  # a winner stays one
		set_rule("one_more_max_spend", 1000)
		set_rule("again_max_cpp", 160)
		self.assertEqual(self.result("P-ONE")["verdict"], "off")  # 171 is above 160

	def test_a_piece_with_no_spend_has_no_result(self):
		self.piece("P-ZERO", "RUN")
		self.ad("Z1", "P-ZERO", TEST, [(date(2026, 11, 24), 0, 0)])
		self.assertIsNone(self.result("P-ZERO"))

	def test_it_is_where_the_contract_lists_it(self):
		self.assertEqual(self.get("P-WIN")["paid_result"]["verdict"], "winner")
		lib = {i["piece"]["id"]: i["piece"] for i in self.call(pieces.library)["items"]}
		self.assertEqual(lib["P-WIN"]["paid_result"]["verdict"], "winner")
		self.assertIsNone(lib["P-NEVER"]["paid_result"])
		view = self.call(pieces.paid_view)
		in_ads = {i["piece"]["id"]: i["piece"] for g in ("in_ads", "ran_before", "ready") for i in view[g]["items"]}
		self.assertEqual(in_ads["P-WIN"]["paid_result"]["spend"], 1150)
		self.assertIn("paid_result", in_ads["P-NEVER"])
		board = self.call(pieces.board)
		cards = [c for col in board["columns"] for c in col["items"]] if "columns" in board else []
		for card in cards:
			self.assertNotIn("paid_result", card)  # a board of hundreds of cards does not pay for it
		lst = self.call(pieces.list)
		for item in lst["items"]:
			self.assertNotIn("paid_result", item)

	def test_the_read_count_is_flat(self):
		from jarz_social.tests.studio._querycount import QueryCounter

		self.call(pieces.library)
		with QueryCounter() as small:
			self.call(pieces.library)
		for i in range(40):
			self.piece(f"M{i}", "RUN")
			self.ad(f"MA{i}", f"M{i}", TEST, [(date(2026, 11, 24), 10, 1)])
		with QueryCounter() as large:
			self.call(pieces.library)
		self.assertEqual(small.n, large.n)


class TestLinkHealth(CycleCase):
	def test_how_many_ads_carry_a_creative(self):
		self.piece("P1", "RUN")
		self.ad("L1", "P1", TEST, [(date(2026, 11, 24), 100, 1)])
		self.ad("L2", "P1", TEST, [(date(2026, 10, 20), 100, 1)], studio_piece="")  # 36 days: unlinked
		self.ad("L3", "P1", TEST, [(date(2026, 11, 1), 300, 0)], studio_piece=None)  # unlinked, bigger spend
		self.ad("L4", "P1", TEST, [(date(2026, 8, 1), 500, 3)], studio_piece=None)  # older than 60 days: not counted
		self.ad("L5", "P1", TEST, [(date(2026, 11, 20), 0, 0)], studio_piece=None)  # no spend
		out = self.call(results.link_health)
		self.assertIsNotNone(out, self.site.error)
		assert_matches_shape(out, "results.link_health")
		self.assertEqual((out["ads_total"], out["ads_linked"]), (3, 1))
		self.assertEqual(out["unlinked"], ["ad-L3", "ad-L2"])  # the bigger spend first

	def test_nothing_ran(self):
		self.assertEqual(self.call(results.link_health), {"ads_total": 0, "ads_linked": 0, "unlinked": []})

	def test_a_window_can_be_asked_and_only_the_lead_and_founder_read_it(self):
		self.ad("L1", "", TEST, [(date(2026, 8, 1), 500, 3)], studio_piece=None)
		self.assertEqual(self.call(results.link_health, days=120)["ads_total"], 1)
		self.refused("VALIDATION", results.link_health, days=0)
		self.login("kareem")
		self.refused("NOT_PERMITTED", results.link_health)
		self.site.login("bot@jarz.test", [actor.SERVICE], "Live")
		self.assertIsNotNone(self.call(results.link_health))  # a read: the script user may


class TestWinning(CycleCase):
	def setUp(self):
		super().setUp()
		self.site.add("Studio Piece Flavour", parent="P-A", parenttype="Studio Piece", flavour="mango-cheesecake")
		self.site.add("Studio Piece Flavour", parent="P-B", parenttype="Studio Piece", flavour="mango-cheesecake")
		self.site.add("Studio Piece Flavour", parent="P-C", parenttype="Studio Piece", flavour="red-velvet-cheesecake")
		self.piece("P-A", "RUN", angle="The solo reward", hook="Sound first", persona="Self-treater", origin="remake")
		self.piece("P-B", "RUN", angle="The solo reward", hook="The number", persona="Household", fmt="reel", use="Feed + paid", origin="variation")
		self.piece("P-C", "RUN", angle="The last-minute host", hook="Sound first", persona="Household")
		self.piece("P-D", "RUN")  # no labels
		self.piece("P-OLD", "RUN", angle="The refusal")
		self.ad("A1", "P-A", TEST, [(date(2026, 11, 20), 700, 7), (date(2026, 11, 22), 350, 0)])  # 1,050 for 7: 150, a winner
		self.ad("B1", "P-B", TEST, [(date(2026, 11, 22), 900, 5)])  # 180
		self.ad("C1", "P-C", TEST, [(date(2026, 11, 22), 1000, 4), (date(2026, 11, 23), 500, 2)])  # 250
		self.ad("D1", "P-D", TEST, [(date(2026, 11, 22), 600, 0)])  # no purchase
		self.ad("OLD1", "P-OLD", TEST, [(date(2026, 8, 1), 800, 8)])  # outside 60 days

	def groups(self, by, **kw):
		out = self.call(results.winning, by=by, **kw)
		self.assertIsNotNone(out, self.site.error)
		assert_matches_shape(out, "results.winning")
		return {g["key"]: g for g in out["groups"]}, out

	def test_groups_by_angle_sorted_by_cost_per_purchase(self):
		g, out = self.groups("angle")
		self.assertEqual([x["key"] for x in out["groups"]], ["The solo reward", "The last-minute host", "none"])
		solo = g["The solo reward"]
		self.assertEqual((solo["pieces"], solo["spend"], solo["purchases"], solo["cost_per_purchase"]), (2, 1950, 12, 162))
		self.assertEqual(solo["winners"], 1)  # P-A: 7 at 150
		self.assertEqual([t["piece_id"] for t in solo["top_pieces"]], ["P-A", "P-B"])
		self.assertEqual([t["cost_per_purchase"] for t in solo["top_pieces"]], [150, 180])
		self.assertEqual(g["none"]["label"], "Not set")  # P-D has no angle; a group with no purchase sorts last
		self.assertEqual(g["none"]["top_pieces"], [])
		self.assertNotIn("The refusal", g)  # its spend is outside the window
		self.assertEqual((out["days"], out["by"], out["until"]), (60, "angle", "2026-11-25"))

	def test_hook_labels(self):
		g, _ = self.groups("hook")
		self.assertEqual(g["Sound first"]["pieces"], 2)
		self.assertEqual(g["The number"]["cost_per_purchase"], 180)

	def test_format_persona_flavour_and_origin(self):
		g, _ = self.groups("format")
		self.assertEqual(g["static"]["label"], "Statics")
		self.assertEqual(g["reel"]["pieces"], 1)
		g, _ = self.groups("persona")
		self.assertEqual(g["Household"]["pieces"], 2)
		g, _ = self.groups("flavour")
		self.assertEqual((g["mango-cheesecake"]["label"], g["mango-cheesecake"]["pieces"]), ("Mango Cheesecake", 2))
		self.assertEqual(g["red-velvet-cheesecake"]["pieces"], 1)
		g, out = self.groups("origin")
		self.assertEqual(set(g), {"remake", "variation", "new"})  # an older piece is new
		self.assertEqual(g["remake"]["label"], "Remakes")
		self.assertEqual(out["groups"][0]["key"], "remake")  # 150 beats 180 and 250 (new: C, D)

	def test_days_widen_the_window(self):
		g, out = self.groups("angle", days=90)
		self.assertNotIn("The refusal", g)  # 1 Aug is 116 days back
		self.refused("VALIDATION", results.winning, days=45, by="angle")
		self.refused("VALIDATION", results.winning, days=60, by="size")

	def test_the_default_is_60_days_by_angle(self):
		out = self.call(results.winning)
		self.assertEqual((out["days"], out["by"]), (60, "angle"))
		self.assertEqual(self.call(results.winning, days=30)["since"], "2026-10-26")

	def test_a_window_with_no_spend_is_an_empty_list(self):
		self.site.tables["Social Ad Daily"] = []
		self.assertEqual(self.call(results.winning, by="origin")["groups"], [])

	def test_the_lead_and_the_founder_read_it(self):
		self.login("kareem")
		self.refused("NOT_PERMITTED", results.winning)
		self.login("abdelrahman")
		self.assertIsNotNone(self.call(results.winning))


class TestVariationFrom(CycleCase):
	def setUp(self):
		super().setUp()
		self.site.add("Studio Piece Flavour", parent="P1", parenttype="Studio Piece", flavour="mango-cheesecake")
		self.piece("P1", "RUN", angle="The solo reward", hook="Sound first", persona="Self-treater", situation="One jar for me", layer="Hub", level=2)

	def make(self, **kw):
		out = self.call(pieces.variation_from, piece_id="P1", brief="Open on the spoon", request_id="v-" + str(len(self.site.rows("Studio Piece"))), **kw)
		self.assertIsNotNone(out, self.site.error)
		return out

	def test_an_idea_that_remembers_its_parent_and_copies_what_it_should(self):
		out = self.make()
		assert_matches_shape(out, "pieces.variation_from")
		self.assertEqual((out["stage"], out["origin"], out["parent_piece"]), ("Idea", "variation", "P1"))
		self.assertEqual((out["format"], out["use"], out["persona"], out["angle"], out["hook"]), ("static", "Feed + paid", "Self-treater", "The solo reward", "Sound first"))
		self.assertEqual([f["id"] for f in out["flavours"]], ["mango-cheesecake"])
		self.assertEqual(out["title"], "Piece P1 (variation)")
		self.assertIn("Open on the spoon", out["note"])
		self.assertIsNone(out["reference"])

	def test_the_parents_panel_lists_its_variations(self):
		child = self.make()
		self.assertEqual(self.get("P1")["variations"], [{"id": child["id"], "title": child["title"], "stage": "Idea", "format": "static"}])
		self.assertEqual(self.get(child["id"])["variations"], [])

	def test_a_use_can_be_given(self):
		out = self.make(use="Paid only")
		self.assertEqual(out["use"], "Paid only")

	def test_the_script_user_and_the_lead_make_one_a_creator_does_not(self):
		self.site.login("bot@jarz.test", [actor.SERVICE], "Live")
		self.assertIsNotNone(self.call(pieces.variation_from, piece_id="P1", brief="Another flavour", request_id="b1"), self.site.error)
		self.login("abdelrahman")
		self.assertIsNotNone(self.call(pieces.variation_from, piece_id="P1", brief="Another flavour", request_id="b2"), self.site.error)
		self.login("kareem")
		self.refused("NOT_PERMITTED", pieces.variation_from, piece_id="P1", brief="Another flavour", request_id="b3")

	def test_it_needs_a_brief_and_a_real_parent(self):
		self.refused("VALIDATION", pieces.variation_from, piece_id="P1", brief="  ", request_id="e1")
		self.refused("NOT_FOUND", pieces.variation_from, piece_id="P-NONE", brief="x", request_id="e2")
		self.refused("VALIDATION", pieces.variation_from, piece_id="P1", brief="x", use="Stories only", request_id="e3")

	def test_the_labels_are_kept_in_the_lists(self):
		self.assertIsNotNone(self.call(pieces.update, piece_id="P1", fields={"angle": "The refusal", "hook": "The reveal"}), self.site.error)
		self.assertEqual((self.row("P1")["angle"], self.row("P1")["hook"]), ("The refusal", "The reveal"))
		self.assertIsNone(self.call(pieces.update, piece_id="P1", fields={"hook": "A hook of my own"}))
		assert_error_envelope(self.site.error, "VALIDATION")
		self.assertEqual(self.row("P1")["hook"], "The reveal")


class TestRemake(CycleCase):
	WHY = "One jar centred on a bright counter, the price in the corner: it reads in half a second."

	def setUp(self):
		super().setUp()
		for name, brand, media in (
			("REF-1", "Crumbl", "static"), ("REF-2", "FIX Dessert", "reel"), ("REF-3", "Jarz (generated)", "static"),
			("REF-4", "Jarz (Flow-made reference)", "static"), ("REF-5", "jarz (own footage)", "reel"),
		):
			self.site.add("Studio Reference", name=name, reference_id=name, title=f"{brand} post", brand=brand, media_type=media,
				persona="household", situation="house", layer="hero")  # fmt: skip

	def remake(self, ref="REF-1", why=None, **kw):
		return self.call(references.remake, reference_id=ref, why_it_won=self.WHY if why is None else why, request_id=f"r-{ref}-{kw}", **kw)

	def test_an_idea_that_carries_its_reference_and_why_it_won(self):
		out = self.remake(brief="Use our Blueberry Cheesecake")
		self.assertIsNotNone(out, self.site.error)
		assert_matches_shape(out, "references.remake")
		self.assertEqual((out["stage"], out["origin"], out["reference"], out["why_it_won"]), ("Idea", "remake", "REF-1", self.WHY))
		self.assertEqual((out["format"], out["use"]), ("static", "Paid only"))  # the default use
		self.assertEqual((out["persona"], out["situation"], out["layer"]), ("Household", "Jars for the house", "Hero"))
		self.assertIn("Use our Blueberry Cheesecake", out["note"])
		self.assertEqual(self.get(out["id"])["why_it_won"], self.WHY)  # on the panel and in Review

	def test_a_reel_reaches_paid_through_feed(self):
		out = self.remake("REF-2")
		self.assertEqual((out["format"], out["use"]), ("reel", "Feed + paid"))
		self.assertIsNone(self.remake("REF-2", use="Paid only"))  # the content rule: Paid only is for a static or a carousel
		assert_error_envelope(self.site.error, "VALIDATION")

	def test_why_it_won_is_required_and_at_least_15_characters(self):
		for why in ("", "   ", "short", "x" * 14):
			self.assertIsNone(self.remake(why=why or " "), why)
			assert_error_envelope(self.site.error, "VALIDATION")
			self.assertEqual(self.site.error["error"]["field"], "why_it_won")
		self.assertIsNotNone(self.remake(why="x" * 15))

	def test_a_reference_that_is_one_of_our_remakes_is_refused(self):
		for ref in ("REF-3", "REF-4", "REF-5"):
			self.assertIsNone(self.remake(ref), ref)
			assert_error_envelope(self.site.error, "REMAKE_FROM_ORIGINAL")
			self.assertEqual((self.site.response["http_status_code"], self.site.error["error"]["field"]), (422, "reference_id"))
		self.assertEqual([r for r in self.site.rows("Studio Piece") if r.get("reference")], [])

	def test_an_unknown_reference(self):
		self.refused("NOT_FOUND", references.remake, reference_id="REF-NONE", why_it_won=self.WHY, request_id="n1")
		self.refused("VALIDATION", references.remake, reference_id="", why_it_won=self.WHY, request_id="n2")

	def test_the_script_user_and_the_lead_remake_a_creator_does_not(self):
		self.site.login("bot@jarz.test", [actor.SERVICE], "Live")
		self.assertIsNotNone(self.remake("REF-1"), self.site.error)
		self.login("abdelrahman")
		self.assertIsNotNone(self.remake("REF-1", brief="again"), self.site.error)
		self.login("kareem")
		self.refused("NOT_PERMITTED", references.remake, reference_id="REF-1", why_it_won=self.WHY, request_id="c1")

	def test_a_remake_can_be_remade_into_a_variation_but_still_starts_from_the_original(self):
		made = self.remake("REF-1")
		var = self.call(pieces.variation_from, piece_id=made["id"], brief="Another flavour", request_id="x1")
		self.assertEqual((var["origin"], var["parent_piece"], var["reference"]), ("variation", made["id"], None))


class TestLayering(unittest.TestCase):
	def test_the_new_endpoints_exist_with_the_roles_of_the_contract(self):
		from jarz_social.api.studio import paid as p
		from jarz_social.api.studio import pieces as pc
		from jarz_social.api.studio import references as rf
		from jarz_social.api.studio import results as rs

		self.assertEqual(sorted(p.creative_decide.studio_roles), sorted(["Studio Founder", "Studio Marketing Lead"]))
		self.assertTrue(p.creative_decide.studio_write)
		for fn in (pc.variation_from, rf.remake):
			self.assertTrue(fn.studio_write)
			self.assertEqual(sorted(fn.studio_roles), sorted(["Studio Founder", "Studio Marketing Lead", actor.SERVICE]))
		for fn in (rs.link_health, rs.winning):
			self.assertFalse(fn.studio_write)
			self.assertIn("Studio Marketing Lead", fn.studio_roles)
			self.assertNotIn("Studio Creator", fn.studio_roles)

	def test_the_paid_view_class_still_groups_the_old_way(self):
		self.assertEqual(paid_view_service.classify(week_spend=0, period_spend=0, verdict="RUN", stage="Approved", paid_use=True), "ready")
		for decision in ("refused", "edit_asked"):
			self.assertIsNone(
				paid_view_service.classify(week_spend=0, period_spend=0, verdict="RUN", stage="Approved", paid_use=True, ad_decision=decision)
			)
			self.assertIsNone(
				paid_view_service.classify(week_spend=0, period_spend=0, verdict="FIX", stage="To edit", paid_use=True, ad_decision=decision)
			)
			self.assertEqual(  # a creative that ran stays listed as ran
				paid_view_service.classify(week_spend=0, period_spend=5, verdict="RUN", stage="Approved", paid_use=True, ad_decision=decision), "ran_before"
			)
		self.assertEqual(paid_view_service.classify(week_spend=0, period_spend=0, verdict="RUN", stage="Approved", paid_use=True, ad_decision="taken"), "ready")


if __name__ == "__main__":  # pragma: no cover
	unittest.main()
