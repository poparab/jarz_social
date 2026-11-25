"""The ``decisions`` and ``reports`` endpoint groups, ``decisions.on_created`` and the wire shapes they use."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime

from jarz_social.api.studio import decisions as dec_api
from jarz_social.api.studio import reports as rep_api
from jarz_social.services.studio import decisions as dec_rules
from jarz_social.tests.studio._inbox_common import (
	BOT_USER,
	CREATOR_USER,
	FOUNDER_USER,
	LEAD_USER,
	MOD_USER,
	ROBOT_USER,
	STORY_USER,
	Base,
)
from jarz_social.tests.studio.contract import assert_matches_shape


class Seeded(Base):
	def seed(self):
		s = self.site
		s.add("Studio Report", name="REP-00041", title="Ads read, Wed 25 Nov", report_kind="Ads read", report_date=date(2026, 11, 25), url="https://claude.example.test/artifact/REP-00041", summary="Two ads under 185 EGP per purchase.", created_by="claude", data_json=json.dumps({"win_rate": 0.4}), archived=0)
		s.add("Studio Report", name="REP-00040", title="Plan, 22 Nov", report_kind="Plan", report_date=date(2026, 11, 22), url="https://claude.example.test/artifact/REP-00040", summary=None, created_by="ali", data_json=None, archived=0)
		s.add("Studio Report", name="REP-00039", title="Old study", report_kind="Study", report_date=date(2026, 11, 1), url="https://claude.example.test/artifact/REP-00039", archived=1)
		s.add("Studio Decision", name="DEC-00007", question="Raise the WIN budget step from 3,000 to 3,750 a day?", context="Two ads sit under 185 EGP.", status="Open", raised_by="claude", report="REP-00041", waiting_since=datetime(2026, 11, 25, 7, 10))
		s.add("Studio Decision", name="DEC-00008", question="Which hook first?", status="Open", raised_by="ali", report=None, waiting_since=datetime(2026, 11, 25, 8, 0))
		s.add("Studio Decision", name="DEC-00006", question="Old question", status="Answered", raised_by="claude", report="REP-00040", picked_idx=1, pick_note="Hold.", answered_by="abdelrahman", answered_at=datetime(2026, 11, 24, 9, 0), waiting_since=datetime(2026, 11, 24, 7, 0), changed_doctype="Studio Rule", changed_name="cbo_start")
		s.add("Studio Decision", name="DEC-00005", question="Withdrawn question", status="Withdrawn", pick_note="Not needed", waiting_since=datetime(2026, 11, 23, 7, 0))
		opts = {
			"DEC-00007": [("Hold WIN at 3,000 a day", 1, "both"), ("Step to 3,750 a day", 0, "claude"), ("Step to 3,375 a day", 0, "neon")],
			"DEC-00008": [("Hook A", 0, None), ("Hook B", 1, None)],
			"DEC-00006": [("Hold", 1, "both"), ("Step", 0, "claude")],
			"DEC-00005": [("A", 0, None), ("B", 0, None)],
		}
		for parent, rows in opts.items():
			for i, (label, rec, view) in enumerate(rows, 1):
				s.add("Studio Decision Option", parent=parent, parenttype="Studio Decision", idx=i, label=label, pros="Pro", cons=None, recommended=rec, raised_by_view=view)
		s.validators["Studio Decision"] = self._stamp

	def _stamp(self, doc):
		"""What the Decision controller does: record who answered and when, on the first answer and on a change of pick."""
		if doc.get("status") == "Answered":
			stored = self.site.row("Studio Decision", doc.get("name")) or {}
			if stored.get("status") != "Answered" or stored.get("picked_idx") != doc.get("picked_idx"):
				doc.answered_by = "abdelrahman"
				doc.answered_at = self.site.tick()


class TestDecisionList(Seeded):
	def test_open_oldest_waiting_first(self):
		out = dec_api.list()
		assert_matches_shape(out, "decisions.list")
		self.assertEqual([d["id"] for d in out["items"]], ["DEC-00007", "DEC-00008"])
		first = out["items"][0]
		self.assertEqual(first["recommended_index"], 1)
		self.assertEqual([o["index"] for o in first["options"]], [1, 2, 3])
		self.assertEqual(first["report"]["id"], "REP-00041")
		self.assertEqual(first["actions"], ["answer"])
		self.assertEqual(out["items"][1]["raised_by"], "ali")
		self.assertIsNone(out["items"][1]["report"])

	def test_answered_all_and_report_filter(self):
		answered = dec_api.list(status="Answered")["items"]
		self.assertEqual([d["id"] for d in answered], ["DEC-00006"])
		self.assertEqual((answered[0]["picked_index"], answered[0]["answered_by"]["key"], answered[0]["actions"]), (1, "abdelrahman", []))
		self.assertEqual(answered[0]["changed"], {"doctype": "Studio Rule", "name": "cbo_start"})
		everything = dec_api.list(status="all")
		assert_matches_shape(everything, "decisions.list")
		self.assertEqual(len(everything["items"]), 4)
		self.assertEqual([d["id"] for d in dec_api.list(report_id="REP-00041")["items"]], ["DEC-00007"])

	def test_paging(self):
		page = dec_api.list(limit=1)
		self.assertEqual([d["id"] for d in page["items"]], ["DEC-00007"])
		rest = dec_api.list(limit=1, after=page["next"])
		self.assertEqual(([d["id"] for d in rest["items"]], rest["next"]), (["DEC-00008"], None))

	def test_lead_reads_without_actions(self):
		self.as_(LEAD_USER)
		self.assertEqual([d["actions"] for d in dec_api.list()["items"]], [[], []])

	def test_validation_and_roles(self):
		self.assertIsNone(dec_api.list(status="Maybe"))
		self.assertFails("VALIDATION", 422, "status")
		self.as_(BOT_USER)
		self.assertIsNotNone(dec_api.list())  # v1.1: the script user reads
		self.reset_response()
		for user in (CREATOR_USER, STORY_USER, ROBOT_USER, MOD_USER):
			self.as_(user)
			self.assertRefused(dec_api.list)
			self.reset_response()


class TestDecisionGet(Seeded):
	def test_get_for_founder_lead_and_service(self):
		for user in (FOUNDER_USER, LEAD_USER, BOT_USER):
			self.as_(user)
			out = dec_api.get(decision_id="DEC-00007")
			assert_matches_shape(out, "decisions.get")
		self.assertEqual(out["actions"], [])

	def test_not_found_and_roles(self):
		self.assertIsNone(dec_api.get(decision_id="DEC-99999"))
		self.assertFails("NOT_FOUND", 404)
		for user in (CREATOR_USER, STORY_USER, ROBOT_USER, MOD_USER):
			self.as_(user)
			self.assertRefused(dec_api.get, decision_id="DEC-00007")
			self.reset_response()


class TestAnswer(Seeded):
	def answer(self, decision_id="DEC-00007", option_index=1, **kw):
		kw.setdefault("request_id", self.rid())
		return dec_api.answer(decision_id=decision_id, option_index=option_index, **kw)

	def test_answer(self):
		out = self.answer(option_index=2, note="Hold until gate 1 passes.")
		assert_matches_shape(out, "decisions.answer")
		self.assertEqual((out["status"], out["picked_index"], out["pick_note"]), ("Answered", 2, "Hold until gate 1 passes."))
		self.assertEqual(out["answered_by"], {"key": "abdelrahman", "full_name": "Abdelrahman"})
		self.assertIsNotNone(out["answered_at"])
		self.assertEqual(out["actions"], [])
		self.assertEqual(self.site.row("Studio Decision", "DEC-00007")["picked_idx"], 2)

	def test_retry_with_the_same_request_id(self):
		rid = self.rid()
		first = dec_api.answer(decision_id="DEC-00007", option_index=1, request_id=rid)
		self.assertEqual(dec_api.answer(decision_id="DEC-00007", option_index=1, request_id=rid), first)
		self.assertIsNone(dec_api.answer(decision_id="DEC-00007", option_index=2, request_id=rid))
		self.assertFails("VALIDATION", 422, "request_id")

	def test_an_imported_text_question_with_its_answer_has_a_valid_contract_shape(self):
		s = self.site
		s.add("Studio Decision", name="DEC-00091", question="Old answered", status="Answered", answer_kind="Text", raised_by="claude", legacy_id="seed:x:z", answer_text="Do it", answered_at=datetime(2026, 11, 20, 7, 0), waiting_since=datetime(2026, 11, 20, 7, 0))
		out = dec_api.get(decision_id="DEC-00091")
		assert_matches_shape(out, "decisions.get")
		self.assertEqual((out["options"], out["picked_index"], out["recommended_index"], out["answer_text"], out["pick_note"]), ([], None, None, "Do it", None))

	def test_same_pick_again_is_already_done(self):
		self.answer(option_index=1)
		self.assertIsNone(self.answer(option_index=1))
		self.assertFails("ALREADY_DONE", 409)
		current = self.site.error["error"]["current"]
		assert_matches_shape(current, "Decision")
		self.assertEqual((current["status"], current["picked_index"]), ("Answered", 1))

	def test_another_pick_after_the_answer_is_already_done_and_changes_nothing(self):
		self.answer(option_index=1, note="first")
		before = dict(self.site.row("Studio Decision", "DEC-00007"))
		self.reset_response()
		self.assertIsNone(self.answer(option_index=3, note="Changed my mind"))
		self.assertFails("ALREADY_DONE", 409)
		current = self.site.error["error"]["current"]
		assert_matches_shape(current, "Decision")
		self.assertEqual((current["picked_index"], current["pick_note"]), (1, "first"))
		self.assertEqual(dict(self.site.row("Studio Decision", "DEC-00007")), before)

	def test_same_pick_with_a_new_note_is_already_done_too(self):
		self.answer(option_index=1, note="first")
		self.reset_response()
		self.assertIsNone(self.answer(option_index=1, note="second"))
		self.assertFails("ALREADY_DONE", 409)
		self.assertEqual(self.site.row("Studio Decision", "DEC-00007")["pick_note"], "first")

	def test_closed_decision_is_already_done(self):
		self.assertIsNone(self.answer("DEC-00005", 1))
		self.assertFails("ALREADY_DONE", 409)
		self.assertEqual(self.site.error["error"]["current"]["status"], "Withdrawn")

	def test_validation(self):
		for index, field in ((0, "option_index"), (4, "option_index"), (None, "option_index")):
			self.reset_response()
			self.assertIsNone(self.answer(option_index=index))
			self.assertFails("VALIDATION", 422, field)
		self.assertEqual(self.site.row("Studio Decision", "DEC-00007")["status"], "Open")

	def test_not_found(self):
		self.assertIsNone(self.answer("DEC-99999"))
		self.assertFails("NOT_FOUND", 404)

	def test_only_the_founder_answers(self):
		for user in (LEAD_USER, CREATOR_USER, STORY_USER, BOT_USER, ROBOT_USER, MOD_USER):
			self.as_(user)
			self.assertRefused(self.answer)
			self.reset_response()
		self.assertEqual(self.site.row("Studio Decision", "DEC-00007")["status"], "Open")

	def test_shadow(self):
		self.assertShadow(self.answer)


class TestOnCreated(Seeded):
	def new_decision(self, **kw):
		return {"name": "DEC-00009", "question": "Pick  one\nof these", "status": "Open", **kw}

	def test_the_founder_is_told_once(self):
		written = dec_rules.on_created(self.new_decision())
		self.assertEqual(len(written), 1)
		row = self.site.rows("Notification Log")[0]
		self.assertEqual((row["for_user"], row["studio_event"]), ("abdelrahman@example.test", "studio_decision_waiting"))
		self.assertEqual((row["link"], row["document_name"], row["email_content"]), ("/inbox/decisions/DEC-00009", "DEC-00009", "Pick one of these"))
		self.assertEqual(dec_rules.on_created(self.new_decision()), [])  # same decision, same day: no repeat

	def test_nothing_for_a_closed_or_unnamed_decision_or_no_founder(self):
		self.assertEqual(dec_rules.on_created(self.new_decision(status="Withdrawn")), [])
		self.assertEqual(dec_rules.on_created({"question": "x"}), [])
		self.site.row("Studio Person", "abdelrahman")["enabled"] = 0
		self.assertEqual(dec_rules.on_created(self.new_decision()), [])
		self.assertEqual(self.site.rows("Notification Log"), [])


class TestReports(Seeded):
	def test_list_newest_first_hides_archived(self):
		out = rep_api.list()
		assert_matches_shape(out, "reports.list")
		self.assertEqual([r["id"] for r in out["items"]], ["REP-00041", "REP-00040"])
		first = out["items"][0]
		self.assertEqual((first["decisions_open"], [d["id"] for d in first["decisions"]]), (1, ["DEC-00007"]))
		self.assertEqual(first["data"], {"win_rate": 0.4})
		self.assertEqual(first["kind"], "Ads read")
		second = out["items"][1]
		self.assertEqual((second["decisions_open"], second["decisions"][0]["status"], second["data"], second["summary"]), (0, "Answered", None, None))

	def test_filters_and_wire_names_from_to(self):
		self.assertEqual([r["id"] for r in rep_api.list(kind="Plan")["items"]], ["REP-00040"])
		self.assertEqual([r["id"] for r in rep_api.list(**{"from": "2026-11-24"})["items"]], ["REP-00041"])
		self.assertEqual([r["id"] for r in rep_api.list(**{"to": "2026-11-23"})["items"]], ["REP-00040"])
		self.assertEqual(rep_api.list(**{"from": "2026-11-26"})["items"], [])

	def test_paging(self):
		page = rep_api.list(limit=1)
		self.assertEqual(([r["id"] for r in page["items"]]), ["REP-00041"])
		rest = rep_api.list(limit=1, after=page["next"])
		self.assertEqual(([r["id"] for r in rest["items"]], rest["next"]), (["REP-00040"], None))

	def test_validation(self):
		self.assertIsNone(rep_api.list(kind="Gossip"))
		self.assertFails("VALIDATION", 422, "kind")
		self.reset_response()
		self.assertIsNone(rep_api.list(**{"from": "2026-11-26", "to": "2026-11-01"}))
		self.assertFails("VALIDATION", 422, "from")
		self.reset_response()
		self.assertIsNone(rep_api.list(**{"from": "yesterday"}))
		self.assertFails("VALIDATION", 422, "from_date")

	def test_get(self):
		out = rep_api.get(report_id="REP-00041")
		assert_matches_shape(out, "reports.get")
		self.assertEqual(out["decisions"][0]["id"], "DEC-00007")

	def test_get_not_found(self):
		self.assertIsNone(rep_api.get(report_id="REP-99999"))
		self.assertFails("NOT_FOUND", 404)

	def test_roles(self):
		self.as_(LEAD_USER)
		assert_matches_shape(rep_api.list(), "reports.list")
		self.as_(BOT_USER)
		assert_matches_shape(rep_api.list(), "reports.list")  # v1.1: the script user reads
		self.reset_response()
		for user in (CREATOR_USER, STORY_USER, ROBOT_USER, MOD_USER):
			self.as_(user)
			self.assertRefused(rep_api.list)
			self.reset_response()
			self.assertRefused(rep_api.get, report_id="REP-00041")
			self.reset_response()


if __name__ == "__main__":
	unittest.main()
