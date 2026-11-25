"""``service.ideas_propose`` and ``service.piece_upsert`` (API_CONTRACT 3.18)."""

from __future__ import annotations

import unittest
from datetime import date, datetime

from jarz_social.api.studio import service
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import assert_matches_shape


class TestIdeasPropose(ServiceBase):
	def ideas(self):
		return [
			{"title": "Two jars, one spoon", "title_ar": "برطمان لسهرة الشغل", "hook": "11 pm, the laptop is open", "format": "reel",
			 "angle": "One jar for me", "flavour_ids": ["mango-cheesecake"], "external_key": "k-1"},
			{"title": "Cold jar, hot day", "format": "trial"},
		]  # fmt: skip

	def test_happy_path_writes_open_ideas_from_claude(self):
		out = self.call(service.ideas_propose, ideas=self.ideas())
		assert_matches_shape(out, "service.ideas_propose")
		self.assertEqual([i["title"] for i in out["created"]], ["Two jars, one spoon", "Cold jar, hot day"])
		self.assertEqual(out["skipped"], [])
		first = out["created"][0]
		self.assertEqual((first["source"], first["status"], first["raised_by"]), ("claude", "Open", None))
		self.assertEqual([f["id"] for f in first["flavours"]], ["mango-cheesecake"])
		self.assertEqual(len(self.site.rows("Studio Idea")), 2)

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"ideas": self.ideas(), "request_id": "once"}
		first = service.ideas_propose(**kw)
		again = service.ideas_propose(**kw)
		self.assertEqual(first, again)
		self.assertEqual(len(self.site.rows("Studio Idea")), 2)

	def test_the_same_titles_in_a_new_call_are_skipped_and_listed(self):
		self.call(service.ideas_propose, ideas=self.ideas())
		again = self.call(service.ideas_propose, ideas=[{"title": "  two JARS, one spoon "}, {"title": "A new one"}])
		assert_matches_shape(again, "service.ideas_propose")
		self.assertEqual([i["title"] for i in again["created"]], ["A new one"])
		self.assertEqual([s["index"] for s in again["skipped"]], [0])
		self.assertIn("DUPLICATE", again["skipped"][0]["reason"])
		self.assertEqual(len(self.site.rows("Studio Idea")), 3)

	def test_a_dropped_idea_is_not_proposed_again(self):
		self.site.add("Studio Idea", name="IDEA-9", title="Old thought", status="Dropped", source="claude")
		out = self.call(service.ideas_propose, ideas=[{"title": "Old thought"}])
		self.assertEqual(out["created"], [])
		self.assertEqual(len(out["skipped"]), 1)

	def test_a_repeated_title_or_external_key_inside_one_call_is_skipped(self):
		out = self.call(
			service.ideas_propose,
			ideas=[{"title": "Same", "external_key": "a"}, {"title": "same"}, {"title": "Other", "external_key": "a"}],
		)
		self.assertEqual([i["title"] for i in out["created"]], ["Same"])
		self.assertEqual([s["index"] for s in out["skipped"]], [1, 2])

	def test_bad_rows_are_listed_and_the_good_ones_still_go_in(self):
		out = self.call(
			service.ideas_propose,
			ideas=[
				{"title": "Fine"},
				{"title": "Bad format", "format": "podcast"},
				{"title": "Bad flavour", "flavour_ids": ["no-such-flavour"]},
				{"title": "Wants to be kept", "status": "Kept"},
				{"hook": "no title"},
				"not an object",
			],
		)
		assert_matches_shape(out, "service.ideas_propose")
		self.assertEqual([i["title"] for i in out["created"]], ["Fine"])
		self.assertEqual([s["index"] for s in out["skipped"]], [1, 2, 3, 4, 5])
		self.assertTrue(all(s["reason"].startswith("VALIDATION:") for s in out["skipped"]))
		self.assertEqual([r["title"] for r in self.site.rows("Studio Idea")], ["Fine"])

	def test_the_batch_is_capped_and_must_not_be_empty(self):
		self.assertIsNone(self.call(service.ideas_propose, ideas=[{"title": f"t{i}"} for i in range(51)]))
		self.assertFails("VALIDATION", 422, "ideas")
		self.assertIsNone(self.call(service.ideas_propose, ideas=[]))
		self.assertFails("VALIDATION", 422, "ideas")
		self.assertEqual(self.site.rows("Studio Idea"), [])

	def test_an_idea_can_never_arrive_kept_or_dropped(self):
		out = self.call(service.ideas_propose, ideas=[{"title": "Sneaky", "format": "reel"}])
		self.assertEqual(self.rows("Studio Idea")[0]["status"], "Open")
		self.assertIsNone(self.rows("Studio Idea")[0].get("kept_piece"))
		self.assertEqual(out["created"][0]["actions"], [])  # the bot has no keep or drop


class TestPieceUpsert(ServiceBase):
	def fields(self, **extra):
		return {
			"title": "Ten minutes before the doorbell", "format": "reel", "use": "Feed only", "persona": "Household",
			"situation": "Guests are coming", "layer": "Hub", "level": 1, "flavour_ids": ["mango-cheesecake"],
			"assignee_team": "creators", **extra,
		}  # fmt: skip

	def test_creates_a_piece_at_idea_by_its_key(self):
		out = self.call(service.piece_upsert, source_key="cx-501", fields=self.fields(own_text="Doorbell line", batch="b40"))
		assert_matches_shape(out, "service.piece_upsert")
		row = self.site.row("Studio Piece", out["id"])
		self.assertEqual((row["stage"], row["source_key"], row["batch"], row["own_text"]), ("Idea", "cx-501", "b40", "Doorbell line"))
		self.assertEqual(out["stage"], "Idea")
		self.assertEqual([f["id"] for f in out["flavours"]], ["mango-cheesecake"])

	def test_a_second_run_finds_the_same_piece_and_adds_nothing(self):
		first = self.call(service.piece_upsert, source_key="cx-501", fields=self.fields())
		count = len(self.site.rows("Studio Piece"))
		again = self.call(service.piece_upsert, source_key="cx-501", fields=self.fields())
		assert_matches_shape(again, "service.piece_upsert")
		self.assertEqual(again["id"], first["id"])
		self.assertEqual(len(self.site.rows("Studio Piece")), count)

	def test_the_old_cx_key_in_legacy_id_finds_an_imported_piece(self):
		out = self.call(service.piece_upsert, source_key="cx-163", fields={"note": "Reviewed"})
		self.assertEqual(out["id"], "PC-00163")
		self.assertEqual(self.site.row("Studio Piece", "PC-00163")["note"], "Reviewed")

	def test_a_retry_with_the_same_request_id_changes_nothing(self):
		kw = {"source_key": "cx-502", "fields": self.fields(), "request_id": "once"}
		first = service.piece_upsert(**kw)
		count = len(self.site.rows("Studio Piece"))
		self.assertEqual(service.piece_upsert(**kw), first)
		self.assertEqual(len(self.site.rows("Studio Piece")), count)

	def test_a_script_change_marks_the_old_script_verdict_stale(self):
		self.site.add("Studio Verdict", name="VRD-S1", piece="PC-00002", phase="script", verdict="RUN", stale=0, judged_on=date(2026, 11, 24), creation=datetime(2026, 11, 24))
		out = self.call(service.piece_upsert, piece_id="PC-00002", fields={"script": {"opening": "A new opening line"}})
		assert_matches_shape(out, "service.piece_upsert")
		self.assertEqual(self.site.row("Studio Verdict", "VRD-S1")["stale"], 1)
		self.assertEqual(self.site.row("Studio Piece", "PC-00002")["script_opening"], "A new opening line")

	def test_assignee_and_team_go_through_assign(self):
		out = self.call(service.piece_upsert, piece_id="PC-00001", fields={"assignee": "kareem", "title": "Tiramisu idea v2"})
		assert_matches_shape(out, "service.piece_upsert")
		row = self.site.row("Studio Piece", "PC-00001")
		self.assertEqual((row["assignee"], row["assignee_team"], row["title"]), ("kareem", None, "Tiramisu idea v2"))

	def test_no_stage_can_be_sent(self):
		self.assertIsNone(self.call(service.piece_upsert, piece_id="PC-00001", fields={"stage": "Approved"}))
		self.assertFails("VALIDATION", 422, "fields")
		self.assertEqual(self.site.row("Studio Piece", "PC-00001")["stage"], "Idea")
		for key in ("parked", "current_version", "verdict_label"):
			self.assertIsNone(self.call(service.piece_upsert, piece_id="PC-00001", fields={key: "x"}))
			self.assertFails("VALIDATION", 422, "fields")

	def test_a_new_piece_starts_at_idea_whatever_the_fields_say(self):
		self.assertIsNone(self.call(service.piece_upsert, source_key="cx-503", fields=self.fields(stage="Scheduled")))
		self.assertFails("VALIDATION", 422, "fields")
		self.assertFalse(self.rows("Studio Piece", source_key="cx-503"))

	def test_refusals(self):
		self.assertIsNone(self.call(service.piece_upsert, fields={"title": "x", "format": "reel"}))
		self.assertFails("VALIDATION", 422, "source_key")
		self.assertIsNone(self.call(service.piece_upsert, piece_id="PC-99999", fields={"note": "x"}))
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNone(self.call(service.piece_upsert, piece_id="PC-00001", fields={"format": "static"}))
		self.assertFails("VALIDATION", 422, "fields")
		self.assertIsNone(self.call(service.piece_upsert, source_key="cx-504", fields={"title": "No format"}))
		self.assertFails("VALIDATION", 422, "fields")
		self.assertIsNone(self.call(service.piece_upsert, piece_id="PC-00001", fields={"nonsense": 1}))
		self.assertFails("VALIDATION", 422, "fields")


if __name__ == "__main__":
	unittest.main()
