"""Restructure C, drop 3: language data. Derive, split, compat, versions and the migration (dry run, idempotency)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime

from jarz_social.api.studio import calendar, versions
from jarz_social.patches.restructure_c import language_data as migration
from jarz_social.services.studio import language as L
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.compat._base import CompatBase
from jarz_social.tests.studio.contract import assert_matches_shape
from jarz_social.tests.studio.test_api_calendar_writes import Base as CalendarBase

AR = "مانجا ولا فستق؟ اختاري واحد وإحنا نكمّل اللمّة."
EN = "Mango or pistachio? Pick one, we finish the evening."
TAGS = "#JarzEgypt #Jarz"


class TestDerive(unittest.TestCase):
	def test_langs_of(self):
		cases = [([], ""), ([None, ""], ""), (["ar"], "ar"), (["en", "en"], "en"), (["ar", "en"], "ar+en"), (["en", None, "ar"], "ar+en"), (["AR "], "ar")]
		for rows, want in cases:
			with self.subTest(rows=rows):
				self.assertEqual(L.langs_of(rows), want)

	def test_join_leaves_no_gap_for_a_missing_part(self):
		self.assertEqual(L.join_caption(AR, EN), AR + "\n\n" + EN)
		self.assertEqual(L.join_caption(AR, None), AR)
		self.assertEqual(L.join_caption("", EN), EN)

	def test_lang_errors(self):
		self.assertEqual(L.lang_errors("both", AR, EN), [])
		self.assertEqual(L.lang_errors(None, AR, EN), [])
		self.assertTrue(L.lang_errors("fr", AR, None))
		self.assertTrue(L.lang_errors("ar", AR, EN))
		self.assertTrue(L.lang_errors("en", AR, EN))


class TestSplit(unittest.TestCase):
	def check(self, text, status, ar=None, en=None, lang=None):
		s = L.split_caption(text)
		self.assertEqual(s["status"], status, s)
		if ar is not None:
			self.assertEqual(s["ar"], ar)
		if en is not None:
			self.assertEqual(s["en"], en)
		if lang is not None:
			self.assertEqual(s["lang"], lang)
		if status in ("split", "single_ar", "single_en"):
			self.assertEqual(L.join_caption(s["ar"], s["en"]), text)  # the rule: re-joining is the original
		return s

	def test_arabic_first_with_hashtags_after_the_english(self):
		text = f"{AR}\n\n{EN}\n\n{TAGS}"
		self.check(text, "split", AR, f"{EN}\n\n{TAGS}", "both")

	def test_hashtags_between_follow_the_block_before(self):
		text = f"{AR}\n\n{TAGS}\n\n{EN}"
		self.check(text, "split", f"{AR}\n\n{TAGS}", EN)

	def test_several_paragraphs_in_each_block(self):
		text = f"{AR}\n\n{AR} تاني\n\n{EN}\n\n{EN} too"
		self.check(text, "split", f"{AR}\n\n{AR} تاني", f"{EN}\n\n{EN} too")

	def test_emoji_and_digits_only_paragraph_is_neutral(self):
		text = f"{AR}\n\n2 \U0001F353\n\n{EN}"
		self.check(text, "split", f"{AR}\n\n2 \U0001F353", EN)

	def test_arabic_paragraph_with_latin_flavour_names_stays_arabic(self):
		text = "جربي Blueberry Cheesecake النهارده مع اللمّة والعيلة كلها"
		self.check(text, "single_ar", text, "", "ar")

	def test_single_language(self):
		self.check(f"{AR} {TAGS}", "single_ar", lang="ar")
		self.check(f"{EN}\n\n{TAGS}", "single_en", lang="en")

	def test_empty(self):
		for text in (None, "", "  \n "):
			self.assertEqual(L.split_caption(text)["status"], "empty")

	def test_english_first_cannot_be_rebuilt_so_a_human_decides(self):
		s = self.check(f"{EN}\n\n{AR}", "needs_human")
		self.assertIn("English comes first", s["reason"])

	def test_mixed_lines_in_one_paragraph_need_a_human(self):
		self.check(f"{AR}\n{EN}", "needs_human")
		self.check(f"{AR}\nBlueberry Cheesecake\n\n{EN}", "needs_human")

	def test_three_blocks_need_a_human(self):
		self.check(f"{AR}\n\n{EN}\n\n{AR}", "needs_human")

	def test_a_different_separator_or_stray_space_needs_a_human(self):
		self.check(f"{AR}\n\n\n{EN}", "needs_human")
		self.check(f"{AR}\r\n\r\n{EN}", "needs_human")
		self.check(f"{AR} \n\n{EN}", "needs_human")
		self.check(f"{AR}\n\n{EN}\n", "needs_human")

	def test_hashtags_only_needs_a_human(self):
		self.check(TAGS, "needs_human")


class TestReconcile(unittest.TestCase):
	def test_parts_rebuild_the_caption(self):
		out = L.reconcile_caption({"caption": "old"}, {"caption": "old", "caption_ar": AR, "caption_en": EN})
		self.assertEqual(out, {"caption": f"{AR}\n\n{EN}"})

	def test_a_caption_alone_is_split(self):
		out = L.reconcile_caption({"caption": "", "lang": "both"}, {"caption": f"{AR}\n\n{EN}", "lang": "both"})
		self.assertEqual(out, {"caption_ar": AR, "caption_en": EN})
		out = L.reconcile_caption(None, {"caption": AR, "lang": "both"})
		self.assertEqual(out, {"caption_ar": AR, "lang": "ar"})

	def test_an_explicit_language_is_kept(self):
		out = L.reconcile_caption(None, {"caption": AR, "lang": "both"}, keep_lang=True)
		self.assertNotIn("lang", out)

	def test_a_caption_that_does_not_split_clears_stale_parts_and_stays(self):
		before = {"caption": f"{AR}\n\n{EN}", "caption_ar": AR, "caption_en": EN}
		after = {**before, "caption": f"{EN}\n\n{AR}"}
		self.assertEqual(L.reconcile_caption(before, after), {"caption_ar": "", "caption_en": ""})

	def test_nothing_changed_nothing_set(self):
		row = {"caption": f"{AR}\n\n{EN}", "caption_ar": AR, "caption_en": EN, "lang": "both"}
		self.assertEqual(L.reconcile_caption(row, dict(row)), {})

	def test_clearing_both_parts_leaves_the_caption(self):
		before = {"caption": AR, "caption_ar": AR}
		self.assertEqual(L.reconcile_caption(before, {"caption": AR, "caption_ar": ""}), {})


class TestLanguageChecks(unittest.TestCase):
	def test_arabic_flag_and_banned_words(self):
		hits = lambda text, rows: [w for w in rows if w in text.lower()]  # noqa: E731
		self.assertEqual(L.caption_language_problems(AR, EN, hits, ["cheap"]), [])
		bad = L.caption_language_problems("Hello there", "A cheap deal", hits, ["cheap"])
		self.assertEqual([p["code"] for p in bad], ["caption_ar_not_arabic", "caption_en_banned"])


class TestPostSetSplit(CalendarBase):
	POST = "SP-2026-00224"

	def row(self):
		return self.site.row("Social Post", self.POST)

	def test_a_caption_alone_is_split_by_the_server(self):
		text = f"{AR} #JarzEgypt\n\n{EN}"
		out = self.call(calendar.post_set, post_id=self.POST, caption=text)
		assert_matches_shape(out, "calendar.post_set")
		r = self.row()
		self.assertEqual((r["caption"], r["caption_ar"], r["caption_en"], r["lang"]), (text, f"{AR} #JarzEgypt", EN, "both"))
		self.assertEqual((out["post"]["lang"], out["post"]["caption_en"]), ("both", EN))

	def test_the_parts_rebuild_the_caption_and_the_checks_read_it(self):
		out = self.call(calendar.post_set, post_id=self.POST, caption_ar=f"{AR} #JarzEgypt", caption_en=EN, lang="both")
		r = self.row()
		self.assertEqual(r["caption"], f"{AR} #JarzEgypt\n\n{EN}")
		self.assertEqual(r["caption_ready"], 1)
		self.assertEqual(out["post"]["caption"], r["caption"])

	def test_a_caption_that_does_not_split_stays_and_keeps_no_stale_parts(self):
		self.call(calendar.post_set, post_id=self.POST, caption_ar=f"{AR} #JarzEgypt", caption_en=EN)
		text = f"{EN}\n\n{AR} #JarzEgypt"
		self.call(calendar.post_set, post_id=self.POST, caption=text)
		r = self.row()
		self.assertEqual(r["caption"], text)
		self.assertFalse(r["caption_ar"] or r["caption_en"])

	def test_a_language_that_contradicts_the_parts_is_refused(self):
		self.refused("VALIDATION", calendar.post_set, post_id=self.POST, lang="ar", caption_ar=AR, caption_en=EN)
		self.refused("VALIDATION", calendar.post_set, post_id=self.POST, lang="fr")

	def test_range_and_get_carry_the_language_fields(self):
		self.call(calendar.post_set, post_id=self.POST, caption_ar=f"{AR} #JarzEgypt", caption_en=EN)
		got = self.call(calendar.post_get, post_id=self.POST)
		assert_matches_shape(got, "calendar.post_get")
		self.assertEqual((got["lang"], got["caption_ar"], got["caption_en"]), ("both", f"{AR} #JarzEgypt", EN))
		rng = self.call(calendar.range, **{"from": "2026-11-01", "to": "2026-12-31"})
		assert_matches_shape(rng, "calendar.range")
		mine = [p for p in rng["posts"] if p["id"] == self.POST]
		self.assertEqual(mine[0]["caption_en"], EN)


class TestOldClientCaptionOnly(CompatBase):
	def test_an_old_post_set_with_only_a_caption_fills_the_split_fields(self):
		text = f"{AR} #JarzEgypt\n\n{EN}"
		status, body = self.post("st/post/set", {"id": "SP-2026-00218", "caption": text})
		self.assertEqual(status, 200, body)
		row = self.site.row("Social Post", "SP-2026-00218")
		self.assertEqual((row["caption"], row["caption_ar"], row["caption_en"], row["lang"]), (text, f"{AR} #JarzEgypt", EN, "both"))


class TestVersions(ServiceBase):
	def test_siblings_langs_and_group_come_back_on_get(self):
		s = self.site
		for name, no, lang in (("PC-00188-v7", 7, "ar"), ("PC-00188-v8", 8, "en")):
			s.add("Studio Version", name=name, piece="PC-00188", version_no=no, kind="static", is_current=0, rating_open=1,
				hidden=0, locked=0, lang=lang, variant_group="PC-00188-g7", langs=lang, creation=datetime(2026, 11, 22, 9, no), modified=datetime(2026, 11, 22))  # fmt: skip
		from jarz_social.services.studio import versions_api

		out = versions_api.get("PC-00188-v7")
		self.assertEqual((out["lang"], out["langs"], out["variant_group"], out["siblings"]), ("ar", "ar", "PC-00188-g7", ["PC-00188-v8"]))
		self.assertEqual(versions_api.get("PC-00188-v1")["siblings"], [])

	def test_add_checks_lang_and_group(self):
		from jarz_social.services.studio import versions_api
		from jarz_social.services.studio.errors import StudioValidationError

		with self.assertRaises(StudioValidationError):
			versions_api._variant_args("PC-00188", None, "fr")
		with self.assertRaises(StudioValidationError):
			versions_api._variant_args("PC-00188", "x" * 141, None)
		self.assertEqual(versions_api._variant_args("PC-00188", " g1 ", "AR"), ("g1", "ar"))
		self.assertEqual(versions_api._variant_args("PC-00188", "", ""), (None, None))
		self.site.add("Studio Version", name="PC-00163-v9", piece="PC-00163", version_no=9, kind="static", variant_group="taken")
		with self.assertRaises(StudioValidationError):
			versions_api._variant_args("PC-00188", "taken", None)


class TestControllers(unittest.TestCase):
	def test_post_controller_rebuilds_and_splits(self):
		from jarz_social.jarz_social.doctype.social_post import social_post as sp_mod

		class Doc(dict):
			def get(self, k, d=None):
				return dict.get(self, k, d)

			def set(self, k, v):
				self[k] = v

		new = Doc(caption="old", caption_ar=AR, caption_en=EN, lang="both")
		sp_mod.SocialPost._reconcile_caption(new, None)
		self.assertEqual(new["caption"], f"{AR}\n\n{EN}")
		old = Doc(caption="x", caption_ar="", caption_en="", lang="both")
		edited = Doc(caption=f"{AR}\n\n{EN}", caption_ar="", caption_en="", lang="both")
		sp_mod.SocialPost._reconcile_caption(edited, old)
		self.assertEqual((edited["caption_ar"], edited["caption_en"]), (AR, EN))

	def test_version_langs_are_derived_on_validate(self):
		from jarz_social.jarz_studio.doctype.studio_version import studio_version as sv

		self.assertTrue(hasattr(sv, "language"))


class TestMigration(ServiceBase):
	def setUp(self):
		super().setUp()
		s = self.site
		self.tmp = tempfile.mkdtemp()
		self.addCleanup(lambda: [os.remove(os.path.join(self.tmp, f)) for f in os.listdir(self.tmp)])
		stacked, ar_only, en_first = f"{AR}\n\n{EN}", AR + " #JarzEgypt", f"{EN}\n\n{AR}"
		for name, cap in (("SP-L1", stacked), ("SP-L2", ar_only), ("SP-L3", en_first), ("SP-L4", None)):
			s.add("Social Post", name=name, studio_channel="Feed reel", status="Draft", caption=cap, modified=datetime(2026, 11, 24))
		s.add("Social Post", name="SP-L5", studio_channel="Feed reel", status="Draft", caption=stacked, caption_ar=AR, modified=datetime(2026, 11, 24))
		for name, no, title, mins, lang in (
			("PC-00188-v20", 20, "Hero shot (AR)", 0, "ar"), ("PC-00188-v21", 21, "Hero shot (EN)", 4, "en"),
			("PC-00188-v22", 22, "Late (AR)", 0, "ar"), ("PC-00188-v23", 23, "Late (EN)", 30, "en"),
		):
			s.add("Studio Version", name=name, piece="PC-00188", version_no=no, kind="static", title=title, is_current=0,
				rating_open=1, hidden=0, locked=0, creation=datetime(2026, 11, 23, 10, mins), modified=datetime(2026, 11, 23))  # fmt: skip
			s.add("Studio Version Media", name=f"VM-{no}", parent=name, parenttype="Studio Version", media="MED-000000170", lang=lang, idx=1)  # fmt: skip

	def run_it(self, dry_run, tag):
		path = os.path.join(self.tmp, f"{tag}.json")
		self.assertEqual(migration.run_language(dry_run=dry_run, report_path=path), path)
		with open(path, encoding="utf-8") as f:
			return json.load(f)

	def snapshot(self):
		return json.dumps({d: self.site.rows(d) for d in ("Social Post", "Studio Version")}, default=str, sort_keys=True)

	def test_dry_run_writes_nothing_but_the_report(self):
		before = self.snapshot()
		rep = self.run_it(True, "dry")
		self.assertEqual(self.snapshot(), before)
		self.assertEqual(rep["mode"], "dry_run")
		b = rep["steps"]["B_captions"]
		self.assertEqual((b["split"], b["needs_human_count"], b["already_done"]), (1, 1, 1))
		self.assertIn(("SP-L2", "single_ar"), [(x["post"], x["status"]) for x in b["samples"]])
		self.assertEqual(b["needs_human"][0]["post"], "SP-L3")
		a = rep["steps"]["A_versions"]
		self.assertEqual(a["groups_count"], 1)
		self.assertEqual(a["pairs_to_confirm"][0]["versions"], ["PC-00188-v22", "PC-00188-v23"])
		self.assertIn("10 minutes", a["pairs_to_confirm"][0]["reason"])

	def test_apply_fills_only_empty_fields_and_a_second_run_changes_nothing(self):
		self.run_it(False, "apply1")
		post = self.site.row("Social Post", "SP-L1")
		self.assertEqual((post["caption"], post["caption_legacy"], post["caption_ar"], post["caption_en"], post["lang"]), (f"{AR}\n\n{EN}", f"{AR}\n\n{EN}", AR, EN, "both"))
		self.assertEqual(self.site.row("Social Post", "SP-L2")["lang"], "ar")
		self.assertFalse(self.site.row("Social Post", "SP-L3").get("caption_legacy"))  # undecided: untouched
		self.assertFalse(self.site.row("Social Post", "SP-L5").get("caption_legacy"))  # already split by a person
		v20, v21 = self.site.row("Studio Version", "PC-00188-v20"), self.site.row("Studio Version", "PC-00188-v21")
		self.assertEqual((v20["langs"], v20["lang"], v21["lang"]), ("ar", "ar", "en"))
		self.assertTrue(v20["variant_group"] and v20["variant_group"] == v21["variant_group"])
		self.assertFalse(self.site.row("Studio Version", "PC-00188-v22").get("variant_group"))
		after = self.snapshot()
		rep = self.run_it(False, "apply2")
		self.assertEqual(self.snapshot(), after)
		b, a = rep["steps"]["B_captions"], rep["steps"]["A_versions"]
		self.assertEqual((b["split"], b["single_ar"], b["single_en"]), (0, 0, 0))
		self.assertEqual((a["groups_count"], a["langs_to_fill"]), (0, 0))

	def test_markers(self):
		self.assertEqual(migration.marker_lang("Hero (AR)"), "ar")
		self.assertEqual(migration.marker_lang("Hero - English"), "en")
		self.assertEqual(migration.marker_lang("عربي Hero"), "ar")
		self.assertIsNone(migration.marker_lang("Hero"))
		self.assertIsNone(migration.marker_lang("Hero AR EN"))
		self.assertEqual(migration.base_key("Hero shot (AR)"), migration.base_key("Hero shot - EN"))


if __name__ == "__main__":
	unittest.main()
