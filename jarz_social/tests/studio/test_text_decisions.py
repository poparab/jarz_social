"""A Studio Decision answered in words (``answer_kind`` Text): the bot raises it, the founder answers it once, the wire
shows it, the seed import produces it, and the Option kind refuses what belongs to the Text kind (API_CONTRACT v1.2)."""

from __future__ import annotations

import unittest
from datetime import datetime
from unittest import mock

from jarz_social.api.studio import decisions as dec_api
from jarz_social.api.studio import service
from jarz_social.migrate import import_seed
from jarz_social.migrate.common import Problems
from jarz_social.services.studio import decisions
from jarz_social.services.studio.wire import decisions as wire
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import assert_matches_shape
from jarz_social.tests.studio.test_api_decisions_reports import Seeded
from jarz_social.tests.studio._inbox_common import BOT_USER, CREATOR_USER, LEAD_USER

OPTIONS = [
	{"label": "Hold", "pros": "Safe.", "recommended": True},
	{"label": "Step", "pros": "More."},
]


class TestRaiseText(ServiceBase):
	def setUp(self):
		super().setUp()
		p = mock.patch.object(decisions, "on_created", return_value=[])
		self.created_hook = p.start()
		self.addCleanup(p.stop)

	def ask(self, **kw):
		base = {"dedupe_key": "series-month", "question": "December or January for the founder series?", "answer_kind": "text"}
		base.update(kw)
		return self.call(service.decision_ask, **base)

	def test_the_bot_raises_a_text_question_without_options(self):
		out = self.ask()
		assert_matches_shape(out, "service.decision_ask")
		d = out["decision"]
		self.assertEqual((d["answer_kind"], d["options"], d["status"], d["answer_text"], d["picked_index"], d["recommended_index"]), ("text", [], "Open", None, None, None))
		self.assertEqual(self.site.row("Studio Decision", d["id"])["answer_kind"], "Text")
		self.assertEqual(self.created_hook.call_count, 1)  # the existing "decision waiting" covers it

	def test_options_on_a_text_question_are_refused(self):
		self.assertIsNone(self.ask(options=OPTIONS))
		self.assertFails("VALIDATION", 422, "options")
		self.assertEqual(self.site.rows("Studio Decision"), [])

	def test_an_unknown_kind_is_refused_and_the_default_is_option(self):
		self.assertIsNone(self.ask(answer_kind="essay"))
		self.assertFails("VALIDATION", 422, "answer_kind")
		self.site.response.clear()
		out = self.ask(dedupe_key="plain", answer_kind=None, options=OPTIONS)
		self.assertEqual(out["decision"]["answer_kind"], "option")

	def test_an_option_question_still_needs_its_options(self):
		self.assertIsNone(self.ask(answer_kind="option"))
		self.assertFails("VALIDATION", 422, "options")

	def test_a_report_can_raise_a_text_question_too(self):
		out = self.call(
			service.report_add,
			title="Plan", kind="Plan", report_date=datetime(2026, 11, 25).date(), url="https://claude.example.test/artifact/x",
			decisions=[{"dedupe_key": "t1", "question": "Which month?", "answer_kind": "text"}],
		)  # fmt: skip
		self.assertEqual(len(out["decisions"]), 1)
		self.assertEqual(self.site.rows("Studio Decision")[0]["answer_kind"], "Text")


class TestAnswerText(Seeded):
	def seed(self):
		super().seed()
		s = self.site
		s.add("Studio Decision", name="DEC-00020", question="Which month?", status="Open", answer_kind="Text", raised_by="claude", waiting_since=datetime(2026, 11, 25, 6, 0))
		s.add("Studio Decision", name="DEC-00021", question="Name the series?", status="Answered", answer_kind="Text", raised_by="claude", answer_text="How We Got Here", answered_by="abdelrahman", answered_at=datetime(2026, 11, 25, 9, 0), waiting_since=datetime(2026, 11, 24, 6, 0))

	def answer(self, decision_id="DEC-00020", **kw):
		kw.setdefault("request_id", self.rid())
		return dec_api.answer(decision_id=decision_id, **kw)

	def test_the_founder_answers_in_words(self):
		out = self.answer(text="  January, after the shoot day.  ")
		assert_matches_shape(out, "decisions.answer")
		self.assertEqual((out["status"], out["answer_kind"], out["answer_text"], out["picked_index"], out["pick_note"]), ("Answered", "text", "January, after the shoot day.", None, None))
		self.assertEqual((out["answered_by"]["key"], out["actions"]), ("abdelrahman", []))
		self.assertEqual(self.site.row("Studio Decision", "DEC-00020")["answer_text"], "January, after the shoot day.")

	def test_the_wire_shape_open_and_answered(self):
		open_ = dec_api.get(decision_id="DEC-00020")
		assert_matches_shape(open_, "decisions.get")
		self.assertEqual((open_["answer_kind"], open_["options"], open_["answer_text"], open_["actions"]), ("text", [], None, ["answer"]))
		done = dec_api.get(decision_id="DEC-00021")
		assert_matches_shape(done, "decisions.get")
		self.assertEqual((done["answer_text"], done["pick_note"], done["actions"]), ("How We Got Here", None, []))
		old = dec_api.get(decision_id="DEC-00007")
		self.assertEqual((old["answer_kind"], old["answer_text"]), ("option", None))

	def test_both_kinds_are_in_the_same_list(self):
		ids = [d["id"] for d in dec_api.list()["items"]]
		self.assertEqual(ids, ["DEC-00020", "DEC-00007", "DEC-00008"])
		self.assertEqual([d["id"] for d in dec_api.list(status="Answered")["items"]], ["DEC-00021", "DEC-00006"])

	def test_the_second_answer_is_already_done_and_changes_nothing(self):
		self.answer(text="First")
		self.reset_response()
		self.assertIsNone(self.answer(text="Second"))
		self.assertFails("ALREADY_DONE", 409)
		current = self.site.error["error"]["current"]
		assert_matches_shape(current, "Decision")
		self.assertEqual(current["answer_text"], "First")
		self.assertEqual(self.site.row("Studio Decision", "DEC-00020")["answer_text"], "First")

	def test_an_answered_one_stays_answered_for_any_input(self):
		self.assertIsNone(self.answer("DEC-00021", text="Another"))
		self.assertFails("ALREADY_DONE", 409)

	def test_the_retry_with_the_same_request_id_returns_the_first_result(self):
		rid = self.rid()
		first = dec_api.answer(decision_id="DEC-00020", text="Yes", request_id=rid)
		self.assertEqual(dec_api.answer(decision_id="DEC-00020", text="Yes", request_id=rid), first)

	def test_empty_or_long_text_is_refused(self):
		for bad in ("", "   ", None, "x" * 2001):
			self.reset_response()
			self.assertIsNone(self.answer(text=bad))
			self.assertFails("VALIDATION", 422, "text")
		self.assertEqual(self.site.row("Studio Decision", "DEC-00020")["status"], "Open")
		self.reset_response()
		self.assertEqual(self.answer(text="x" * 2000)["status"], "Answered")

	def test_an_option_index_or_a_note_on_a_text_question_is_refused(self):
		self.assertIsNone(self.answer(text="Yes", option_index=1))
		self.assertFails("VALIDATION", 422, "option_index")
		self.reset_response()
		self.assertIsNone(self.answer(option_index=1))
		self.assertFails("VALIDATION", 422, "option_index")
		self.reset_response()
		self.assertIsNone(self.answer(text="Yes", note="a note"))
		self.assertFails("VALIDATION", 422, "note")
		self.assertEqual(self.site.row("Studio Decision", "DEC-00020")["status"], "Open")

	def test_text_on_an_option_question_is_refused(self):
		self.assertIsNone(dec_api.answer(decision_id="DEC-00007", option_index=1, text="words", request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "text")
		self.reset_response()
		self.assertIsNone(dec_api.answer(decision_id="DEC-00007", text="words", request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "option_index")
		self.assertEqual(self.site.row("Studio Decision", "DEC-00007")["status"], "Open")

	def test_only_the_founder_answers_a_text_question(self):
		for user in (LEAD_USER, CREATOR_USER, BOT_USER):
			self.as_(user)
			self.assertRefused(self.answer, text="Yes")
			self.reset_response()
		self.assertEqual(self.site.row("Studio Decision", "DEC-00020")["status"], "Open")

	def test_a_withdrawn_text_question_is_already_done(self):
		self.site.row("Studio Decision", "DEC-00020")["status"] = "Withdrawn"
		self.assertIsNone(self.answer(text="Yes"))
		self.assertFails("ALREADY_DONE", 409)

	def test_the_inbox_counts_both_kinds_the_same(self):
		self.assertEqual(len([d for d in dec_api.list()["items"] if d["status"] == "Open"]), 3)


class TestImportedTextQuestion(Seeded):
	def import_row(self, name, **kw):
		row = {
			"legacy_id": f"P1:d:{name}", "question": f"Question {name}?", "context": "why", "status": "open",
			"options": None, "recommended": None, "picked": None, "picked_label": None, "picked_at": None, "note": None,
		}  # fmt: skip
		row.update(kw)
		doc = import_seed.decision_doc(row, Problems())
		fields = {k: v for k, v in doc.items() if k not in ("doctype", "options", "report")}
		fields.update(name=f"DEC-{name}", status=doc["status"], report=None)
		self.site.add("Studio Decision", **fields)
		return doc

	def test_an_option_less_decision_imports_as_text_and_an_open_one_is_answerable(self):
		answered = self.import_row("97", status="answered", picked="Do it", picked_at="2026-11-20T10:15:30.000Z")
		open_ = self.import_row("98")
		self.assertEqual((answered["answer_kind"], answered["answer_text"], open_["answer_kind"], open_["answer_text"]), ("Text", "Do it", "Text", None))
		shown = dec_api.get(decision_id="DEC-97")
		assert_matches_shape(shown, "decisions.get")
		self.assertEqual((shown["answer_kind"], shown["answer_text"], shown["pick_note"], shown["options"]), ("text", "Do it", None, []))
		out = dec_api.answer(decision_id="DEC-98", text="Yes, do it", request_id=self.rid())
		self.assertEqual((out["status"], out["answer_text"]), ("Answered", "Yes, do it"))

	def test_options_import_as_the_option_kind(self):
		doc = import_seed.decision_doc(
			{"legacy_id": "P1:d:o", "question": "Q?", "status": "open", "options": [{"key": "A", "label": "a"}, {"key": "B", "label": "b"}]}, Problems()
		)
		self.assertEqual((doc["answer_kind"], doc["answer_text"]), ("Option", None))

	def test_the_plan_counts_the_open_text_questions(self):
		docs = [import_seed.decision_doc({"legacy_id": f"P:{n}", "question": "Q?", "status": s}, Problems()) for n, s in (("a", "open"), ("b", "answered"))]
		self.assertEqual([d["answer_kind"] for d in docs], ["Text", "Text"])


class TestWireDefaults(unittest.TestCase):
	def test_a_row_that_never_stored_the_kind_is_an_option_question(self):
		out = wire.decision({"name": "D", "question": "q", "status": "Open"})
		self.assertEqual((out["answer_kind"], out["answer_text"]), ("option", None))

	def test_an_option_row_never_shows_words(self):
		out = wire.decision({"name": "D", "question": "q", "status": "Answered", "answer_text": "stray"})
		self.assertIsNone(out["answer_text"])


if __name__ == "__main__":
	unittest.main()
