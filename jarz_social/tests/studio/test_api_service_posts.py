"""``service.post_set`` and ``service.read_file`` (API_CONTRACT 3.18)."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from unittest import mock

from jarz_social.api.studio import service
from jarz_social.services.studio import results
from jarz_social.services.studio import rules as rule_service
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import assert_matches_shape

SLOT = datetime(2026, 12, 2, 20, 0)


class TestPostSet(ServiceBase):
	def setUp(self):
		super().setUp()
		# the DocType default the stub does not apply: a new post is a Draft
		self.site.validators["Social Post"] = lambda doc: setattr(doc, "status", doc.status or "Draft")

	def set(self, **kw):
		kw.setdefault("piece_id", "PC-00188")
		kw.setdefault("version_id", "PC-00188-v1")
		kw.setdefault("channel", "Feed reel")
		kw.setdefault("slot_time", SLOT)
		kw.setdefault("caption", "مانجا ولا فستق؟ #JarzEgypt")
		return self.call(service.post_set, **kw)

	def test_gives_a_slot_and_a_caption_and_leaves_the_post_a_draft(self):
		out = self.set(posting_mode="By hand", post_how="Share the trial reel to followers", assignee="ali", note="Wed night")
		assert_matches_shape(out, "service.post_set")
		row = self.site.row("Social Post", out["post"]["id"])
		self.assertEqual((row["studio_piece"], row["studio_version"], row["studio_channel"], row["slot_time"]), ("PC-00188", "PC-00188-v1", "Feed reel", SLOT))
		self.assertEqual((row["posting_mode"], row["assignee"], row["studio_note"]), ("By hand", "ali", "Wed night"))
		self.assertEqual(row["title"], "Pick one: Mango or Pistachio")
		# never approved, checked or scheduled by this act
		self.assertEqual(row.get("status"), "Draft")
		self.assertIsNone(row.get("approved_by"))

	def test_a_video_defaults_by_system_and_by_hand_is_refused_unless_it_shares_a_trial_reel(self):
		out = self.set()
		self.assertEqual(self.site.row("Social Post", out["post"]["id"])["posting_mode"], "By system")
		self.assertIsNone(self.set(slot_time=datetime(2026, 12, 3, 20, 0), posting_mode="By hand"))
		self.assertIn("cannot be By hand", self.site.error["error"]["message"])
		shared = self.set(slot_time=datetime(2026, 12, 4, 20, 0), post_how="Share the trial reel to followers")
		self.assertEqual(self.site.row("Social Post", shared["post"]["id"])["posting_mode"], "By hand")

	def test_the_version_alone_names_the_piece(self):
		out = self.set(piece_id=None, version_id="PC-00188-v1")
		self.assertEqual(self.site.row("Social Post", out["post"]["id"])["studio_piece"], "PC-00188")

	def test_the_same_slot_again_finds_the_same_post(self):
		first = self.set()
		again = self.set()
		self.assertEqual(again["post"]["id"], first["post"]["id"])
		self.assertEqual(len(self.rows("Social Post", studio_piece="PC-00188", studio_channel="Feed reel", slot_time=SLOT)), 1)

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"piece_id": "PC-00188", "channel": "Feed reel", "slot_time": SLOT, "caption": "x", "request_id": "once"}
		first = service.post_set(**kw)
		self.assertEqual(service.post_set(**kw), first)
		self.assertEqual(len(self.rows("Social Post", studio_piece="PC-00188", studio_channel="Feed reel", slot_time=SLOT)), 1)

	def test_a_caption_change_edits_the_post(self):
		out = self.call(service.post_set, post_id="SP-2026-00224", caption="مانجا ولا فستق؟ اختاري. #JarzEgypt")
		assert_matches_shape(out, "service.post_set")
		self.assertEqual(self.site.row("Social Post", "SP-2026-00224")["caption"], "مانجا ولا فستق؟ اختاري. #JarzEgypt")
		self.assertEqual(self.site.row("Social Post", "SP-2026-00224")["status"], "Draft")

	def test_the_same_values_on_an_existing_post_are_not_a_change(self):
		row = self.site.row("Social Post", "SP-2026-00224")
		before = (row["caption"], row["studio_channel"], row["slot_time"])
		out = self.call(service.post_set, post_id="SP-2026-00224", caption=row["caption"], channel=row["studio_channel"], slot_time=row["slot_time"])
		assert_matches_shape(out, "service.post_set")
		self.assertEqual((row["caption"], row["studio_channel"], row["slot_time"]), before)

	def test_an_approved_post_is_not_touched_beyond_what_was_sent(self):
		row = self.site.row("Social Post", "SP-2026-00224")
		row.update(status="Scheduled", approved_by="abdelrahman@jarz.test", approval_hash="abc")
		self.call(service.post_set, post_id="SP-2026-00224", note="Remember the cover")
		row = self.site.row("Social Post", "SP-2026-00224")
		self.assertEqual((row["status"], row["approved_by"], row["approval_hash"]), ("Scheduled", "abdelrahman@jarz.test", "abc"))

	def test_stale_returns_the_fresh_post(self):
		self.assertIsNone(self.call(service.post_set, post_id="SP-2026-00224", caption="x", base_modified=datetime(2026, 11, 1)))
		self.assertFails("STALE", 409)
		assert_matches_shape(self.site.error["error"]["current"], "Post")
		self.assertNotEqual(self.site.row("Social Post", "SP-2026-00224")["caption"], "x")

	def test_a_post_that_went_out_cannot_be_changed(self):
		self.site.row("Social Post", "SP-2026-00224")["status"] = "Published"
		self.assertIsNone(self.call(service.post_set, post_id="SP-2026-00224", caption="x"))
		self.assertFails("GATE_FAILED", 422)

	def test_a_blocking_check_refuses_the_write_and_names_the_reason(self):
		self.site.add("Studio Claim", name="CL-1", claim_id="thawing", status="HOLD", text_en="thawing instructions", keywords_json='["thaw"]')
		before = len(self.site.rows("Social Post"))
		self.assertIsNone(self.set(caption="Thaw it first #JarzEgypt"))
		self.assertFails("GATE_FAILED", 422)
		self.assertEqual([p["code"] for p in self.site.error["error"]["problems"]], ["R3"])
		self.assertEqual(len(self.site.rows("Social Post")), before)

	def test_a_warning_comes_back_without_refusing(self):
		out = self.set()
		assert_matches_shape(out, "service.post_set")
		self.assertEqual([w["code"] for w in out["warnings"]], ["R6"])  # the piece already has a post on 27 Nov

	def test_it_is_the_calendar_post_set(self):
		from jarz_social.services.studio import calendar_posting

		with mock.patch.object(calendar_posting, "post_set", return_value={"post": {}, "warnings": []}) as shared:
			self.call(service.post_set, piece_id="PC-00188", channel="Feed reel", slot_time=SLOT)
		self.assertTrue(shared.called)
		self.assertTrue(shared.call_args.kwargs["bot"])

	def test_refusals(self):
		cases = (
			({"piece_id": None, "version_id": None}, "VALIDATION", "piece_id"),
			({"slot_time": None}, "VALIDATION", "slot_time"),
			({"channel": None}, "VALIDATION", "channel"),
			({"channel": "Billboard"}, "VALIDATION", "channel"),
			({"posting_mode": "By magic"}, "VALIDATION", "posting_mode"),
			({"assignee_team": "everyone"}, "VALIDATION", "assignee_team"),
			({"assignee": "nobody"}, "VALIDATION", "assignee"),
			({"version_id": "PC-00163-v2"}, "VALIDATION", "version_id"),  # another piece's version
			({"version_id": "PC-00163-v9"}, "VALIDATION", "version_id"),
			({"piece_id": "PC-99999", "version_id": None}, "NOT_FOUND", None),
			({"post_id": "SP-404"}, "NOT_FOUND", None),
		)
		for kw, code, field in cases:
			with self.subTest(kw=kw):
				self.site.response.clear()
				self.assertIsNone(self.set(**kw))
				self.assertFails(code, None, field)


class TestReadFile(ServiceBase):
	def setUp(self):
		super().setUp()
		for patcher in (
			mock.patch.object(results, "_today", return_value=date(2026, 11, 25)),
			mock.patch.object(results, "_now", return_value=datetime(2026, 11, 25, 15, 0)),
		):
			patcher.start()
			self.addCleanup(patcher.stop)
		rule_service.clear_cache()
		self.site.add("Social Post", name="SP-PUB", title="Pick one", studio_piece="PC-00188", studio_version="PC-00188-v1",
			studio_channel="Feed reel", slot_time=datetime(2026, 11, 20, 20), status="Published", published_at=datetime(2026, 11, 20, 20, 5),
			views=900, reach=1500, shares=10, saves=40, likes=300, comments_count=12, avg_watch_time_ms=6500)  # fmt: skip
		self.site.add("Social Post", name="SP-SOON", title="Later", studio_piece="PC-00188", studio_channel="Feed reel",
			slot_time=datetime(2026, 11, 24, 20), status="Published")  # fmt: skip

	def file(self, post="SP-PUB", **kw):
		kw.setdefault("hold3_pct", 24.5)
		return self.call(service.read_file, post_id=post, **kw)

	def test_files_the_72_hour_read_as_the_api(self):
		out = self.file(sends=140, reel_len_s=24, avg_watch_s=7.9, views=26100, reach=18400)
		assert_matches_shape(out, "service.read_file")
		self.assertEqual((out["post_id"], out["piece_id"], out["bucket"], out["filed"]), ("SP-PUB", "PC-00188", "72h", True))
		self.assertEqual((out["source"], out["entered_by"]), ("api", "claude"))
		self.assertEqual((out["hold3_pct"], out["sends"], out["views"], out["avg_watch_s"]), (24.5, 140, 26100, 7.9))
		row = self.rows("Post Results", social_post="SP-PUB")[0]
		self.assertEqual((row["age_bucket"], row["source"], row["entered_by"]), ("72h", "api", "claude"))
		self.assertEqual(self.hooks["on_read_filed"].call_args.args, ("SP-PUB",))
		self.assertEqual(self.fired("on_read_filed"), 1)

	def test_a_filed_read_answers_already_done_with_the_filed_one_and_fires_nothing(self):
		self.file()
		self.reset_hooks()
		self.assertIsNone(self.file(hold3_pct=30))
		self.assertFails("ALREADY_DONE", 409)
		assert_matches_shape(self.site.error["error"]["current"], "Read")
		self.assertEqual(len(self.rows("Post Results", social_post="SP-PUB")), 1)
		self.assertEqual(self.fired("on_read_filed"), 0)

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		first = service.read_file(post_id="SP-PUB", hold3_pct=24.5, request_id="once")
		self.reset_hooks()
		self.assertEqual(service.read_file(post_id="SP-PUB", hold3_pct=24.5, request_id="once"), first)
		self.assertEqual(self.fired("on_read_filed"), 0)

	def test_refusals(self):
		cases = (
			({"post": "SP-2026-00224"}, "VALIDATION", "post_id"),  # a draft is not published
			({"hold3_pct": None}, "VALIDATION", "hold3_pct"),
			({"hold3_pct": 140}, "VALIDATION", "hold3_pct"),
			({"bucket": "7d"}, "VALIDATION", "bucket"),
			({"post": "SP-SOON"}, "VALIDATION", "bucket"),  # the window is not open yet
			({"post": "SP-404"}, "NOT_FOUND", None),
		)
		for kw, code, field in cases:
			with self.subTest(kw=kw):
				self.site.response.clear()
				self.assertIsNone(self.file(**kw))
				self.assertFails(code, None, field)
		self.assertEqual(self.rows("Post Results"), [])
		self.assertEqual(self.fired("on_read_filed"), 0)


if __name__ == "__main__":
	unittest.main()
