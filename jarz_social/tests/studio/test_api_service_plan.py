"""``service.report_add``, ``decision_ask``, ``ad_plan_set``, ``rule_set``, ``shoot_upsert`` and ``task_create``."""

from __future__ import annotations

import json
import unittest
from datetime import date
from unittest import mock

from jarz_social.api.studio import service
from jarz_social.services.studio import decisions
from jarz_social.services.studio import rules as rule_service
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import assert_matches_shape

OPTIONS = [
	{"label": "Hold WIN at 3,000 a day", "pros": "No new risk.", "cons": "Winners stay capped.", "main_risk": "Miss December.", "when_right": "Gates fail.", "recommended": True, "raised_by_view": "both"},
	{"label": "Step to 3,750 a day", "pros": "More volume.", "cons": "Gates 1 and 5 not held.", "raised_by_view": "claude"},
]  # fmt: skip


class TestDecisionAsk(ServiceBase):
	def setUp(self):
		super().setUp()
		p = mock.patch.object(decisions, "on_created", return_value=[])
		self.created_hook = p.start()
		self.addCleanup(p.stop)

	def ask(self, **kw):
		base = {"dedupe_key": "win-step-nov", "question": "Raise the WIN budget step?", "context": "Two ads under 185.", "options": OPTIONS}
		base.update(kw)
		return self.call(service.decision_ask, **base)

	def test_asks_an_open_decision_and_tells_the_founder_once(self):
		out = self.ask()
		assert_matches_shape(out, "service.decision_ask")
		self.assertTrue(out["created"])
		d = out["decision"]
		self.assertEqual((d["status"], d["raised_by"], d["recommended_index"], d["actions"]), ("Open", "claude", 1, []))
		self.assertEqual([o["label"] for o in d["options"]], [o["label"] for o in OPTIONS])
		self.assertEqual(self.created_hook.call_count, 1)
		self.assertEqual(self.created_hook.call_args.args[0].get("name"), d["id"])

	def test_the_same_dedupe_key_returns_that_decision_and_tells_nobody(self):
		first = self.ask()
		again = self.ask(question="Reworded?", options=OPTIONS[::-1])
		assert_matches_shape(again, "service.decision_ask")
		self.assertFalse(again["created"])
		self.assertEqual(again["decision"]["id"], first["decision"]["id"])
		self.assertEqual(again["decision"]["question"], "Raise the WIN budget step?")
		self.assertEqual(len(self.site.rows("Studio Decision")), 1)
		self.assertEqual(self.created_hook.call_count, 1)

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"dedupe_key": "k", "question": "Q?", "options": OPTIONS, "request_id": "once"}
		first = service.decision_ask(**kw)
		self.assertEqual(service.decision_ask(**kw), first)
		self.assertEqual(self.created_hook.call_count, 1)

	def test_claude_cannot_answer_through_this_call(self):
		out = self.ask(dedupe_key="a")
		row = self.site.row("Studio Decision", out["decision"]["id"])
		self.assertEqual(row["status"], "Open")
		self.assertIsNone(row.get("picked_idx"))
		self.site.response.clear()
		self.assertIsNone(self.ask(dedupe_key="b", options=[{**OPTIONS[0], "picked": True}, OPTIONS[1]]))
		self.assertFails("VALIDATION", 422, "options")

	def test_refusals(self):
		cases = (
			({"options": OPTIONS[:1]}, "options"),
			({"options": OPTIONS * 3}, "options"),
			({"options": [OPTIONS[0], {**OPTIONS[1], "recommended": True}]}, "options"),
			({"options": [OPTIONS[0], {"pros": "no label"}]}, "options"),
			({"options": [OPTIONS[0], {**OPTIONS[1], "raised_by_view": "gpt"}]}, "options"),
			({"options": "none"}, "options"),
			({"dedupe_key": " "}, "dedupe_key"),
			({"question": None}, "question"),
			({"report_id": "REP-404"}, "report_id"),
		)
		for kw, field in cases:
			with self.subTest(kw=list(kw)):
				self.site.response.clear()
				self.assertIsNone(self.ask(**kw))
				self.assertFails("VALIDATION", 422, field)
		self.assertEqual(self.site.rows("Studio Decision"), [])


class TestReportAdd(ServiceBase):
	def setUp(self):
		super().setUp()
		p = mock.patch.object(decisions, "on_created", return_value=[])
		self.created_hook = p.start()
		self.addCleanup(p.stop)

	def add(self, **kw):
		base = {"title": "Ads read, Wed 25 Nov", "kind": "Ads read", "report_date": date(2026, 11, 25), "summary": "Two ads under 185.",
			"url": "https://claude.example.test/artifact/abc", "data": {"win_rate": 0.4},
			"decisions": [{"dedupe_key": "q1", "question": "Hold WIN?", "options": OPTIONS}, {"dedupe_key": "q2", "question": "Retire E08?", "options": OPTIONS}]}  # fmt: skip
		base.update(kw)
		return self.call(service.report_add, **base)

	def test_writes_the_report_and_the_questions_it_raises_together(self):
		out = self.add()
		assert_matches_shape(out, "service.report_add")
		self.assertEqual(out["kind"], "Ads read")
		self.assertEqual(self.site.row("Studio Report", out["id"])["created_by"], "claude")
		self.assertEqual(sorted(d["question"] for d in out["decisions"]), ["Hold WIN?", "Retire E08?"])
		rows = self.site.rows("Studio Decision")
		self.assertEqual({r["report"] for r in rows}, {out["id"]})
		self.assertEqual(json.loads(self.site.row("Studio Report", out["id"])["data_json"]), {"win_rate": 0.4})
		self.assertEqual(self.created_hook.call_count, 2)

	def test_the_same_report_again_returns_it_and_asks_nothing_twice(self):
		first = self.add()
		self.created_hook.reset_mock()
		again = self.add(title="Ads read, Wed 25 Nov (rerun)")
		self.assertEqual(again["id"], first["id"])
		self.assertEqual(len(self.site.rows("Studio Report")), 1)
		self.assertEqual(len(self.site.rows("Studio Decision")), 2)
		self.assertEqual(self.created_hook.call_count, 0)

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"title": "T", "kind": "Plan", "report_date": date(2026, 11, 25), "url": "https://claude.example.test/a", "request_id": "once"}
		self.assertEqual(service.report_add(**kw), service.report_add(**kw))
		self.assertEqual(len(self.site.rows("Studio Report")), 1)

	def test_a_report_with_no_questions(self):
		out = self.add(decisions=None)
		self.assertEqual(out["decisions"], [])

	def test_refusals_write_nothing(self):
		cases = (
			({"url": "http://insecure.example.test/a"}, "url"),
			({"url": None}, "url"),
			({"kind": "Gossip"}, "kind"),
			({"title": " "}, "title"),
			({"report_date": None}, "report_date"),
			({"data": "text"}, "data"),
			({"decisions": [{"dedupe_key": "q1", "question": "x", "options": OPTIONS[:1]}]}, "options"),
		)
		for kw, field in cases:
			with self.subTest(kw=list(kw)):
				self.site.response.clear()
				self.assertIsNone(self.add(**kw))
				self.assertFails("VALIDATION", 422, field)
		self.assertEqual(self.site.rows("Studio Report"), [])
		self.assertEqual(self.site.rows("Studio Decision"), [])


class TestAdPlanSet(ServiceBase):
	def setUp(self):
		super().setUp()
		self.site.add("Studio Round", name="R4", round_code="R4", launch_date=date(2026, 11, 28), archived=0)

	def plan(self, **kw):
		base = {"ad_name": "reel-p21-v2", "piece_id": "PC-00188", "version_id": "PC-00188-v1", "round_code": "R4", "adset": "TEST_R2b-reels",
			"headline_ar": "مانجا ولا فستق؟", "headline_en": "Mango or Pistachio?", "primary_text": "اختاري واحد."}  # fmt: skip
		base.update(kw)
		return self.call(service.ad_plan_set, **base)

	def test_writes_the_plan_side_and_no_state(self):
		out = self.plan()
		assert_matches_shape(out, "service.ad_plan_set")
		self.assertEqual((out["name"], out["round_code"], out["state"], out["state_label"], out["actions"]), ("reel-p21-v2", "R4", None, "Not set", []))
		self.assertEqual(out["windows"], {"d4": "2026-12-01", "d7": "2026-12-05"})
		self.assertIsNone(out["numbers"])
		self.assertEqual(out["piece"]["id"], "PC-00188")
		self.assertEqual(out["version"]["id"], "PC-00188-v1")
		row = self.site.rows("Studio Ad")[0]
		self.assertIn(row.get("state"), (None, ""))

	def test_the_same_name_again_updates_the_same_ad(self):
		first = self.plan()
		again = self.plan(headline_en="Pick one", note="Wed batch")
		self.assertEqual(again["id"], first["id"])
		self.assertEqual((again["headline_en"], again["note"], again["headline_ar"]), ("Pick one", "Wed batch", "مانجا ولا فستق؟"))
		self.assertEqual(len(self.site.rows("Studio Ad")), 1)

	def test_a_state_set_by_the_founder_is_never_changed(self):
		first = self.plan()
		self.site.row("Studio Ad", first["id"]).update(state="Testing", queue_rank=None)
		out = self.plan(headline_en="Pick one")
		self.assertEqual(out["state"], "Testing")
		self.assertEqual(self.site.row("Studio Ad", first["id"])["state"], "Testing")

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"ad_name": "a1", "piece_id": "PC-00188", "request_id": "once"}
		self.assertEqual(service.ad_plan_set(**kw), service.ad_plan_set(**kw))
		self.assertEqual(len(self.site.rows("Studio Ad")), 1)

	def test_refusals(self):
		cases = (
			({"ad_name": None}, "VALIDATION", 422),
			({"piece_id": "PC-99999"}, "NOT_FOUND", 404),
			({"version_id": "PC-00188-v9"}, "NOT_FOUND", 404),
			({"round_code": "R99"}, "NOT_FOUND", 404),
		)
		for kw, code, status in cases:
			with self.subTest(kw=kw):
				self.site.response.clear()
				self.assertIsNone(self.plan(**kw))
				self.assertFails(code, status)
		self.assertEqual(self.site.rows("Studio Ad"), [])


class TestRuleSet(ServiceBase):
	def setUp(self):
		super().setUp()
		s = self.site
		s.add("Studio Rule", name="again_max_cpp", rule_key="again_max_cpp", unit="EGP", meaning="Highest cost per purchase.", default_value=185, source="Abdelrahman, 13 Nov 2026")
		s.add("Studio Rule Value", parent="again_max_cpp", parenttype="Studio Rule", idx=1, valid_from=date(2026, 11, 13), value=190, note=None, archived=0)
		rule_service.clear_cache()
		p = mock.patch.object(rule_service, "today_cairo", return_value=date(2026, 11, 25))
		p.start()
		self.addCleanup(p.stop)
		p = mock.patch("jarz_social.services.studio.settings_api.today_cairo", return_value=date(2026, 11, 25))
		p.start()
		self.addCleanup(p.stop)
		# the Studio Rule controller refuses a change to an old row, a duplicate date or an older date for a non-founder
		s.validators["Studio Rule"] = self._rows

	def _rows(self, doc):
		from jarz_social.services.studio import rules

		rows = [{"name": r.get("name"), "valid_from": r.get("valid_from"), "value": r.get("value"), "note": r.get("note"), "archived": r.get("archived")} for r in doc.get("dated_values") or []]
		before = [r for r in self.site.rows("Studio Rule Value") if r.get("parent") == doc.name]
		errors = rules.check_rule_rows(rows, before, False)
		if errors:
			raise ValueError(errors[0])

	def set(self, **kw):
		base = {"rule_key": "again_max_cpp", "value": 175, "valid_from": date(2026, 11, 26), "note": "Abdelrahman, in chat 25 Nov"}
		base.update(kw)
		return self.call(service.rule_set, **base)

	def test_adds_a_new_dated_row_and_never_edits_history(self):
		out = self.set()
		assert_matches_shape(out, "service.rule_set")
		self.assertEqual(out["key"], "again_max_cpp")
		rows = sorted((r["valid_from"], r["value"]) for r in self.site.rows("Studio Rule Value") if r["parent"] == "again_max_cpp")
		self.assertEqual(rows, [(date(2026, 11, 13), 190), (date(2026, 11, 26), 175)])
		self.assertEqual([v["value"] for v in out["values"]], [190.0, 175.0] if out["values"][0]["valid_from"] < out["values"][1]["valid_from"] else [175.0, 190.0])

	def test_the_same_value_for_the_same_day_is_a_repeat(self):
		self.set()
		out = self.set()
		assert_matches_shape(out, "service.rule_set")
		self.assertEqual(len([r for r in self.site.rows("Studio Rule Value") if r["parent"] == "again_max_cpp"]), 2)

	def test_another_value_for_a_day_that_has_one_is_refused(self):
		self.set()
		self.assertIsNone(self.set(value=170))
		self.assertFails("VALIDATION", 422, "valid_from")
		self.assertIsNone(self.set(valid_from=date(2026, 11, 13), value=1))
		self.assertFails("VALIDATION", 422, "valid_from")
		values = {r["valid_from"]: r["value"] for r in self.site.rows("Studio Rule Value") if r["parent"] == "again_max_cpp"}
		self.assertEqual(values, {date(2026, 11, 13): 190, date(2026, 11, 26): 175})

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"rule_key": "again_max_cpp", "value": 175, "valid_from": date(2026, 11, 26), "request_id": "once"}
		self.assertEqual(service.rule_set(**kw), service.rule_set(**kw))

	def test_refusals(self):
		cases = (
			({"rule_key": "no_such_rule"}, "NOT_FOUND", 404),
			({"value": None}, "VALIDATION", 422),
			({"valid_from": None}, "VALIDATION", 422),
			({"rule_key": None}, "VALIDATION", 422),
		)
		for kw, code, status in cases:
			with self.subTest(kw=kw):
				self.site.response.clear()
				self.assertIsNone(self.set(**kw))
				self.assertFails(code, status)


class TestShootUpsert(ServiceBase):
	def shoot(self, **kw):
		base = {"source_key": "shoot-2026-11-27", "fields": {"title": "Friday: two reels", "shoot_date": "2026-11-27", "place": "Kitchen", "assignee": "kareem"},
			"shots": [{"what": "Spoon through", "setup": "Top", "len_s": 6, "brief": {"why": "Hook"}}, {"what": "Lid on", "len_s": 4}]}  # fmt: skip
		base.update(kw)
		return self.call(service.shoot_upsert, **base)

	def test_plans_a_shoot_and_its_shot_cards(self):
		out = self.shoot()
		assert_matches_shape(out, "service.shoot_upsert")
		row = self.site.row("Studio Shoot", out["id"])
		self.assertEqual((row["source_key"], row["title"], row["status"], row["assignee"]), ("shoot-2026-11-27", "Friday: two reels", "Idea", "kareem"))
		self.assertEqual(sorted(s["what"] for s in self.rows("Studio Shot", shoot=out["id"])), ["Lid on", "Spoon through"])

	def test_a_second_run_updates_the_same_shoot_and_cards_without_adding(self):
		first = self.shoot()
		shot = next(s for s in self.site.rows("Studio Shot") if s["what"] == "Lid on")
		shot["done"] = 1  # filmed meanwhile
		again = self.shoot(fields={"title": "Friday: two reels (new title)", "status": "Prep"}, shots=[{"what": "Lid on", "len_s": 5}, {"what": "A third shot"}])
		assert_matches_shape(again, "service.shoot_upsert")
		self.assertEqual(again["id"], first["id"])
		self.assertEqual(len(self.site.rows("Studio Shoot")), 1)
		self.assertEqual(sorted(s["what"] for s in self.site.rows("Studio Shot")), ["A third shot", "Lid on", "Spoon through"])
		self.assertEqual(self.site.row("Studio Shoot", first["id"])["title"], "Friday: two reels (new title)")
		lid = next(s for s in self.site.rows("Studio Shot") if s["what"] == "Lid on")
		self.assertEqual((lid["len_s"], lid["done"]), (5, 1))  # a ticked shot stays ticked

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"source_key": "k", "fields": {"title": "T"}, "shots": [{"what": "A"}], "request_id": "once"}
		self.assertEqual(service.shoot_upsert(**kw), service.shoot_upsert(**kw))
		self.assertEqual(len(self.site.rows("Studio Shoot")), 1)
		self.assertEqual(len(self.site.rows("Studio Shot")), 1)

	def test_refusals(self):
		cases = (
			({"source_key": None}, "VALIDATION", "source_key"),
			({"fields": {"title": "x", "stage": "y"}}, "VALIDATION", "fields"),
			({"fields": {}}, "VALIDATION", "fields"),
			({"shots": [{"what": "x", "color": 1}]}, "VALIDATION", "shots"),
			({"shots": "none"}, "VALIDATION", "shots"),
			({"shoot_id": "SHOOT-404", "source_key": None}, "NOT_FOUND", None),
			({"fields": {"title": "x", "assignee": "nobody"}}, "VALIDATION", "assignee"),
		)
		for kw, code, field in cases:
			with self.subTest(kw=kw):
				self.site.response.clear()
				self.assertIsNone(self.shoot(**kw))
				self.assertFails(code, None, field)


class TestTaskCreate(ServiceBase):
	def make(self, **kw):
		base = {"text": "Ring the printer about the gift box", "assignee": "ali", "due": date(2026, 11, 27), "piece_id": "PC-00188", "note": "Before noon"}
		base.update(kw)
		return self.call(service.task_create, **base)

	def test_creates_an_open_one_off_ask(self):
		out = self.make(due_time="11:30")
		assert_matches_shape(out, "service.task_create")
		row = self.site.row("Studio Task", out["id"])
		self.assertEqual((row["text"], row["assignee"], row["piece"], row["kind"], row["done"]), ("Ring the printer about the gift box", "ali", "PC-00188", "todo", 0))
		self.assertEqual((out["done"], out["actions"]), (False, []))

	def test_the_same_ask_again_is_the_same_task(self):
		first = self.make()
		again = self.make()
		self.assertEqual(again["id"], first["id"])
		self.assertEqual(len(self.site.rows("Studio Task")), 1)

	def test_a_finished_ask_can_be_asked_again(self):
		first = self.make()
		self.site.row("Studio Task", first["id"])["done"] = 1
		self.assertNotEqual(self.make()["id"], first["id"])

	def test_a_different_target_is_a_different_ask(self):
		self.make()
		self.make(piece_id="PC-00163")
		self.assertEqual(len(self.site.rows("Studio Task")), 2)

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"text": "Once", "request_id": "once"}
		self.assertEqual(service.task_create(**kw), service.task_create(**kw))
		self.assertEqual(len(self.site.rows("Studio Task")), 1)

	def test_refusals(self):
		cases = (
			({"text": " "}, "VALIDATION", 422),
			({"assignee": "nobody"}, "VALIDATION", 422),
			({"assignee_team": "everyone"}, "VALIDATION", 422),
			({"piece_id": "PC-99999"}, "NOT_FOUND", 404),
			({"due_time": "late"}, "VALIDATION", 422),
		)
		for kw, code, status in cases:
			with self.subTest(kw=kw):
				self.site.response.clear()
				self.assertIsNone(self.make(**kw))
				self.assertFails(code, status)
		self.assertEqual(self.site.rows("Studio Task"), [])


if __name__ == "__main__":
	unittest.main()
