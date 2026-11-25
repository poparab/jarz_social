"""Lines the server writes into a document keep their words key and parameters, so the reader gets them in their own
language later (``services/studio/stored_lines.py``). The English text stored beside them is what it always was."""

from __future__ import annotations

import json
import re
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

import frappe

from jarz_social.api.studio import paid as paid_api
from jarz_social.api.studio import today as today_api
from jarz_social.api.studio import pieces as pieces_api
from jarz_social.api.studio import versions
from jarz_social.services.studio import signals, stored_lines, words
from jarz_social.services.studio.jobs import ads_match, base, caption_check, health, reads72, reconcile, repair, used_check
from jarz_social.services.studio.words import ar as ar_words
from jarz_social.tests.studio import test_api_review as review
from jarz_social.tests.studio._content_world import ROLES, USERS
from jarz_social.tests.studio._paid_world import PaidCase
from jarz_social.tests.studio._stub import FakeDoc
from jarz_social.tests.studio._seed_shoots import FOUNDER
from jarz_social.tests.studio._today_world import TodayBase

ARABIC = re.compile(r"[؀-ۿ]")
NOW = datetime(2026, 11, 25, 12, 0)


def set_lang(site, person_key, lang):
	site.row("Studio Person", person_key)["studio_lang"] = lang
	words.lang.forget()
	frappe.cache().delete_value(f"studio_lang|{site.row('Studio Person', person_key).get('user')}")


class TestPackAndUnpack(unittest.TestCase):
	def test_a_line_is_stored_as_its_english_text_with_key_and_parameters(self):
		text, key, params = stored_lines.pack(words.line("sig.used_mark", title="Reel one"))
		self.assertEqual((text, key), ("Reel one has been used but is still marked New.", "sig.used_mark"))
		self.assertEqual(json.loads(params), {"title": "Reel one"})

	def test_a_plain_string_has_no_key(self):
		self.assertEqual(stored_lines.pack("Gate 1: only 71% tagged."), ("Gate 1: only 71% tagged.", None, None))

	def test_person_written_text_is_stored_without_direction_marks(self):
		made = words.line("piece.sent_back_line", reason="الخط صغير")
		self.assertIn(words.FSI, str(made))  # the English sentence isolates the Arabic reason
		self.assertEqual(stored_lines.pack(made)[0], "Sent back: الخط صغير")

	def test_a_nested_line_survives_the_round_trip(self):
		made = words.line("sig.missing", title="T", channel="Feed reel", when=words.dm_at(datetime(2026, 11, 5, 14, 0)), hours=words.count_hours(5))
		text, key, params = stored_lines.pack(made)
		self.assertEqual(text, "Did not go out: T (Feed reel), planned 05 Nov 14:00, 5 hours ago.")
		back = stored_lines.unpack(key, params, text)
		self.assertEqual(str(back), str(made))
		self.assertIn("5 ساعات", words.render(back, "ar"))
		self.assertIn("05 نوفمبر", words.render(back, "ar"))

	def test_no_key_an_unknown_key_or_parameters_that_do_not_fit_give_the_stored_text(self):
		self.assertEqual(stored_lines.unpack(None, None, "As written"), "As written")
		self.assertEqual(stored_lines.unpack("", "{}", "As written"), "As written")
		self.assertEqual(stored_lines.unpack("sig.no_such_line", "{}", "As written"), "As written")
		self.assertEqual(stored_lines.unpack("sig.used_mark", "{}", "As written"), "As written")  # {title} missing
		self.assertEqual(stored_lines.unpack("sig.used_mark", "not json", "As written"), "As written")
		self.assertEqual(stored_lines.unpack("sig.used_mark", "[1]", "As written"), "As written")

	def test_a_parameter_that_cannot_be_kept_stores_the_text_only(self):
		made = words.line("sig.used_mark", title=datetime(2026, 1, 1))
		self.assertEqual(stored_lines.pack(made)[1:], (None, None))


class TestNoteLines(unittest.TestCase):
	def test_only_the_server_line_is_worded_and_a_persons_lines_stay(self):
		made = words.line("piece.sent_back_line", reason="captions too small")
		note = "Ali: check the music\nSent back: captions too small\nكتبها حد بإيده"
		raw = stored_lines.add_to_map(None, made, note)
		out = stored_lines.render_text(note, raw)
		self.assertEqual(words.render(out, "en").replace(words.FSI, "").replace(words.PDI, ""), note)
		ar = words.render(out, "ar")
		self.assertIn("اترجّعت: ", ar)
		self.assertIn("Ali: check the music", ar)
		self.assertIn("كتبها حد بإيده", ar)
		self.assertNotIn("Sent back", ar)

	def test_a_note_with_no_server_line_comes_back_as_it_is(self):
		self.assertEqual(stored_lines.render_text("Sent back: by hand", None), "Sent back: by hand")
		raw = stored_lines.add_to_map(None, words.line("piece.sent_back_line", reason="x"), "Sent back: x")
		self.assertEqual(stored_lines.render_text("Sent back: y", raw), "Sent back: y")  # edited by a person: no match
		self.assertEqual(stored_lines.render_text("Sent back: x", "not json"), "Sent back: x")

	def test_lines_no_longer_in_the_note_are_dropped_from_the_map(self):
		raw = stored_lines.add_to_map(None, words.line("piece.sent_back_line", reason="a"), "Sent back: a")
		raw = stored_lines.add_to_map(raw, words.line("piece.sent_back_line", reason="b"), "Sent back: b")
		self.assertEqual(list(stored_lines.lines_map(raw)), ["Sent back: b"])


class TestEveryJobLine(unittest.TestCase):
	"""Each line a job stores comes back in English as it was stored and in Arabic from its key."""

	def rows(self):
		slot = NOW - timedelta(hours=4)
		posts = [{"name": "SP-1", "title": "Reel one", "status": "Scheduled", "slot_time": slot, "studio_channel": "Feed reel", "assignee_name": None}]
		actuals = [
			{"name": "instagram:1", "platform": "instagram", "kind": "reel", "posted_at": NOW - timedelta(hours=1), "post": None, "match": ""},
		]
		out = list(reconcile.decide(posts, actuals, NOW, {"missing_after_min": 180, "late_after_min": 120, "drift_days": 7}))
		late_posts = [{**posts[0], "name": "SP-2", "status": "Scheduled", "slot_time": NOW - timedelta(minutes=30)}]
		late_actuals = [{"name": "instagram:2", "platform": "instagram", "kind": "reel", "posted_at": NOW + timedelta(minutes=1), "post": "SP-2", "match": "auto"}]
		out += reconcile.decide(late_posts, late_actuals, NOW, {"missing_after_min": 180, "late_after_min": 5, "drift_days": 7})
		out += used_check.decide_assets([{"name": "A1", "title": "Asset", "status": "New", "used_count": 3, "uses": ["2026-11-01", "2026-11-03"]}], 7)
		out += used_check.decide_pieces(
			[
				{"name": "SP-a", "studio_piece": "PC-1", "studio_channel": "Feed reel", "status": "Scheduled", "slot_time": datetime(2026, 11, 26, 18), "piece_title": "Reel"},
				{"name": "SP-b", "studio_piece": "PC-1", "studio_channel": "Feed reel", "status": "Scheduled", "slot_time": datetime(2026, 11, 27, 18), "piece_title": "Reel"},
			],
			7,
		)
		out += ads_match.signal_rows([{"ad": "AD-1", "ad_name": "reel-x", "n": 2}])
		out += repair.decide(
			[
				{
					"name": "PC-1", "title": "Reel", "stage": "In review", "parked": 0, "archived": 0, "current_version": "V-9",
					"versions": [{"name": "V-1", "version_no": 1, "is_current": 1}, {"name": "V-2", "version_no": 2, "is_current": 0}],
					"posts": [
						{"name": "SP-1", "status": "Scheduled", "studio_version": "V-2", "studio_channel": "Feed reel", "posting_mode": "System", "approval_hash": "a", "content_hash": "b"},
						{"name": "SP-2", "status": "Published", "studio_channel": "Feed reel"},
					],
				},
				{"name": "PC-2", "title": "Static", "stage": "Approved", "parked": 0, "archived": 0, "versions": [], "posts": []},
			],
			[{"name": "M-1", "s3_key": "", "cdn_url": ""}],
		)
		return out

	def test_every_line_has_a_key_and_comes_back_in_both_languages(self):
		rows = self.rows()
		self.assertGreaterEqual(len({r["key"].split(":")[0] for r in rows}), 8)
		seen = set()
		for r in rows:
			text, key, params = stored_lines.pack(r["text"])
			self.assertTrue(key, r["key"])
			seen.add(key)
			line = stored_lines.unpack(key, params, text)
			self.assertEqual(words.render(line, "en").replace(words.FSI, "").replace(words.PDI, ""), text)
			ar = words.render(line, "ar")
			self.assertTrue(ARABIC.search(ar), ar)
			self.assertNotEqual(ar, text)
		self.assertGreaterEqual(len(seen), 8)

	def test_the_english_sentences_are_the_ones_the_jobs_always_wrote(self):
		texts = [stored_lines.pack(r["text"])[0] for r in self.rows()]
		self.assertIn("Did not go out: Reel one (Feed reel), planned 25 Nov 08:00, 4 hours ago.", texts)
		self.assertIn("Posted but not in the plan: instagram reel at 25 Nov 11:00. Match it to a post or ignore it.", texts)
		self.assertIn("Reel one went out 31 minutes late.", texts)
		self.assertIn("Asset was used on 2026-11-01 and again on 2026-11-03: less than 7 days apart.", texts)
		self.assertIn("Asset: used_count is 3 but 2 uses were found.", texts)
		self.assertIn("Asset has been used but is still marked New.", texts)
		self.assertIn("Reel goes to feed on 2026-11-26 and again on 2026-11-27: less than 7 days apart.", texts)
		self.assertIn("reel-x matches 2 synced Meta ads with that name or shares it with another ad. Set its Meta ad id in the plan so its numbers show.", texts)
		self.assertIn("Reel: the current-version flag is wrong (it should be V-2).", texts)
		self.assertIn("Reel: a scheduled post's version is not approved.", texts)
		self.assertIn("Reel: a post went out but the piece is at In review.", texts)
		self.assertIn("Static: the piece is Approved but has no dated post.", texts)
		self.assertIn("A media file has no stored copy (M-1).", texts)

	def test_caption_problems_and_banned_words(self):
		slot = datetime(2026, 11, 26, 18)
		post = {"name": "SP-1", "title": "Reel one", "status": "Scheduled", "slot_time": slot, "studio_channel": "Feed reel", "studio_version": "V-1", "caption": "Cheap start #Jarz", "assignee_name": None}
		banned = [{"word": "cheap", "kind": "word", "exempt_pattern": None, "needs_pattern": None, "reason": ""}]
		[row] = caption_check.decide([post], banned, [{"label": "Carrot Cake", "keywords": ["Carrot"]}], date(2026, 11, 25))
		text, key, params = stored_lines.pack(row["text"])
		self.assertEqual(key, "sig.caption")
		self.assertTrue(text.startswith("Reel one (26 Nov): "))
		self.assertIn("The caption should start in Arabic.", text)
		self.assertIn("Banned words: Cheap.", text)
		ar = words.render(stored_lines.unpack(key, params, text), "ar")
		self.assertIn("الكابشن لازم يبدأ بالعربي.", ar)
		self.assertIn("كلمات ممنوعة: ", ar)
		self.assertNotIn("The caption should", ar)

	def test_the_72_hour_read_lines(self):
		by = {"title": "Reel one"}
		cases = (
			({"not_available": True}, "The numbers of the 72-hour read of Reel one are pulled; the 3-second hold is not available from the API: enter it by hand."),
			({"no_media_id": True}, "The 72-hour read of Reel one could not be fetched (it has no Instagram id): file it by hand."),
			({"tries": 3}, "The 72-hour read of Reel one could not be fetched after 3 tries: file it by hand."),
		)
		for h, english in cases:
			text, key, params = stored_lines.pack(reads72._hand_line(h, by["title"]))
			self.assertEqual(text, english)
			self.assertTrue(ARABIC.search(words.render(stored_lines.unpack(key, params, text), "ar")))

	def test_the_job_health_lines(self):
		item = {"label": "Reconcile", "ended": datetime(2026, 11, 25, 6, 5)}
		text, key, params = stored_lines.pack(words.line("sig.job_stale", label=item["label"], when=words.dm_at(item["ended"])))
		self.assertEqual(text, "Reconcile: has not run since 25 Nov 06:05 (more than twice its interval).")
		self.assertIn("ماشتغلش من 25 نوفمبر، 06:05", words.render(stored_lines.unpack(key, params, text), "ar"))
		for line, english in (
			(words.line("sig.job_ok", label="Reconcile", summary=words.line("sig.nothing_to_do")), "Reconcile: ok (nothing to do)"),
			(words.line("sig.job_failed", label="Reconcile", detail=words.line("sig.see_error_log")), "Reconcile: failed. see Error Log"),
		):
			self.assertEqual(stored_lines.pack(line)[0], english)

	def test_a_signal_row_written_by_a_job_carries_both(self):
		[row] = used_check.decide_assets([{"name": "A1", "title": "Asset", "status": "New", "used_count": 1, "uses": ["2026-11-01"]}], 7)
		values = base.text_values(row["text"])
		self.assertEqual(values["text"], "Asset has been used but is still marked New.")
		self.assertEqual((values["text_key"], json.loads(values["text_params_json"])), ("sig.used_mark", {"title": "Asset"}))
		self.assertEqual(base.text_values("Plain")["text_key"], None)

	def test_the_arabic_lines_are_short_and_use_western_digits(self):
		for key, text in ar_words.TEXT.items():
			if key.startswith("sig."):
				self.assertFalse(re.search(r"[٠-٩]", text), key)


class TestSignalsAreReadInTheReadersLanguage(PaidCase):
	SIG = dict(section="paid", src="jobs-used", ids_json="[]", owner_name="Abdelrahman", resolved=0)

	def setUp(self):
		super().setUp()
		self.site.validators["Studio Signal"] = lambda doc: None if doc.name else setattr(doc, "name", signals.signal_name(doc.signal_date, doc.section, doc.src, doc.signal_key))
		p = mock.patch.object(FakeDoc, "update", lambda doc, values: [doc.set(k, v) for k, v in values.items()] and None, create=True)
		p.start()
		self.addCleanup(p.stop)

	def write(self, *rows):
		base.write_signals("jobs-used", [{"section": "paid", **r} for r in rows], date(2026, 11, 25))

	def overview(self, lang):
		set_lang(self.site, "abdelrahman", lang)
		self.addCleanup(words.lang.forget)
		out = self.call(paid_api.overview)
		self.assertIsNone(self.site.error)
		return {s["key"]: s["text"] for s in out["stop_signs"]}

	def test_written_by_the_server_read_as_arabic_and_as_english(self):
		self.write({"key": "mark:A1", "level": "stop", "text": words.line("sig.used_mark", title="Asset"), "owner": "Abdelrahman", "ids": {"asset": "A1"}})
		stored = self.site.row("Studio Signal", "2026-11-25:paid:jobs-used:mark:A1")
		self.assertEqual(stored["text"], "Asset has been used but is still marked New.")
		self.assertEqual(stored["text_key"], "sig.used_mark")
		en, ar = self.overview("en"), self.overview("ar")
		self.assertEqual(en["mark:A1"], stored["text"])
		self.assertIn("اتستخدم", ar["mark:A1"])
		self.assertNotIn("has been used", ar["mark:A1"])
		self.assertEqual(self.overview(""), en)  # no language set reads English

	def test_a_row_without_a_key_an_unknown_key_and_clauses_written_by_claude_stay_as_stored(self):
		self.site.add("Studio Signal", name="old", signal_date=date(2026, 11, 25), signal_key="old", level="stop", text="Gate 1: only 71% tagged.", **self.SIG)
		self.site.add("Studio Signal", name="odd", signal_date=date(2026, 11, 25), signal_key="odd", level="stop", text="Stored text", text_key="sig.gone", text_params_json="{}", **self.SIG)
		self.site.add("Studio Signal", name="bad", signal_date=date(2026, 11, 25), signal_key="bad", level="stop", text="Stored again", text_key="sig.used_mark", text_params_json="{}", **self.SIG)
		for lang in ("en", "ar"):
			got = self.overview(lang)
			self.assertEqual((got["old"], got["odd"], got["bad"]), ("Gate 1: only 71% tagged.", "Stored text", "Stored again"), lang)

	def test_claude_writing_over_a_server_row_clears_its_key(self):
		from jarz_social.services.studio import service_bulk

		self.write({"key": "mark:A1", "level": "stop", "text": words.line("sig.used_mark", title="Asset"), "owner": "Abdelrahman"})
		service_bulk.signals_write("jobs-used", "2026-11-25", "paid", [{"key": "mark:A1", "level": "stop", "text": "Claude says look at A1", "owner_name": "Abdelrahman"}])
		row = self.site.row("Studio Signal", "2026-11-25:paid:jobs-used:mark:A1")
		self.assertEqual((row["text"], row.get("text_key"), row.get("text_params_json")), ("Claude says look at A1", None, None))
		self.assertEqual(self.overview("ar")["mark:A1"], "Claude says look at A1")

	def test_a_rerun_with_a_new_line_replaces_the_key_and_a_plain_rerun_clears_it(self):
		self.write({"key": "k", "level": "warn", "text": words.line("sig.used_mark", title="A"), "owner": "Ali"})
		self.write({"key": "k", "level": "warn", "text": words.line("sig.used_mark", title="B"), "owner": "Ali"})
		row = self.site.row("Studio Signal", "2026-11-25:paid:jobs-used:k")
		self.assertEqual(json.loads(row["text_params_json"]), {"title": "B"})
		self.write({"key": "k", "level": "warn", "text": "A plain sentence", "owner": "Ali"})
		row = self.site.row("Studio Signal", "2026-11-25:paid:jobs-used:k")
		self.assertEqual((row["text"], row["text_key"], row["text_params_json"]), ("A plain sentence", None, None))

	def test_the_compat_reads_see_the_stored_english_text_only(self):
		"""The old-API routes read the stored fields and never the key (the signal text is not served there; the note is)."""
		import inspect

		from jarz_social.services.studio.compat import docs, reads
		from jarz_social.services.studio.compat.translate import piece as piece_t
		from jarz_social.services.studio.compat.translate._c import Ctx

		for mod in (docs, reads, piece_t):
			self.assertNotIn("stored_lines", inspect.getsource(mod))
		note = "Sent back: captions too small"
		doc = {"name": "P1", "legacy_id": "cx-1", "format": "reel", "note": note, "note_lines_json": json.dumps({note: {"key": "piece.sent_back_line", "params": {"reason": "captions too small"}}})}
		self.assertEqual(piece_t.piece_row(doc, Ctx())["note"], note)


class TestTodayWarnings(TodayBase):
	def titles(self, lang):
		self.as_(FOUNDER)
		set_lang(self.site, "abdelrahman", lang)
		self.addCleanup(words.lang.forget)
		out = today_api.get()
		self.assertIsNone(self.site.error)
		return [l["title"] for b in out["blocks"] if b["key"] in ("warnings", "advice") for l in b["lines"]]

	def test_a_server_signal_on_today_is_worded_for_the_reader_and_the_rest_stays(self):
		self.site.add("Studio Signal", name="2026-11-25:signals:jobs-used:mark:A1", signal_date=date(2026, 11, 25), section="signals", src="jobs-used", signal_key="mark:A1", level="warn", text="Asset has been used but is still marked New.", text_key="sig.used_mark", text_params_json='{"title": "Asset"}', owner_name="Abdelrahman", resolved=0)  # fmt: skip
		en, ar = self.titles("en"), self.titles("ar")
		self.assertIn("Asset has been used but is still marked New.", en)
		self.assertIn("Gate 1: only 71% of orders are tagged.", en)
		self.assertTrue(any("اتستخدم" in t for t in ar), ar)
		self.assertIn("Gate 1: only 71% of orders are tagged.", ar)  # no key: as stored
		self.assertIn("Two ads are under 185 EGP.", ar)  # written by Claude: as written


class TestSentBackNote(review.ReviewCase):
	def lang(self, lang):
		set_lang(self.site, "abdelrahman", lang)
		self.addCleanup(words.lang.forget)

	def test_the_note_is_stored_in_english_and_read_in_the_readers_language(self):
		self.call(versions.fix, version_id=review.V188, reason="Recut the opening", request_id=self.rid())
		row = self.piece()
		self.assertIn("Sent back: Recut the opening", row["note"])
		self.assertEqual(list(stored_lines.lines_map(self.site.row("Studio Piece", review.P188)["note_lines_json"])), ["Sent back: Recut the opening"])
		self.lang("en")
		en = self.call(pieces_api.get, piece_id=review.P188)["note"]
		self.assertEqual(str(en).replace(words.FSI, "").replace(words.PDI, ""), self.site.row("Studio Piece", review.P188)["note"])
		self.lang("ar")
		ar = self.call(pieces_api.get, piece_id=review.P188)["note"]
		self.assertIn("اترجّعت: ", ar)
		self.assertIn("Recut the opening", ar)
		self.assertNotIn("Sent back", ar)

	def test_an_old_note_with_no_map_reads_as_stored(self):
		self.site.row("Studio Piece", review.P188)["note"] = "Sent back: old line"
		self.lang("ar")
		self.assertEqual(self.call(pieces_api.get, piece_id=review.P188)["note"], "Sent back: old line")


if __name__ == "__main__":
	unittest.main()
