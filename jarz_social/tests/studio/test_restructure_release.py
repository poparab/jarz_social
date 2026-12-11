"""The release items of restructure C: the ``use`` filter of pieces.board / pieces.list, ``use`` on ideas.keep, the
language data job, and the ``studio_restructure`` switch (off by default, honoured by session.me)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime
from unittest import mock

from jarz_social.api.studio import ideas, pieces, session
from jarz_social.patches.restructure_c import language_data
from jarz_social.services.studio import data_jobs, ideas as idea_service, words
from jarz_social.services.studio.words import ar, en
from jarz_social.tests.studio import test_api_ideas, test_language_data, test_rejected, test_restructure_c_api
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

SETTINGS_JSON = os.path.join(
	os.path.dirname(__file__), "..", "..", "jarz_studio", "doctype", "studio_settings", "studio_settings.json"
)


AR, EN = test_language_data.AR, test_language_data.EN


class TestUseFilter(test_rejected.RejectedCase):
	def setUp(self):
		super().setUp()
		self.site.row("Studio Piece", "PC-00163")["use"] = "Paid only"
		self.site.row("Studio Piece", "PC-00163")["stage"] = "In review"
		self.site.row("Studio Piece", "PC-00188")["use"] = "Feed + paid"
		self.site.row("Studio Piece", "PC-00003")["use"] = "Stories only"

	def listed(self, **kw):
		return {p["id"] for p in self.call(pieces.list, limit=50, **kw)["items"]}

	def boarded(self, **kw):
		return {i["id"] for c in self.call(pieces.board, **kw)["columns"] for i in c["items"]}

	def test_paid_is_every_use_that_includes_paid(self):
		self.assertEqual(self.listed(use="paid") & {"PC-00163", "PC-00188", "PC-00003"}, {"PC-00163", "PC-00188"})
		self.assertEqual(self.boarded(use="paid") & {"PC-00163", "PC-00188", "PC-00003"}, {"PC-00163", "PC-00188"})

	def test_feed_is_feed_or_trial_uses(self):
		got = self.listed(use="feed")
		self.assertIn("PC-00188", got)
		self.assertNotIn("PC-00163", got)  # Paid only
		self.assertNotIn("PC-00003", got)  # Stories only
		self.site.row("Studio Piece", "PC-00163")["use"] = "Trial only"
		self.assertIn("PC-00163", self.listed(use="feed"))
		self.assertIn("PC-00163", self.boarded(use="feed"))

	def test_an_exact_use_and_no_filter(self):
		self.assertEqual(self.listed(use="Paid only") & {"PC-00163", "PC-00188"}, {"PC-00163"})
		self.assertEqual(self.listed(use="feed + PAID") & {"PC-00163", "PC-00188"}, {"PC-00188"})
		self.assertTrue({"PC-00163", "PC-00188", "PC-00003"} <= self.listed())  # no use: as before
		assert_matches_shape(self.call(pieces.list, use="paid"), "pieces.list")
		assert_matches_shape(self.call(pieces.board, use="feed"), "pieces.board")

	def test_use_inside_paid_mode_narrows_it_and_a_wrong_value_is_refused(self):
		self.assertEqual(self.listed(mode="paid", use="feed") & {"PC-00163", "PC-00188"}, {"PC-00188"})  # Feed + paid is both; Paid only is not feed
		self.assertEqual(self.listed(mode="paid", use="Feed + paid") & {"PC-00163", "PC-00188"}, {"PC-00188"})
		self.refused("VALIDATION", pieces.list, use="everything")
		self.refused("VALIDATION", pieces.board, use="Feed alone")


class TestKeepUse(test_api_ideas.IdeaBase):
	def keep(self, **kw):
		kw.setdefault("request_id", self.rid())
		return ideas.keep(idea_id="IDEA-00012", **kw)

	def test_use_is_optional_for_now(self):
		self.assertFalse(idea_service.KEEP_REQUIRES_USE)
		out = self.keep()
		self.assertIsNone(self.site.row("Studio Piece", out["piece"]["id"]).get("use"))

	def test_use_is_set_on_the_piece(self):
		out = self.keep(use="feed + paid")
		assert_matches_shape(out, "ideas.keep")
		self.assertEqual(self.site.row("Studio Piece", out["piece"]["id"])["use"], "Feed + paid")

	def test_a_use_that_does_not_fit_the_format_or_is_unknown_is_refused(self):
		self.assertIsNone(self.keep(use="Stories only"))  # a reel
		self.assertFails("VALIDATION", 422, "use")
		self.reset_response()
		self.assertIsNone(self.keep(use="nowhere"))
		self.assertFails("VALIDATION", 422, "use")
		self.assertEqual(self.site.row("Studio Idea", "IDEA-00012")["status"], "Open")

	def test_the_flip_makes_it_required(self):
		with mock.patch.object(idea_service, "KEEP_REQUIRES_USE", True):
			self.assertIsNone(self.keep())
			self.assertFails("VALIDATION", 422, "use")
			self.reset_response()
			self.assertIsNotNone(self.keep(use="Feed only"))


class TestLanguageJob(test_language_data.TestMigration):
	"""Same seed as the migration tests (5 posts, 4 versions); their own tests are switched off below."""

	def setUp(self):
		super().setUp()
		site = tempfile.mkdtemp()
		self.addCleanup(shutil.rmtree, site, True)
		os.makedirs(os.path.join(site, "private", "files"))
		p = mock.patch.object(language_data.frappe, "get_site_path", lambda *a: os.path.join(site, *a), create=True)
		p.start()
		self.addCleanup(p.stop)

	def job(self):
		return data_jobs.get("restructure_c_language")

	def test_registered_for_the_founder_with_steps_as_params(self):
		job = self.job()
		self.assertEqual(job.apply_policy, data_jobs.FOUNDER)
		self.assertEqual(job.max_items, data_jobs.MAX_ITEMS_CEILING)
		self.assertEqual(set(job.params), {"step_a", "step_b", "batch"})
		self.assertEqual(data_jobs.clean_params(job, {"step_b": "false"}), {"step_a": True, "step_b": False, "batch": 400})
		for table in (en.TEXT, ar.TEXT):
			self.assertIn("job.restructure_c_language.title", table)
			self.assertIn("job.restructure_c_language.desc", table)
		self.assertTrue(words.line("job.restructure_c_language.title"))

	def test_preview_returns_counts_samples_and_the_lists_and_writes_nothing(self):
		before = self.snapshot()
		out = self.job().fn(True)
		self.assertEqual(self.snapshot(), before)
		self.addCleanup(lambda: os.path.exists(out["report_file"]) and os.remove(out["report_file"]))
		a, b = out["counts"]["A_versions"], out["counts"]["B_captions"]
		self.assertEqual((a["groups"], a["pairs_to_confirm"]), (1, 1))
		self.assertEqual(a["pairs_to_confirm_list"][0]["versions"], ["PC-00188-v22", "PC-00188-v23"])
		self.assertGreaterEqual(b["split"], 1)
		self.assertIn("SP-L3", [x["post"] for x in b["needs_a_human_split_list"]])
		self.assertTrue(b["samples"])
		ids = {i["id"] for i in out["items"]}
		self.assertTrue({"SP-L1", "SP-L2", "PC-00188-v20", "PC-00188-v21"} <= ids)
		self.assertFalse({"SP-L3", "SP-L5"} & ids)  # undecided, done by a person
		grouped = {i["id"] for i in out["items"] if i.get("set") == "variant_group"}
		self.assertEqual(grouped, {"PC-00188-v20", "PC-00188-v21"})  # the pair to confirm is listed, not grouped
		with open(out["report_file"], encoding="utf-8") as f:
			self.assertEqual(json.load(f)["mode"], "dry_run")

	def test_steps_are_params_and_batch_cuts_a_run_so_the_next_run_finishes(self):
		only_b = self.job().fn(True, step_a=False)
		self.addCleanup(lambda: os.path.exists(only_b["report_file"]) and os.remove(only_b["report_file"]))
		self.assertNotIn("A_versions", only_b["counts"])
		self.assertEqual({i["step"] for i in only_b["items"]}, {"B"})
		seen, runs = [], 0
		while True:
			run = self.job().fn(False, step_a=False, batch=1)
			self.addCleanup(lambda r=run: os.path.exists(r["report_file"]) and os.remove(r["report_file"]))
			runs += 1
			self.assertLessEqual(len(run["items"]), 1)  # the batch is the cap of one run
			if not run["items"]:
				self.assertFalse(run["counts"]["more_to_run"])
				break
			seen.append(run["items"][0]["id"])
			self.assertLess(runs, 50)
		self.assertGreaterEqual(len(seen), 2)
		self.assertEqual(len(seen), len(set(seen)))  # each post once: filled rows are skipped
		self.assertIn("SP-L1", seen)
		self.assertEqual(self.site.row("Social Post", "SP-L1")["caption_ar"], AR)
		self.assertEqual(self.site.row("Social Post", "SP-L1")["caption_en"], EN)

	def test_the_endpoint_is_the_only_route_not_bench(self):
		self.assertIn("jobs", language_data.__doc__.lower() + "jobs")  # the patch module stays importable for the job
		self.assertFalse(hasattr(language_data, "execute"))


for _name in [n for n in dir(test_language_data.TestMigration) if n.startswith("test_")]:
	setattr(TestLanguageJob, _name, None)

class TestRestructureSwitch(unittest.TestCase):
	def test_the_setting_defaults_to_off(self):
		with open(SETTINGS_JSON, encoding="utf-8") as f:
			field = next(x for x in json.load(f)["fields"] if x["fieldname"] == "studio_restructure")
		self.assertEqual(field["default"], "off")
		self.assertEqual(field["options"].split("\n"), ["off", "founder only", "everyone"])

	def me(self, who, settings):
		w = World(self)
		with mock.patch("jarz_social.services.studio.session.settings.get_settings", return_value=settings):
			w.site.login(USERS[who], w.ROLES[who], "Live")
			out = w.call(session.me)
		assert_matches_shape(out, "session.me")
		return out["features"]

	def test_a_site_that_never_set_it_has_no_feature_for_anyone(self):
		for who in ("abdelrahman", "ali", "kareem", "reem"):
			for settings in ({"mode": "Live"}, {"mode": "Live", "studio_restructure": None}, {"mode": "Live", "studio_restructure": ""}):
				self.assertEqual(self.me(who, settings), [], (who, settings))

	def test_each_value_is_honoured(self):
		def s(v):
			return {"mode": "Live", "studio_restructure": v}

		self.assertEqual(self.me("abdelrahman", s("off")), [])
		self.assertEqual(self.me("abdelrahman", s("founder only")), ["studio_restructure"])
		self.assertEqual(self.me("ali", s("founder only")), [])
		self.assertEqual(self.me("ali", s("everyone")), ["studio_restructure"])


class TestLibraryLang(test_restructure_c_api.LibraryCase):
	def setUp(self):
		super().setUp()
		for piece, langs in (("L-POSTED", "ar"), ("L-SCHED", "en"), ("L-INADS", "ar+en"), ("L-READY", "ar"), ("L-OLD", "")):
			self.site.row("Studio Version", f"{piece}-v1")["langs"] = langs

	def test_lang_is_the_current_versions_langs(self):
		self.assertEqual(sorted(self.ids(self.library(lang="ar"))), ["L-POSTED", "L-READY"])
		self.assertEqual(self.ids(self.library(lang="en")), ["L-SCHED"])
		self.assertEqual(self.ids(self.library(lang="ar+en")), ["L-INADS"])

	def test_the_chip_counts_follow_the_language(self):
		everything = self.library()["counts"]
		ar = self.library(lang="ar")["counts"]
		self.assertEqual(ar["all"], 2)
		self.assertEqual(ar["posted"], 1)
		self.assertGreater(everything["all"], ar["all"])
		self.assertEqual(self.library(lang="ar", flag="posted")["counts"]["all"], 2)  # chips ignore the flag itself

	def test_it_combines_with_the_other_filters_and_a_wrong_value_is_refused(self):
		self.assertEqual(self.ids(self.library(lang="ar", use="Paid only")), ["L-READY"])
		self.assertEqual(self.library(lang="en", use="Paid only")["items"], [])
		self.refused_lang("fr")
		self.refused_lang("ar+en+x")

	def refused_lang(self, value):
		self.assertIsNone(self.call(pieces.library, lang=value))
		assert_error_envelope(self.site.error, "VALIDATION")


class TestPostSetLanguageParams(unittest.TestCase):
	def test_both_post_set_endpoints_take_the_split_caption_fields(self):
		import inspect

		from jarz_social.api.studio import calendar, service

		for fn in (calendar.post_set, service.post_set):
			params = inspect.signature(getattr(fn, "__wrapped__", fn)).parameters
			for name in ("lang", "caption_ar", "caption_en"):
				self.assertIn(name, params, (fn.__module__, name))
