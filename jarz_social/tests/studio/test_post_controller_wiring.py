"""Site-less wiring tests: the Social Post and Studio Actual controllers call the pure rules."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.jarz_social.doctype.social_post import social_post as sp_mod  # noqa: E402
from jarz_social.jarz_studio.doctype.studio_actual import studio_actual as sa_mod  # noqa: E402


class _Post(dict):
	"""Just enough of a Document for the controller helpers: .get, attributes, set, is_new."""

	def __getattr__(self, k):
		return self.get(k)

	def __setattr__(self, k, v):
		self[k] = v

	def set(self, k, v):
		self[k] = v

	def is_new(self):
		return not self.get("name")


def _post(**over):
	base = dict(
		studio_piece="PC-1",
		studio_version="PC-1-v1",
		studio_channel="Feed reel",
		posting_mode="By system",
		assignee_team="",
		skip_reason="",
		posted_how="",
		assets=[],
		name="SP-1",
	)
	base.update(over)
	post = _Post(base)
	post["_rebuild_assets_from_version"] = lambda: None
	post["_labels_from_piece"] = lambda: None  # its own tests below
	post["_what_it_is_changed"] = lambda before, old, new: sp_mod.SocialPost._what_it_is_changed(post, before, old, new)
	return post


def _db(version_outcome="Approved", version_piece="PC-1", fmt="reel", use="Feed only"):
	def get_value(doctype, name, fields=None, as_dict=False):
		if doctype == "Studio Version":
			return {"piece": version_piece, "review_outcome": version_outcome}
		if doctype == "Studio Piece":
			return {"format": fmt, "use": use}
		return None

	return get_value


class SocialPostStudioErrorsTests(unittest.TestCase):
	def _errors(self, post, old="Checked", new="Scheduled", **db):
		with patch.object(sp_mod.frappe.db, "get_value", side_effect=_db(**db)):
			return sp_mod.SocialPost._studio_errors(post, old, new)

	def test_a_channel_that_no_longer_fits_its_piece_never_blocks_closing_or_an_unrelated_save(self):
		post = _post(studio_channel="Feed reel")
		before = _Post(dict(post))
		bad = dict(use="Trial + paid")
		with patch.object(sp_mod.frappe.db, "get_value", side_effect=_db(**bad)):
			self.assertEqual(sp_mod.SocialPost._studio_errors(post, "Scheduled", "Scheduled", before), [])
			post["skip_reason"] = "Old plan"
			self.assertEqual(sp_mod.SocialPost._studio_errors(post, "Scheduled", "Cancelled", before), [])
			post["skip_reason"] = ""
			self.assertTrue(sp_mod.SocialPost._studio_errors(post, "Draft", "Checked", before))  # entering asks again
			moved = _post(studio_channel="Feed static")
			self.assertTrue(sp_mod.SocialPost._studio_errors(moved, "Scheduled", "Scheduled", before))  # channel changed

	def test_approved_version_schedules(self):
		self.assertEqual(self._errors(_post()), [])

	def test_unapproved_version_blocks_a_system_post(self):
		self.assertTrue(self._errors(_post(), version_outcome=""))

	def test_hand_posted_story_does_not_need_review(self):
		post = _post(studio_channel="Story", posting_mode="By hand")
		self.assertEqual(self._errors(post, version_outcome="", fmt="story", use="Stories only"), [])

	def test_wrong_piece_and_bad_channel(self):
		self.assertTrue(self._errors(_post(), version_piece="PC-2"))
		self.assertTrue(self._errors(_post(studio_channel="Feed static")))

	def test_a_hand_post_naming_claude_is_refused_when_new_or_changed_but_not_for_an_unrelated_edit(self):
		post = _post(posting_mode="By hand", assignee_team="claude", studio_channel="Feed static", studio_piece="PC-1")
		with patch.object(sp_mod.frappe.db, "get_value", side_effect=_db(fmt="static", use="Feed only", version_outcome="Approved")):
			new = sp_mod.SocialPost._studio_errors(post, "Draft", "Draft", None)  # a new post
			same = sp_mod.SocialPost._studio_errors(post, "Draft", "Draft", _Post(posting_mode="By hand", assignee_team="claude"))
			changed = sp_mod.SocialPost._studio_errors(post, "Draft", "Draft", _Post(posting_mode="By system", assignee_team="claude"))
		self.assertEqual(new, ["This post is posted by hand, and Claude does not post by hand. Choose the person who posts it."])
		self.assertEqual(same, [])
		self.assertEqual(changed, new)

	def test_post_without_studio_links_is_ignored(self):
		old_post = _post(studio_piece=None, studio_version=None, studio_channel=None)
		self.assertEqual(self._errors(old_post, version_outcome=""), [])

	def test_cancel_needs_a_reason(self):
		self.assertTrue(self._errors(_post(), old="Draft", new="Cancelled"))
		self.assertEqual(self._errors(_post(skip_reason="not needed"), old="Draft", new="Cancelled"), [])


class SocialPostPrepareTests(unittest.TestCase):
	def test_channel_sets_post_fields(self):
		post = _post(studio_version=None, studio_channel="Trial reel → feed", name=None)
		with patch.object(sp_mod.frappe.db, "get_value", side_effect=_db()), patch.object(sp_mod.frappe.db, "exists", return_value=None):
			sp_mod.SocialPost._studio_prepare(post, None)
		self.assertEqual((post["post_type"], post["trial_reel"], post["share_to_feed"]), ("Reel", 1, 0))
		self.assertEqual(post["graduation_flag"], "Graduate")

	def test_graduation_flag_is_left_alone_when_channel_unchanged(self):
		post = _post(studio_version=None, studio_channel="Trial reel → feed", graduation_flag="Not selected")
		before = _Post(studio_channel="Trial reel → feed")
		with patch.object(sp_mod.frappe.db, "get_value", side_effect=_db()), patch.object(sp_mod.frappe.db, "exists", return_value=None):
			sp_mod.SocialPost._studio_prepare(post, before)
		self.assertEqual(post["graduation_flag"], "Not selected")

	def test_empty_legacy_id_becomes_null_and_old_posts_are_untouched(self):
		post = _Post(name="SP-9", legacy_id="", post_type="Story", trial_reel=0, assets=[])
		sp_mod.SocialPost._studio_prepare(post, None)
		self.assertIsNone(post["legacy_id"])
		self.assertEqual(post["post_type"], "Story")

	def test_piece_is_filled_from_the_version(self):
		post = _post(studio_piece=None, studio_channel="")
		with patch.object(sp_mod.frappe.db, "get_value", return_value="PC-7"):
			sp_mod.SocialPost._studio_prepare(post, None)
		self.assertEqual(post["studio_piece"], "PC-7")


class SocialPostLabelsAndLanguageTests(unittest.TestCase):
	"""A post takes persona and situation from its piece when empty; a bilingual version sends one language."""

	def _labels(self, post, piece, importing=False):
		with patch.object(sp_mod.frappe.db, "get_value", return_value=piece) as gv, patch.object(
			sp_mod.flags, "importing", return_value=importing
		):
			sp_mod.SocialPost._labels_from_piece(post)
		return gv

	def test_empty_labels_come_from_the_piece(self):
		post = _post(channel="Story", persona="", situation=None)
		self._labels(post, {"persona": "household", "situation": "family evening"})
		self.assertEqual((post["persona"], post["situation"]), ("household", "family evening"))

	def test_a_post_keeps_its_own_labels(self):
		post = _post(persona="self", situation="")
		self._labels(post, {"persona": "household", "situation": "guests"})
		self.assertEqual((post["persona"], post["situation"]), ("self", "guests"))

	def test_full_labels_do_not_read_the_piece_and_import_is_left_alone(self):
		post = _post(persona="self", situation="desk")
		self.assertFalse(self._labels(post, {"persona": "household"}).called)
		post = _post(persona="", situation="")
		self._labels(post, {"persona": "household", "situation": "x"}, importing=True)
		self.assertEqual((post["persona"], post["situation"]), ("", ""))

	def test_a_piece_with_no_labels_leaves_the_post_empty(self):
		post = _post(persona="", situation="")
		self._labels(post, {"persona": "", "situation": None})
		self.assertEqual((post["persona"], post["situation"]), ("", ""))

	def _rebuild(self, lang, version_rows, media_lang=None):
		post = _post(studio_channel="Feed static", studio_lang=lang, assets=[{"url": "old"}])
		post["append"] = lambda field, row: post[field].append(row)
		media = {
			n: {"name": n, "kind": "image", "feed_url": "", "cdn_url": f"https://c/{n}.jpg"}
			for n in [r["media"] for r in version_rows]
		}

		def get_value(doctype, name, fields=None, as_dict=False):
			if doctype == "Studio Media" and fields == "lang":
				return (media_lang or {}).get(name)
			return media.get(name)

		with patch.object(sp_mod.frappe, "get_all", return_value=[sp_mod.frappe._dict(r) for r in version_rows]), patch.object(
			sp_mod.frappe.db, "get_value", side_effect=get_value
		):
			sp_mod.SocialPost._rebuild_assets_from_version(post)
		return [a["studio_media"] for a in post["assets"]]

	def test_bilingual_static_sends_arabic_by_default(self):
		rows = [{"media": "M-EN", "lang": "en"}, {"media": "M-AR", "lang": "ar"}]
		self.assertEqual(self._rebuild(None, rows), ["M-AR"])
		self.assertEqual(self._rebuild("", rows), ["M-AR"])

	def test_the_post_can_name_english(self):
		rows = [{"media": "M-EN", "lang": "en"}, {"media": "M-AR", "lang": "ar"}]
		self.assertEqual(self._rebuild("en", rows), ["M-EN"])

	def test_language_falls_back_to_the_media_row(self):
		rows = [{"media": "M-EN", "lang": ""}, {"media": "M-AR", "lang": None}]
		self.assertEqual(self._rebuild(None, rows, media_lang={"M-EN": "en", "M-AR": "ar"}), ["M-AR"])

	def test_one_language_version_is_sent_whole(self):
		rows = [{"media": "M-1", "lang": "ar"}, {"media": "M-2", "lang": "ar"}, {"media": "M-3", "lang": "ar"}]
		self.assertEqual(self._rebuild("en", rows), ["M-1", "M-2", "M-3"])


class StudioActualTests(unittest.TestCase):
	def test_autoname(self):
		doc = _Post(platform="instagram", ext_id="179")
		sa_mod.StudioActual.autoname(doc)
		self.assertEqual(doc["name"], "instagram:179")

	def test_validate_match_rules(self):
		with self.assertRaises(sa_mod.frappe.ValidationError):
			sa_mod.StudioActual.validate(_Post(match="ignored", post="SP-1"))
		with self.assertRaises(sa_mod.frappe.ValidationError):
			sa_mod.StudioActual.validate(_Post(match="auto", post=None))
		doc = _Post(match="", post="SP-1")
		sa_mod.StudioActual.validate(doc)
		self.assertEqual(doc["match"], "hand")


if __name__ == "__main__":
	unittest.main()
