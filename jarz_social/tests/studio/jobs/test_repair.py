"""Nightly repair and consistency: ``decide`` check by check, then the runner (restage in Live only)."""

from __future__ import annotations

import unittest
from datetime import datetime
from unittest import mock

from jarz_social.services.studio.jobs import base, repair
from jarz_social.tests.studio.jobs._world import World

SLOT = "2026-11-27 12:00:00"


def ver(name, no, current=0, outcome=None, **kw):
	return {"name": name, "version_no": no, "hidden": 0, "tags": "", "creation": f"2026-11-0{no} 10:00:00", "is_current": current, "review_outcome": outcome, **kw}


def post(name="SP-1", status="Scheduled", version="V2", ah="h1", ch="h1", channel="Feed reel", mode="By system", slot=SLOT):
	return {"name": name, "status": status, "studio_version": version, "studio_channel": channel, "posting_mode": mode, "slot_time": slot, "approval_hash": ah, "content_hash": ch}


def piece(stage="Scheduled", versions=None, posts=None, current="V2", **kw):
	vs = versions if versions is not None else [ver("V1", 1, 0, "Approved"), ver("V2", 2, 1, "Approved")]
	return {"name": "PC-1", "title": "Reel one", "stage": stage, "parked": None, "archived": 0, "current_version": current, "versions": vs, "posts": posts if posts is not None else [post()], **kw}


def codes(rows):
	return sorted(r["ids"]["code"] for r in rows)


class TestDecide(unittest.TestCase):
	def test_a_clean_piece_has_no_problems(self):
		self.assertEqual(repair.decide([piece()], []), [])

	def test_the_current_flag(self):
		wrong = piece(versions=[ver("V1", 1, 1, "Approved"), ver("V2", 2, 0, "Approved")])
		rows = repair.decide([wrong], [])
		self.assertEqual(codes(rows), ["current"])
		self.assertEqual(rows[0]["ids"]["expected"], "V2")
		self.assertEqual(rows[0]["ids"]["versions"], ["V1", "V2"])
		self.assertEqual(codes(repair.decide([piece(current="V1")], [])), ["current"])  # piece.current_version wrong
		hidden = piece(versions=[ver("V1", 1, 0, "Approved"), ver("V2", 2, 1, "Approved", hidden=1)], current="V2")
		self.assertEqual(repair.decide([hidden], []), [])  # a hidden last version is still the current one
		wrong = piece(versions=[ver("V1", 1, 1, "Approved"), ver("V2", 2, 0, "Approved", hidden=1)], current="V1")
		self.assertEqual(codes(repair.decide([wrong], [])), ["current"])
		retired = piece(versions=[ver("V1", 1, 1, "Approved"), ver("V2", 2, 0, "Approved", tags="Retired: old")], current="V1")
		self.assertEqual(repair.decide([retired], []), [])

	def test_a_piece_with_no_versions_is_fine(self):
		self.assertEqual(repair.decide([piece(stage="Idea", versions=[], posts=[], current=None)], []), [])

	def test_a_scheduled_post_whose_version_is_not_approved(self):
		p = piece(versions=[ver("V1", 1, 0, "Approved"), ver("V2", 2, 1, "Fix")])
		rows = repair.decide([p], [])
		self.assertEqual((codes(rows), rows[0]["level"], rows[0]["owner"]), (["unapproved"], "stop", "Abdelrahman"))
		self.assertEqual(codes(repair.decide([piece(versions=[ver("V2", 2, 1, None)])], [])), ["unapproved"])
		self.assertEqual(codes(repair.decide([piece(posts=[post(version="GONE")])], [])), ["unapproved"])

	def test_a_hand_posted_story_needs_no_review(self):
		story = piece(versions=[ver("V2", 2, 1, None)], posts=[post(channel="Story", mode="By hand")])
		self.assertEqual(repair.decide([story], []), [])

	def test_the_approved_hash(self):
		self.assertEqual(codes(repair.decide([piece(posts=[post(ch="h2")])], [])), ["hash"])
		self.assertEqual(codes(repair.decide([piece(posts=[post(ah=None, ch=None)])], [])), ["hash"])
		self.assertEqual(repair.decide([piece(posts=[post(status="Published", ch="h2")], stage="Posted")], []), [])  # only a post still to go out

	def test_a_live_post_with_an_early_stage(self):
		self.assertEqual(codes(repair.decide([piece(stage="In review")], [])), ["stage"])
		out = repair.decide([piece(stage="Approved", posts=[post(status="Published")])], [])
		self.assertEqual(codes(out), ["stage"])
		self.assertIn("a post went out", out[0]["text"])
		for ok_stage in ("Posted", "Read"):
			self.assertEqual(repair.decide([piece(stage=ok_stage, posts=[post(status="Published")])], []), [])
		self.assertEqual(repair.decide([piece(stage="Scheduled", posts=[post(status="Published")])], [])[0]["ids"]["stage"], "Scheduled")

	def test_a_parked_piece_is_not_flagged_for_its_stage(self):
		self.assertEqual(repair.decide([piece(stage="Idea", parked="waiting for the shoot")], []), [])

	def test_a_piece_that_needs_a_post_and_has_none(self):
		for stage in ("In review", "Approved", "Scheduled"):
			self.assertEqual(codes(repair.decide([piece(stage=stage, posts=[])], [])), ["no_post"], stage)
		self.assertEqual(codes(repair.decide([piece(stage="In review", posts=[post(status="Cancelled")])], [])), ["no_post"])
		self.assertEqual(codes(repair.decide([piece(stage="Approved", posts=[post(status="Draft", slot=None, ah=None, ch=None)])], [])), ["no_post"])  # no date
		self.assertEqual(repair.decide([piece(stage="To edit", posts=[])], []), [])
		self.assertEqual(repair.decide([piece(stage="In review", parked="x", posts=[])], []), [])

	def test_media_with_neither_s3_key_nor_link(self):
		media = [{"name": "M1", "s3_key": "", "cdn_url": None}, {"name": "M2", "s3_key": "k/1.mp4", "cdn_url": None}, {"name": "M3", "s3_key": " ", "cdn_url": "https://cdn/x"}]
		rows = repair.decide([], media)
		self.assertEqual([r["ids"]["media"] for r in rows], ["M1"])

	def test_archived_pieces_are_skipped_and_the_list_is_capped(self):
		self.assertEqual(repair.decide([piece(stage="In review", posts=[], archived=1)], []), [])
		many = [{"name": f"M{i}", "s3_key": None, "cdn_url": None} for i in range(repair.MAX_ROWS + 50)]
		self.assertEqual(len(repair.decide([], many)), repair.MAX_ROWS)


class TestRunner(World):
	def setUp(self):
		super().setUp()
		s = self.site
		s.add("Studio Piece", name="PC-1", title="Reel one", stage="In review", archived=0, parked=None, current_version="V1")
		s.add("Studio Piece", name="PC-2", title="Parked one", stage="Idea", archived=0, parked="not now")
		s.add("Studio Piece", name="PC-3", title="Gone", stage="Idea", archived=1)
		s.add("Studio Version", name="V1", piece="PC-1", version_no=1, hidden=0, tags="", is_current=1, review_outcome=None)
		s.add("Studio Media", name="M-1", s3_key="", cdn_url="")
		patcher = mock.patch.object(repair.lifecycle, "restage", side_effect=lambda name: "To edit" if name == "PC-1" else None)
		self.restage = patcher.start()
		self.addCleanup(patcher.stop)

	def test_live_restages_every_open_piece_and_reports_what_remains(self):
		out = repair.run(datetime(2026, 11, 26, 3, 30))
		self.assertEqual((out["status"], out["counts"]["pieces"], out["counts"]["restaged"]), ("ok", 1, 1))
		self.restage.assert_called_once_with("PC-1")  # not the parked piece, not the archived one
		keys = sorted(r["signal_key"] for r in self.signals("jobs-repair", resolved=False))
		self.assertEqual(keys, ["media:M-1", "no_post:PC-1"])
		self.assertEqual(self.notes(), [])  # the report is signals, never messages

	def test_shadow_runs_the_checks_only_never_restage(self):
		self.shadow()
		out = repair.run(datetime(2026, 11, 26, 3, 30))
		self.assertEqual(out["status"], "ok")
		self.restage.assert_not_called()
		self.assertEqual(len(self.signals("jobs-repair", resolved=False)), 2)

	def test_second_run_is_idempotent_and_fixed_rows_resolve(self):
		repair.run(datetime(2026, 11, 26, 3, 30))
		repair.run(datetime(2026, 11, 26, 3, 40))
		self.assertEqual(len(self.signals("jobs-repair")), 2)
		self.site.set_value("Studio Media", "M-1", "s3_key", "k/1.mp4")
		repair.run(datetime(2026, 11, 26, 3, 50))
		self.assertEqual([r["signal_key"] for r in self.signals("jobs-repair", resolved=False)], ["no_post:PC-1"])

	def test_one_piece_failing_to_restage_does_not_stop_the_rest(self):
		self.site.add("Studio Piece", name="PC-4", title="Fine", stage="Idea", archived=0, parked=None)
		self.restage.side_effect = lambda name: (_ for _ in ()).throw(RuntimeError("controller said no")) if name == "PC-1" else "Script"
		out = repair.run(datetime(2026, 11, 26, 3, 30))
		self.assertEqual((out["status"], out["counts"]["errors"], out["counts"]["restaged"]), ("ok", 1, 1))
		self.assertEqual(self.restage.call_count, 2)

	def test_a_locked_job_does_nothing(self):
		base.acquire_lock("repair", 600)
		self.assertEqual(repair.run(datetime(2026, 11, 26, 3, 30))["status"], "locked")
		self.restage.assert_not_called()


if __name__ == "__main__":
	unittest.main()
