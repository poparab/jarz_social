"""paid.* endpoints (API_CONTRACT 3.12): overview, round_get, round_set, ad_set_state, queue_add, queue_remove,
queue_reorder."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime

import frappe

from jarz_social.api.studio import paid as api
from jarz_social.tests.studio._paid_world import PaidCase
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape, load_fixture


class TestFixtures(unittest.TestCase):
	def test_the_seven_vendored_fixtures_match_their_shapes(self):
		for fn in ("overview", "round_get", "round_set", "ad_set_state", "queue_add", "queue_remove", "queue_reorder"):
			assert_matches_shape(load_fixture(f"paid.{fn}"), f"paid.{fn}")


# ===================================================================================== round_get
class TestRoundGet(PaidCase):
	def setUp(self):
		super().setUp()
		self.ad("AD-00013", adset="TEST_R2b-reels", social_ad="S13", meta_ad_id="S13", state_set_at=None)
		self.ad("AD-00011", state="In scale", social_ad="S11", cbo_on=date(2026, 11, 12), state_set_at=datetime(2026, 11, 12, 10))
		self.ad("AD-00020", state=None)
		for d, sp, p in ((date(2026, 11, 18), 400, 2), (date(2026, 11, 21), 400, 3), (date(2026, 11, 25), 210, 1), (date(2026, 11, 26), 999, 9)):
			self.daily("S13", d, sp, p, impressions=10000, reach=8000, clicks=210, plays=1950)
		self.daily("S11", date(2026, 11, 20), 900, 6)
		self.daily("S11", date(2026, 11, 11), 5000, 50)  # before the 14-day window

	def test_matches_the_contract_and_adds_up_the_numbers(self):
		out = self.call(api.round_get, round_code="R2b")
		assert_matches_shape(out, "paid.round_get")
		self.assertEqual((out["code"], out["d4_date"], out["d7_date"]), ("R2b", "2026-11-21", "2026-11-25"))
		self.assertEqual(out["assignee"], {"key": "abdelrahman", "full_name": "Abdelrahman"})
		ad = next(a for a in out["ads"] if a["id"] == "AD-00013")
		self.assertEqual(
			ad["numbers"],
			{"window_start": "2026-11-18", "window_end": "2026-11-25", "spend": 1010, "impressions": 30000, "reach": 24000,
			 "purchases": 6, "purchase_value": 1800, "cpa": 168, "ctr": 2.1, "frequency": 1.25, "hold3": 19.5},
		)  # fmt: skip
		self.assertEqual(ad["windows"], {"d4": "2026-11-21", "d7": "2026-11-25"})
		self.assertEqual((ad["read_due"], ad["social_ad_id"], ad["actions"]), ("d7", "S13", []))  # the founder reads: no actions (1.8)
		self.assertTrue(ad["hint"]["text"].startswith("AGAIN:"))
		self.assertEqual(ad["hint"]["level"], "warn")

	def test_a_scale_ad_reads_14_days_and_has_no_hint_unless_retire(self):
		ad = next(a for a in self.call(api.round_get, round_code="R2b")["ads"] if a["id"] == "AD-00011")
		self.assertEqual((ad["numbers"]["window_start"], ad["numbers"]["spend"]), ("2026-11-12", 900))
		self.assertEqual((ad["hint"], ad["read_due"], ad["cbo_on"]), (None, None, "2026-11-12"))

	def test_state_counts_and_an_ad_without_numbers(self):
		out = self.call(api.round_get, round_code="R2b")
		self.assertEqual(out["state_counts"], {"Testing": 1, "In scale": 1, "Not set": 1})
		bare = next(a for a in out["ads"] if a["id"] == "AD-00020")
		self.assertEqual((bare["state"], bare["state_label"], bare["numbers"], bare["hint"]), (None, "Not set", None, None))
		self.assertEqual(bare["read_due"], "d7")

	def test_an_ad_with_a_version_carries_piece_and_version(self):
		v = self.piece_version(1)
		self.ad("AD-V", version=v, piece="PC-90001")
		out = self.call(api.round_get, round_code="R2b")
		assert_matches_shape(out, "paid.round_get")
		ad = next(a for a in out["ads"] if a["id"] == "AD-V")
		self.assertEqual((ad["piece"]["id"], ad["version"]["id"]), ("PC-90001", v))

	def test_the_lead_acts_the_founder_reads_and_others_are_refused(self):
		self.login("ali")
		out = self.call(api.round_get, round_code="R2b")
		self.assertEqual(out["actions"], ["edit"])
		self.assertTrue(all(a["actions"] == ["set_state"] for a in out["ads"]))
		self.login("abdelrahman")
		out = self.call(api.round_get, round_code="R2b")
		self.assertEqual(out["actions"], [])
		self.assertTrue(all(a["actions"] == [] for a in out["ads"]))
		self.login("kareem")
		self.refused("NOT_PERMITTED", api.round_get, round_code="R2b")

	def test_not_found(self):
		self.refused("NOT_FOUND", api.round_get, round_code="R99")
		self.refused("NOT_FOUND", api.round_get, round_code="")

	def test_a_missing_rule_is_not_hidden(self):
		self.site.tables["Studio Rule"] = [r for r in self.site.rows("Studio Rule") if r["name"] != "winner_max_cpp"]
		self.assertIsNone(self.call(api.round_get, round_code="R2b"))
		self.assertIsNotNone(self.site.error)


class TestRuleValuesOnTheReadDate(PaidCase):
	def test_a_dated_rule_value_changes_the_call(self):
		self.ad("AD-1", social_ad="S1")
		self.daily("S1", date(2026, 11, 20), 1000, 7)
		self.daily("S1", date(2026, 11, 21), 100, 0)  # 1,100 for 7 purchases = 157
		out = self.call(api.round_get, round_code="R2b")
		self.assertTrue(out["ads"][0]["hint"]["text"].startswith("AGAIN:"))  # winner_max_cpp is 150
		self.site.add("Studio Rule Value", parent="winner_max_cpp", parenttype="Studio Rule", idx=1,
			valid_from=date(2026, 11, 24), value=160, note=None, archived=0)  # fmt: skip
		frappe.local.studio_rule_cache = {}
		out = self.call(api.round_get, round_code="R2b")
		self.assertTrue(out["ads"][0]["hint"]["text"].startswith("WIN:"))

	def test_the_d7_offset_is_the_rule_on_the_launch_date(self):
		self.site.add("Studio Rule Value", parent="read_d7_offset", parenttype="Studio Rule", idx=1,
			valid_from=date(2026, 11, 1), value=8, note=None, archived=0)  # fmt: skip
		self.assertEqual(self.call(api.round_get, round_code="R2b")["d7_date"], "2026-11-26")


# ===================================================================================== round_set
class TestRoundSet(PaidCase):
	def set(self, **kw):
		args = {"round_code": "R5", "launch_date": "2026-12-05", "request_id": "rs-1"}
		args.update(kw)
		return self.call(api.round_set, **args)

	def test_creates_a_round(self):
		out = self.set(title="Round 5", note="Hero window")
		assert_matches_shape(out, "paid.round_set")
		self.assertEqual((out["code"], out["launch_date"], out["d4_date"], out["d7_date"]), ("R5", "2026-12-05", "2026-12-08", "2026-12-12"))
		self.assertEqual((out["title"], out["note"], out["ads"], out["actions"]), ("Round 5", "Hero window", [], []))

	def test_moves_a_round_and_keeps_what_was_not_sent(self):
		out = self.set(round_code="R3", launch_date="2026-11-22")
		self.assertEqual((out["launch_date"], out["title"], out["d7_date"]), ("2026-11-22", "Test round R3", "2026-11-29"))
		out = self.set(round_code="R3", launch_date="2026-11-22", title="", request_id="rs-2")
		self.assertIsNone(out["title"])  # sent blank clears

	def test_validation(self):
		self.refused("VALIDATION", api.round_set, round_code="", launch_date="2026-12-05", request_id="a")
		self.assertEqual(self.site.error["error"]["field"], "round_code")
		self.refused("VALIDATION", api.round_set, round_code="R 5!", launch_date="2026-12-05", request_id="b")
		self.refused("VALIDATION", api.round_set, round_code="R5", request_id="c")
		self.assertEqual(self.site.error["error"]["field"], "launch_date")

	def test_replay_changes_nothing_and_a_reused_key_with_other_values_is_refused(self):
		first = self.set()
		self.assertEqual(self.set(), first)
		self.assertEqual(len([r for r in self.site.rows("Studio Round") if r["name"] == "R5"]), 1)
		self.refused("VALIDATION", api.round_set, round_code="R5", launch_date="2026-12-06", request_id="rs-1")
		self.assertEqual(self.site.error["error"]["field"], "request_id")

	def test_the_lead_runs_the_rounds_too(self):  # contract 1.8: paid action is the lead's (and still the founder's)
		self.login("ali")
		out = self.set(round_code="R5", launch_date="2026-12-05", request_id="lead-1")
		self.assertEqual(out["launch_date"], "2026-12-05")

	def test_roles_and_shadow(self):
		self.login("kareem")
		self.refused("NOT_PERMITTED", api.round_set, round_code="R5", launch_date="2026-12-05", request_id="x")
		self.login("abdelrahman", "Shadow")
		self.refused("SHADOW_MODE", api.round_set, round_code="R5", launch_date="2026-12-05", request_id="y")
		self.assertIsNone(self.site.row("Studio Round", "R5"))


# ===================================================================================== ad_set_state
class TestAdSetState(PaidCase):
	def setUp(self):
		super().setUp()
		self.ad("AD-00013", state=None, social_ad="S13")
		self.q1 = self.queued(1, 1)
		self.q2 = self.queued(2, 2)
		self.n = 0

	def set(self, ad_id="AD-00013", **kw):
		self.n += 1
		return self.call(api.ad_set_state, **{"ad_id": ad_id, "request_id": f"as-{self.n}", **kw})

	def test_sets_a_state_and_stamps_it(self):
		out = self.set(state="Testing", note="Day-4 look done")
		assert_matches_shape(out, "paid.ad_set_state")
		self.assertEqual((out["state"], out["state_label"], out["note"]), ("Testing", "Testing", "Day-4 look done"))
		self.assertEqual(out["state_set_at"][:10], "2026-11-25")
		self.assertIsNone(out["cbo_on"])

	def test_winner_stamps_cbo_on_and_an_empty_state_clears(self):
		self.assertEqual(self.set(state="Winner")["cbo_on"], "2026-11-25")
		self.assertEqual(self.set(state="In scale")["cbo_on"], "2026-11-25")
		out = self.set(state="")
		self.assertEqual((out["state"], out["state_label"]), (None, "Not set"))

	def test_a_queued_ad_enters_a_round_and_the_queue_closes_up(self):
		out = self.set(self.q1, round_code="R4", state="Testing")
		assert_matches_shape(out, "paid.ad_set_state")
		self.assertEqual((out["round_code"], out["state"], out["queue_rank"]), ("R4", "Testing", None))
		self.assertEqual(self.site.row("Studio Ad", self.q2)["queue_rank"], 1)

	def test_a_round_alone_moves_a_queued_ad_in_with_the_reads_still_due(self):
		out = self.set(self.q1, round_code="R4")
		self.assertEqual((out["round_code"], out["state"], out["state_set_at"], out["actions"]), ("R4", None, None, []))

	def test_a_queued_ad_needs_a_round_to_leave(self):
		self.refused("VALIDATION", api.ad_set_state, ad_id=self.q1, state="Testing", request_id="n1")
		self.assertEqual(self.site.error["error"]["field"], "round_code")
		self.refused("VALIDATION", api.ad_set_state, ad_id=self.q1, state="", request_id="n2")

	def test_a_state_needs_a_round(self):
		self.ad("AD-NR", state=None, round_=None)
		self.refused("VALIDATION", api.ad_set_state, ad_id="AD-NR", state="Testing", request_id="n3")
		self.assertEqual(self.site.error["error"]["field"], "round_code")

	def test_validation_of_state_and_round(self):
		self.refused("VALIDATION", api.ad_set_state, ad_id="AD-00013", state="Queued", request_id="v1")
		self.assertEqual(self.site.error["error"]["field"], "state")
		self.refused("VALIDATION", api.ad_set_state, ad_id="AD-00013", state="Great", request_id="v2")
		self.refused("VALIDATION", api.ad_set_state, ad_id=self.q1, round_code="R99", state="Testing", request_id="v3")
		self.assertEqual(self.site.error["error"]["field"], "round_code")

	def test_one_running_ad_per_version(self):
		v = self.piece_version(7)
		self.ad("AD-X1", state="Testing", version=v)
		self.ad("AD-X2", state=None, version=v)
		self.refused("VALIDATION", api.ad_set_state, ad_id="AD-X2", state="Testing", request_id="v4")
		self.assertEqual(self.site.error["error"]["field"], "state")

	def test_not_found_including_archived(self):
		self.refused("NOT_FOUND", api.ad_set_state, ad_id="AD-404", state="Off", request_id="f1")
		self.ad("AD-OLD", archived=1)
		self.refused("NOT_FOUND", api.ad_set_state, ad_id="AD-OLD", state="Off", request_id="f2")

	def test_stale_returns_the_fresh_ad(self):
		self.refused("STALE", api.ad_set_state, ad_id="AD-00013", state="Testing", base_modified="2026-11-24T07:00:00+02:00", request_id="s1")
		cur = self.site.error["error"]["current"]
		assert_matches_shape(cur, "Ad")
		self.assertEqual(cur["id"], "AD-00013")
		out = self.set(state="Testing", base_modified="2026-11-24T08:00:00+02:00")
		self.assertEqual(out["state"], "Testing")

	def test_replay_roles_and_shadow(self):
		a = self.call(api.ad_set_state, ad_id="AD-00013", state="Testing", request_id="same")
		self.assertEqual(self.call(api.ad_set_state, ad_id="AD-00013", state="Testing", request_id="same"), a)
		self.refused("VALIDATION", api.ad_set_state, ad_id="AD-00013", state="Off", request_id="same")
		self.login("kareem")
		self.refused("NOT_PERMITTED", api.ad_set_state, ad_id="AD-00013", state="Off", request_id="r2")
		self.login("abdelrahman", "Shadow")
		self.refused("SHADOW_MODE", api.ad_set_state, ad_id="AD-00013", state="Off", request_id="r3")
		self.assertEqual(self.site.row("Studio Ad", "AD-00013")["state"], "Testing")


# ===================================================================================== the queue
class TestQueue(PaidCase):
	def add(self, version_id, **kw):
		return self.call(api.queue_add, version_id=version_id, request_id=f"q-{version_id}", **kw)

	def test_add_puts_a_ready_version_last_in_rank(self):
		first, second = self.piece_version(1), self.piece_version(2)
		assert_matches_shape(self.add(first, note="Hero window ends Friday"), "paid.queue_add")
		out = self.add(second)
		assert_matches_shape(out, "paid.queue_add")
		self.assertEqual([i["queue_rank"] for i in out["items"]], [1, 2])
		item = out["items"][0]
		self.assertEqual((item["version"]["id"], item["piece"]["id"], item["queue_note"], item["ready_for_ads"]), (first, "PC-90001", "Hero window ends Friday", True))
		self.assertEqual(item["queued_by"], {"key": "abdelrahman", "full_name": "Abdelrahman"})
		self.assertEqual(item["actions"], [])  # the founder reads the queue; the lead moves it (1.8)
		ad = self.site.rows("Studio Ad")[0]
		self.assertEqual((ad["state"], ad["version"], ad["piece"], ad.get("round")), ("Queued", first, "PC-90001", None))

	def test_a_version_not_ready_for_ads_is_refused_with_the_reason(self):
		v = self.piece_version(3, ready=0)
		self.refused("VALIDATION", api.queue_add, version_id=v, request_id="n1")
		err = self.site.error["error"]
		self.assertEqual(err["field"], "version_id")
		self.assertIn("RUN", err["message"])  # the stub world has no final verdict for it
		self.assertEqual(self.site.rows("Studio Ad"), [])
		reel = self.piece_version(4, ready=0, kind="video")
		self.refused("VALIDATION", api.queue_add, version_id=reel, request_id="n2")
		self.assertIn("static", self.site.error["error"]["message"])

	def test_already_queued_or_running(self):
		v = self.piece_version(1)
		self.add(v)
		self.assertIsNone(self.call(api.queue_add, version_id=v, request_id="again"))
		assert_error_envelope(self.site.error, "ALREADY_DONE")
		cur = self.site.error["error"]["current"]
		assert_matches_shape(cur, "PaidQueue")
		self.assertEqual(len(cur["items"]), 1)
		w = self.piece_version(2)
		self.ad("AD-RUN", state="Testing", version=w)
		self.refused("ALREADY_DONE", api.queue_add, version_id=w, request_id="again2")
		off = self.piece_version(5)
		self.ad("AD-OFF", state="Off", version=off)
		self.assertEqual(len(self.add(off)["items"]), 2)  # an Off ad does not block

	def test_not_found_and_blank(self):
		self.refused("NOT_FOUND", api.queue_add, version_id="PC-1-v9", request_id="a")
		self.refused("VALIDATION", api.queue_add, version_id="", request_id="b")
		self.assertEqual(self.site.error["error"]["field"], "version_id")

	def test_replay_adds_one_ad(self):
		v = self.piece_version(1)
		self.assertEqual(self.add(v), self.add(v))
		self.assertEqual(len(self.site.rows("Studio Ad")), 1)

	def test_roles_and_shadow(self):
		v = self.piece_version(1)
		self.login("kareem")
		self.refused("NOT_PERMITTED", api.queue_add, version_id=v, request_id="r1")
		self.login("abdelrahman", "Shadow")
		self.refused("SHADOW_MODE", api.queue_add, version_id=v, request_id="r2")
		self.assertEqual(self.site.rows("Studio Ad"), [])

	def test_remove_closes_up_ranks(self):
		a, b, c = self.queued(1, 1), self.queued(2, 2), self.queued(3, 3)
		out = self.call(api.queue_remove, ad_id=b, request_id="rm1")
		assert_matches_shape(out, "paid.queue_remove")
		self.assertEqual([(i["ad_id"], i["queue_rank"]) for i in out["items"]], [(a, 1), (c, 2)])
		self.assertIsNone(self.site.row("Studio Ad", b))

	def test_remove_errors(self):
		self.refused("NOT_FOUND", api.queue_remove, ad_id="AD-404", request_id="rm2")
		self.ad("AD-RUN", state="Testing")
		self.refused("ALREADY_DONE", api.queue_remove, ad_id="AD-RUN", request_id="rm3")
		self.assertIsNotNone(self.site.row("Studio Ad", "AD-RUN"))

	def test_remove_replay_roles_shadow(self):
		a = self.queued(1, 1)
		first = self.call(api.queue_remove, ad_id=a, request_id="rm4")
		self.assertEqual(self.call(api.queue_remove, ad_id=a, request_id="rm4"), first)
		b = self.queued(2, 1)
		self.login("kareem")
		self.refused("NOT_PERMITTED", api.queue_remove, ad_id=b, request_id="rm5")
		self.login("abdelrahman", "Shadow")
		self.refused("SHADOW_MODE", api.queue_remove, ad_id=b, request_id="rm6")
		self.assertIsNotNone(self.site.row("Studio Ad", b))

	def test_reorder(self):
		a, b, c = self.queued(1, 1), self.queued(2, 2), self.queued(3, 3)
		out = self.call(api.queue_reorder, ad_ids=json.dumps([c, a, b]), request_id="ro1")
		assert_matches_shape(out, "paid.queue_reorder")
		self.assertEqual([(i["ad_id"], i["queue_rank"]) for i in out["items"]], [(c, 1), (a, 2), (b, 3)])

	def test_reorder_must_hold_exactly_the_queued_ads(self):
		a, b = self.queued(1, 1), self.queued(2, 2)
		self.ad("AD-RUN", state="Testing")
		for i, ids in enumerate(([a], [a, b, "AD-RUN"], [a, a, b], [a, b, "AD-404"], [])):
			self.refused("VALIDATION", api.queue_reorder, ad_ids=json.dumps(ids), request_id=f"x{i}")
			self.assertEqual(self.site.error["error"]["field"], "ad_ids")
		self.refused("VALIDATION", api.queue_reorder, ad_ids=json.dumps({"a": 1}), request_id="bad")
		self.assertEqual(self.site.row("Studio Ad", a)["queue_rank"], 1)

	def test_reorder_replay_roles_shadow(self):
		a, b = self.queued(1, 1), self.queued(2, 2)
		first = self.call(api.queue_reorder, ad_ids=[b, a], request_id="ro2")
		self.assertEqual(self.call(api.queue_reorder, ad_ids=[b, a], request_id="ro2"), first)
		self.login("kareem")
		self.refused("NOT_PERMITTED", api.queue_reorder, ad_ids=[a, b], request_id="ro3")
		self.login("abdelrahman", "Shadow")
		self.refused("SHADOW_MODE", api.queue_reorder, ad_ids=[a, b], request_id="ro4")


# ===================================================================================== overview
class TestOverview(PaidCase):
	def setUp(self):
		super().setUp()
		self.ad("AD-00013", social_ad="S13", ad_name="reel-p18-v7")  # R2b, Testing, d7 is today
		self.daily("S13", date(2026, 11, 18), 500, 3)
		self.daily("S13", date(2026, 11, 22), 510, 3)
		self.ad("AD-RET", social_ad="S14", ad_name="reel-old", state="In scale")
		self.daily("S14", date(2026, 11, 20), 2000, 5)  # 400 a purchase over 2,000: retire
		self.queued(1, 1, queue_note="Hero window ends Friday")
		sig = dict(section="paid", src="jobs-checks", ids_json="[]", owner_name="Abdelrahman")
		self.site.add("Studio Signal", name="2026-11-25:paid:jobs-checks:gate1", signal_date=date(2026, 11, 25), signal_key="gate1",
			level="stop", text="Gate 1: only 71% of orders are tagged by source.", resolved=0, **sig)  # fmt: skip
		self.site.add("Studio Signal", name="sig-info", signal_date=date(2026, 11, 25), signal_key="k", level="info", text="Fine", resolved=0, **sig)  # fmt: skip
		self.site.add("Studio Signal", name="sig-done", signal_date=date(2026, 11, 24), signal_key="k2", level="stop", text="Old", resolved=1, **sig)  # fmt: skip
		self.site.add("Social Ad Daily", social_ad="S0", date=date(2026, 11, 25), spend=0, modified=datetime(2026, 11, 25, 23))

	def test_matches_the_contract(self):
		out = self.call(api.overview)
		assert_matches_shape(out, "paid.overview")
		self.assertEqual(out["as_of"], "2026-11-25T23:00:00+02:00")
		self.assertEqual([(r["code"], r["n_ads"]) for r in out["rounds"]], [("R2b", 2), ("R3", 0), ("R4", 0)])
		self.assertEqual([i["ad_id"] for i in out["queue"]], ["AD-Q1"])
		self.assertEqual([s["id"] for s in out["stop_signs"]], ["2026-11-25:paid:jobs-checks:gate1"])
		self.assertEqual(out["stop_signs"][0]["actions"], ["resolve"])

	def test_due_lists_the_read_the_retire_and_the_launch(self):
		due = {(d["kind"], d["ad_id"] or d["round_code"]): d for d in self.call(api.overview)["due"]}
		read = due[("read_d7", "AD-00013")]
		self.assertEqual((read["due_date"], read["level"], read["route"]), ("2026-11-25", "warn", "/paid?round=R2b"))
		self.assertIn("day 7 is today", read["why"])
		retire = due[("retire", "AD-RET")]
		self.assertEqual(retire["level"], "stop")
		self.assertTrue(retire["why"].startswith("RETIRE:"))
		launch = due[("round_launch", "R4")]
		self.assertEqual((launch["title"], launch["due_date"], launch["level"]), ("Round R4 launches Saturday", "2026-11-28", "info"))
		self.assertIn("1 ad in the queue, 1 ready for ads", launch["why"])
		self.assertNotIn(("round_launch", "R3"), due)  # launched on the 21st
		self.assertNotIn(("read_d7", "AD-RET"), due)

	def test_the_lead_has_the_actions_and_the_founder_sees_the_same_without(self):
		self.login("ali")
		out = self.call(api.overview)
		assert_matches_shape(out, "paid.overview")
		self.assertEqual(out["queue"][0]["actions"], ["remove", "move"])
		self.assertEqual(out["stop_signs"][0]["actions"], ["resolve"])
		self.login("abdelrahman")
		out = self.call(api.overview)
		self.assertEqual(out["queue"][0]["actions"], [])
		self.assertEqual(out["stop_signs"][0]["actions"], ["resolve"])  # a data-check signal, not a paid-job one

	def test_others_are_refused_and_an_empty_site_works(self):
		self.login("kareem")
		self.refused("NOT_PERMITTED", api.overview)
		self.login("abdelrahman")
		for t in ("Studio Ad", "Studio Round", "Studio Signal", "Social Ad Daily"):
			self.site.tables[t] = []
		out = self.call(api.overview)
		assert_matches_shape(out, "paid.overview")
		self.assertEqual((out["rounds"], out["due"], out["queue"], out["stop_signs"]), ([], [], [], []))


if __name__ == "__main__":
	unittest.main()
