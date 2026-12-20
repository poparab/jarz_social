"""The ``stories_load`` data job: finished story batches into calendar slots (Abdelrahman, 20 Dec 2026)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.api.studio import jobs
from jarz_social.services.studio import data_jobs, data_jobs_api, lifecycle, stories_load_job
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.jobs import base
from jarz_social.tests.studio._content_world import World, media_row

BOT = ("bot@jarz.test", ["Studio Service"])


class TestStoriesLoadJob(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = s = self.w.site
		self.n = 0
		for p in (
			mock.patch.object(data_jobs_api, "_now", lambda: self.site.clock),
			mock.patch.object(
				frappe, "flags", SimpleNamespace(), create=True
			),  # the lifecycle's service flag, the job's story flag
		):
			p.start()
			self.addCleanup(p.stop)
		for i, (name, kind, extra) in enumerate(
			(
				("AST-S1", "Story frame", {}),
				("AST-S2", "Story frame", {}),
				("AST-S3", "Story frame", {}),
				("AST-C1", "Customer content", {"consent_status": "Pending"}),
				("AST-C2", "Customer content", {"consent_status": "Given", "consent_scope": "Organic only"}),
				("AST-K1", "Reel cover", {}),
			),
			900,
		):
			s.add("Studio Media", **media_row(i, "video" if i % 2 else "image"))
			s.add(
				"Studio Asset",
				name=name,
				title=name,
				kind=kind,
				media=f"MED-{i:09d}",
				rating_open=1,
				hidden=0,
				archived=0,
				**extra,
			)
		# an empty Idea that already carries a key (as PC-01209..01211 do on production)
		s.add(
			"Studio Piece",
			name="PC-91209",
			title="31 Jan a",
			format="story",
			use="Stories only",
			stage="Idea",
			archived=0,
			source_key="sdj:2027-01-31:a",
		)
		s.login(*BOT)

	def rid(self):
		self.n += 1
		return f"sl-{self.n}"

	def row(self, key="sdj:2026-12-21:a", slot="2026-12-21T10:00:00+02:00", frames=None, **kw):
		r = {
			"source_key": key, "title": f"Story {key}", "slot_time": slot, "assignee": "reem",
			"note": "1: اكتب السطر", "use": "Stories only", "batch": "2026-12",
			"frames": frames if frames is not None else ["AST-S1", {"asset": "AST-S2", "overlay_text": "سطر", "overlay_small": ""}],
		}  # fmt: skip
		r.update(kw)
		return r

	def preview(self, rows):
		return self.w.call(jobs.preview, job="stories_load", params={"rows": rows}, request_id=self.rid())

	def apply(self, rows):
		run = self.preview(rows)
		return run, self.w.call(
			jobs.apply,
			job="stories_load",
			params={"rows": rows},
			preview_run_id=run["run_id"],
			request_id=self.rid(),
		)

	def pieces(self, key):
		return [p for p in self.site.rows("Studio Piece") if p.get("source_key") == key]

	def posts(self, piece):
		return [
			p
			for p in self.site.rows("Social Post")
			if p.get("studio_piece") == piece and p.get("status") != "Cancelled"
		]

	def frames(self, version):
		return [f for f in self.site.rows("Studio Version Frame") if f.get("parent") == version]

	def counts(self):
		return {
			d: len(self.site.rows(d))
			for d in ("Studio Piece", "Studio Version", "Studio Version Frame", "Social Post")
		}

	# ---- registration ----------------------------------------------------------------------------

	def test_registered_bot_after_preview_cap_200_both_languages(self):
		job = data_jobs.REGISTRY["stories_load"]
		self.assertEqual((job.apply_policy, job.max_items), (data_jobs.BOT_AFTER_PREVIEW, 200))
		self.assertTrue(job.params["rows"]["required"])
		for lang in ("en", "ar"):
			self.assertTrue(data_jobs.words.say("job.stories_load.title", lang))
			self.assertTrue(data_jobs.words.say("job.stories_load.desc", lang))

	# ---- preview -----------------------------------------------------------------------------------

	def test_preview_reports_every_row_and_writes_nothing(self):
		before = self.counts()
		run = self.preview([self.row(), self.row("sdj:2027-01-31:a", "2027-01-31T20:00:00+02:00")])
		self.assertEqual(self.counts(), before)
		self.assertEqual(self.site.row("Studio Piece", "PC-91209")["stage"], "Idea")
		by = {i["id"]: i for i in run["items"]}
		self.assertEqual(by["sdj:2026-12-21:a"]["action"], "create")
		self.assertIsNone(by["sdj:2026-12-21:a"]["piece_id"])
		self.assertEqual(by["sdj:2027-01-31:a"]["action"], "adopt")
		self.assertEqual(by["sdj:2027-01-31:a"]["piece_id"], "PC-91209")
		self.assertEqual(by["sdj:2026-12-21:a"]["frames"], ["AST-S1", "AST-S2"])
		self.assertEqual(run["counts"]["errors"], 0)

	# ---- apply --------------------------------------------------------------------------------------

	def test_apply_creates_an_approved_story_with_its_frames_and_one_by_hand_post(self):
		_, done = self.apply([self.row()])
		self.assertEqual(done["counts"]["errors"], 0, done["counts"])
		[p] = self.pieces("sdj:2026-12-21:a")
		self.assertEqual(
			(p["format"], p["use"], p["stage"], p["assignee"], p["batch"]),
			("story", "Stories only", "Approved", "reem", "2026-12"),
		)
		self.assertIn(f"Approved by the stories_load job: {stories_load_job.APPROVAL_REASON}", p["note"])
		fr = sorted(self.frames(p["current_version"]), key=lambda f: f.get("idx") or 0)
		self.assertEqual([f["asset"] for f in fr], ["AST-S1", "AST-S2"])
		self.assertEqual(fr[1].get("overlay_text"), "سطر")
		[post] = self.posts(p["name"])
		self.assertEqual(
			(
				post["studio_channel"],
				post["posting_mode"],
				post["assignee"],
				post["studio_version"],
				post["studio_note"],
			),
			("Story", "By hand", "reem", p["current_version"], "1: اكتب السطر"),
		)
		self.assertEqual(str(post["slot_time"])[:16], "2026-12-21 10:00")
		self.assertEqual(done["items"][0]["result"]["stage"], "Approved")

	def test_a_re_run_updates_and_never_duplicates(self):
		self.apply([self.row()])
		before = self.counts()
		run = self.preview([self.row()])
		self.assertEqual((run["counts"]["unchanged"], run["item_count"]), (1, 0))  # nothing to do
		moved = self.row(slot="2026-12-22T11:00:00+02:00", frames=["AST-S3"], title="New title")
		_, done = self.apply([moved])
		self.assertEqual(done["items"][0]["action"], "update")
		[p] = self.pieces("sdj:2026-12-21:a")
		self.assertEqual((p["title"], p["stage"]), ("New title", "Approved"))
		self.assertEqual([f["asset"] for f in self.frames(p["current_version"])], ["AST-S3"])
		[post] = self.posts(p["name"])  # the same post, moved
		self.assertEqual(str(post["slot_time"])[:16], "2026-12-22 11:00")
		self.assertEqual(post["studio_version"], p["current_version"])
		after = self.counts()
		self.assertEqual(
			(after["Studio Piece"], after["Social Post"]), (before["Studio Piece"], before["Social Post"])
		)

	def test_an_empty_idea_with_the_key_is_adopted_not_duplicated(self):
		_, done = self.apply([self.row("sdj:2027-01-31:a", "2027-01-31T20:00:00+02:00")])
		self.assertEqual(done["items"][0]["action"], "adopt")
		self.assertEqual(len(self.pieces("sdj:2027-01-31:a")), 1)
		p = self.site.row("Studio Piece", "PC-91209")
		self.assertEqual(
			(p["stage"], p["assignee"], p["title"]), ("Approved", "reem", "Story sdj:2027-01-31:a")
		)
		self.assertEqual(len(self.frames(p["current_version"])), 2)
		self.assertEqual(len(self.posts("PC-91209")), 1)

	# ---- refusals -------------------------------------------------------------------------------------

	def errors(self, run):
		return {e["source_key"]: e["error"] for e in run["counts"]["error_rows"]}

	def test_a_missing_asset_is_an_error_row_and_never_written(self):
		before = self.counts()
		run, done = self.apply([self.row(frames=["AST-S1", "AST-NOPE"]), self.row("sdj:2026-12-21:b")])
		self.assertIn("AST-NOPE", self.errors(run)["sdj:2026-12-21:a"])
		self.assertEqual([i["id"] for i in done["items"]], ["sdj:2026-12-21:b"])  # the good row still goes
		self.assertEqual(self.pieces("sdj:2026-12-21:a"), [])
		self.assertEqual(self.counts()["Studio Piece"], before["Studio Piece"] + 1)

	def test_a_slot_in_the_past_is_an_error_row(self):
		run = self.preview([self.row(slot="2026-11-24T10:00:00+02:00")])  # the world's clock is 25 Nov 2026
		self.assertIn("not in the future", self.errors(run)["sdj:2026-12-21:a"])
		self.assertEqual(run["item_count"], 0)

	def test_customer_content_without_consent_is_refused_and_other_kinds_too(self):
		run = self.preview([
			self.row("k:1", frames=["AST-C1"]),
			self.row("k:2", frames=["AST-C2"]),  # consent given, organic: fine for a story
			self.row("k:3", frames=["AST-K1"]),
			self.row("k:4", frames=["AST-S1", "AST-S1"]),
		])  # fmt: skip
		e = self.errors(run)
		self.assertIn(
			"consent", e["k:1"]
		)  # every reason is given: a customer asset is not a frame kind, and this one lacks consent
		self.assertNotIn(
			"consent", e["k:2"]
		)  # consent given: only the kind is against it (as versions.add says today)
		self.assertIn("story frame", e["k:3"])
		self.assertIn("twice", e["k:4"])

	def test_unknown_person_wrong_use_bad_slot_and_a_key_twice(self):
		run = self.preview([
			self.row("a", assignee="nobody"),
			self.row("b", use="Feed only"),
			self.row("c", slot="tomorrow"),
			self.row("d"),
			self.row("d"),
		])  # fmt: skip
		e = self.errors(run)
		self.assertEqual(set(e), {"a", "b", "c", "d"})
		self.assertEqual([i["id"] for i in run["items"]], ["d"])

	def test_a_piece_past_approved_or_not_a_story_is_not_touched(self):
		s = self.site
		s.add(
			"Studio Piece",
			name="PC-X1",
			title="x",
			format="story",
			use="Stories only",
			stage="Posted",
			archived=0,
			source_key="x:1",
		)
		s.add(
			"Studio Piece",
			name="PC-X2",
			title="x",
			format="reel",
			use="Feed only",
			stage="Idea",
			archived=0,
			source_key="x:2",
		)
		s.add(
			"Studio Piece",
			name="PC-X3",
			title="x",
			format="story",
			use="Stories only",
			stage="In review",
			archived=0,
			source_key="x:3",
		)
		e = self.errors(self.preview([self.row("x:1"), self.row("x:2"), self.row("x:3")]))
		self.assertIn("already gone out", e["x:1"])
		self.assertIn("not a story", e["x:2"])
		self.assertIn("In review", e["x:3"])

	def test_an_asset_used_in_another_story_soon_is_a_warning_not_an_error(self):
		run = self.preview([self.row("w:1"), self.row("w:2", slot="2026-12-23T10:00:00+02:00")])
		self.assertEqual(run["item_count"], 2)
		self.assertTrue(all(i["warnings"] for i in run["items"]))

	def test_a_re_run_does_not_warn_about_its_own_story(self):
		self.apply([self.row()])
		run = self.preview([self.row(slot="2026-12-22T10:00:00+02:00")])
		self.assertEqual(run["items"][0]["warnings"], [])

	def test_a_failed_row_is_rolled_back_and_the_others_stand(self):
		self.site.honour_rollback()
		real = stories_load_job._apply_row

		def boom(it):
			if it["source_key"] == "f:2":
				real(it)
				raise RuntimeError("broke half way")
			return real(it)

		with mock.patch.object(stories_load_job, "_apply_row", boom):
			_, done = self.apply([self.row("f:1"), self.row("f:2"), self.row("f:3")])
		self.assertEqual([i["id"] for i in done["items"]], ["f:1", "f:3"])
		self.assertEqual(self.pieces("f:2"), [])
		self.assertEqual(done["counts"]["error_rows"], [{"source_key": "f:2", "error": "broke half way"}])

	# ---- one apply at a time (20 Dec 2026: a retried apply ran 4 times at once, 94 duplicates) ----------

	def test_an_apply_while_another_runs_is_refused_and_writes_nothing(self):
		token = base.acquire_lock(stories_load_job.APPLY_LOCK, 600)
		before = self.counts()
		with self.assertRaises(StudioValidationError) as cm:
			stories_load_job.run(False, rows=[self.row()])
		self.assertIn("still running", str(cm.exception))
		self.assertEqual(self.counts(), before)
		base.release_lock(stories_load_job.APPLY_LOCK, token)
		done = stories_load_job.run(False, rows=[self.row()])
		self.assertEqual(done["counts"]["create"], 1)

	def test_a_preview_takes_no_lock_and_runs_while_an_apply_holds_it(self):
		token = base.acquire_lock(stories_load_job.APPLY_LOCK, 600)
		self.addCleanup(base.release_lock, stories_load_job.APPLY_LOCK, token)
		self.assertEqual(stories_load_job.run(True, rows=[self.row()])["counts"]["create"], 1)

	def test_the_lock_is_freed_after_an_apply_even_one_that_breaks(self):
		stories_load_job.run(False, rows=[self.row()])
		with mock.patch.object(stories_load_job, "_plan", mock.Mock(side_effect=RuntimeError("down"))):
			with self.assertRaises(RuntimeError):
				stories_load_job.run(False, rows=[self.row("f:9")])
		token = base.acquire_lock(stories_load_job.APPLY_LOCK, 600)
		self.assertIsNotNone(token)
		base.release_lock(stories_load_job.APPLY_LOCK, token)

	def test_a_retried_apply_after_the_first_finds_its_rows_unchanged(self):
		stories_load_job.run(False, rows=[self.row()])
		again = stories_load_job.run(False, rows=[self.row()])
		self.assertEqual((again["counts"]["create"], again["counts"]["unchanged"]), (0, 1))
		self.assertEqual(len(self.pieces("sdj:2026-12-21:a")), 1)

	# ---- the lifecycle move ---------------------------------------------------------------------------

	def test_only_a_registered_job_approves_a_story_and_it_needs_frames(self):
		with self.assertRaises(Exception):
			lifecycle.approve_story_by_job("PC-91209", "some_other_job", "x")
		with self.assertRaises(Exception) as cm:
			lifecycle.approve_story_by_job("PC-91209", "stories_load", "x")  # no version yet
		self.assertIn("no_frames", str(getattr(cm.exception, "problems", "")) + str(cm.exception.__dict__))
		self.assertEqual(self.site.row("Studio Piece", "PC-91209")["stage"], "Idea")

	def test_a_version_on_an_idea_is_still_refused_outside_the_job(self):
		from jarz_social.services.studio import versions_api

		with self.assertRaises(Exception):
			versions_api.add("PC-91209", "story", [], [], ["AST-S1"], "x")
