"""Two lines that used to be English only now read in the reader's language: the machine gate's check details (computed at
read time) and the "Missed" error of a post. The English stays byte for byte what it was; what a person or Claude wrote
(a stored attestation's detail) is never translated."""

from __future__ import annotations

import re
import unittest
from unittest import mock

from jarz_social.services.studio import gate, pieces_api, stored_lines, words
from jarz_social.services.studio.publish import schedule
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.tests.studio import _facts as F

ARABIC = re.compile(r"[؀-ۿ]")


def checks(**over):
	f = F.facts(**over)
	rep = gate.gate_report(f["version"], f)
	return {c["key"]: c for c in rep["checks"]}, rep


def wire(rep):
	return pieces_api.gate_wire(rep)


def en(x):
	return words.plain(x)


def ar(x):
	return words.render(x, "ar")


class TestGateDetails(unittest.TestCase):
	def detail(self, key, **over):
		c, _ = checks(**over)
		self.assertFalse(c[key]["ok"], key)
		return c[key]["detail"]

	def both(self, key, english, **over):
		d = self.detail(key, **over)
		self.assertIsInstance(d, words.Line, key)
		self.assertEqual(en(d), english)
		self.assertEqual(str(d), english)  # everything that compares or joins the text still sees English
		self.assertRegex(ar(d), ARABIC)
		self.assertNotRegex(ar(d), r"[{}]")
		return d

	def test_an_attestation_that_was_never_made_or_was_made_on_an_older_file(self):
		self.both("voice_en", "Not checked yet.", attestations=F.attestations(voice_en=None))
		d = self.both("facts", "Checked on an older file or caption; check again.", attestations=F.attestations(facts={"caption_hash": "000000000000"}))
		self.assertEqual(ar(d), "اتفحص على ملف أو كابشن أقدم؛ افحصه تاني.")

	def test_what_a_person_or_claude_wrote_stays_as_written(self):
		d = self.detail("type", attestations=F.attestations(type={"ok": 0, "detail": "The rim is cut off at 0:03."}))
		self.assertNotIsInstance(d, words.Line)
		self.assertEqual((d, ar(d)), ("The rim is cut off at 0:03.", "The rim is cut off at 0:03."))

	def test_no_version_and_a_file_nobody_read(self):
		c, _ = checks(version=None)
		self.assertEqual(en(c["file"]["detail"]), "No version on the piece yet.")
		self.assertRegex(ar(c["file"]["detail"]), ARABIC)
		self.both("read", "The creative reader has not read PC-00001-v1.", reading=None)

	def test_banned_words_and_claims(self):
		piece = F.piece(own_text="the best jar, nut free")
		c, _ = checks(piece=piece)
		self.assertEqual(en(c["banned"]["detail"]), "Found: best (own text)")
		self.assertTrue(ar(c["banned"]["detail"]).startswith("لقينا: "))
		self.assertEqual(en(c["claims"]["detail"]), 'Says: "nut content" (HOLD)')
		self.assertTrue(ar(c["claims"]["detail"]).startswith("بيقول: "))

	def test_the_caption_checks(self):
		f = F.facts(posts=[F.post(caption="")])
		rep = gate.gate_report(f["version"], f)
		c = {x["key"]: x for x in rep["checks"]}
		self.assertEqual(en(c["caption"]["detail"]), "No caption on the post SP-1.")
		f = F.facts(posts=[])
		c = {x["key"]: x for x in gate.gate_report(f["version"], f)["checks"]}
		self.assertEqual(en(c["caption"]["detail"]), "No dated post to carry a caption.")
		f = F.facts(posts=[F.post(caption="Mango time\n#Jarz " + " ".join(f"#t{i}" for i in range(6)) + " 🔥🔥🔥")])
		c = {x["key"]: x for x in gate.gate_report(f["version"], f)["checks"]}
		self.assertEqual(en(c["arabic_first"]["detail"]), "The caption must open in Arabic.")
		self.assertEqual(en(c["jarzegypt"]["detail"]), "Add #JarzEgypt.")
		self.assertEqual(en(c["format"]["detail"]), "7 hashtags, 3 emojis.")
		for k in ("caption", "arabic_first", "jarzegypt", "format"):
			self.assertRegex(ar(c.get(k, {"detail": "ا"})["detail"]) if c.get(k, {}).get("detail") else "ا", ARABIC)
		self.assertEqual(ar(c["format"]["detail"]), "7 هاشتاج، 3 إيموجي.")

	def test_ad_copy_of_a_paid_only_piece(self):
		f = F.facts(piece=F.piece(use="Paid only", ad_copy=""), posts=[])
		c = {x["key"]: x for x in gate.gate_report(f["version"], f)["checks"]}
		self.assertEqual(en(c["ad_copy"]["detail"]), "Write the primary text and headlines into the piece's ad copy.")
		self.assertRegex(ar(c["ad_copy"]["detail"]), ARABIC)

	def test_the_sell_verdict(self):
		d = self.both("sell", "Latest verdict: none", verdict=None)
		self.assertEqual(ar(d), f"آخر verdict: {words.FSI}none{words.PDI}")  # the English token is isolated
		self.both("sell", "Latest verdict: FIX final (stale)", verdict={"phase": "final", "verdict": "FIX", "stale": 1})

	def test_the_wire_keeps_its_shape_and_words_the_fails_too(self):
		_, rep = checks(attestations=F.attestations(voice_en=None), verdict=None)
		out = wire(rep)
		self.assertEqual(sorted(out), ["caption_hash", "checks", "fails", "ok", "version_id"])
		self.assertEqual(sorted(out["checks"][0]), ["detail", "key", "label", "ok"])
		bad = {c["key"]: c for c in out["checks"] if not c["ok"]}
		self.assertEqual(en(bad["voice_en"]["detail"]), "Not checked yet.")
		self.assertEqual(en(out["fails"][0]), "Final sell-judge RUN: Latest verdict: none")
		self.assertIn("Human voice gate (English): Not checked yet.", [str(f) for f in out["fails"]])
		localized = words.localize(out, "ar")
		self.assertEqual(
			[c["detail"] for c in localized["checks"] if c["key"] == "voice_en"], ["لسه ما اتفحصش."]
		)
		self.assertTrue(any("لسه ما اتفحصش." in f for f in localized["fails"]))
		self.assertTrue(all(isinstance(c["detail"], (str, type(None))) for c in localized["checks"]))
		self.assertNotIn("detail", {k for k in out if k != "checks"})

	def test_a_passing_gate_has_no_fails_and_the_server_adds_no_detail(self):
		rep = checks()[1]
		out = wire(rep)
		self.assertTrue(out["ok"])
		self.assertEqual(out["fails"], [])
		for c in out["checks"]:
			self.assertNotIsInstance(c["detail"], words.Line, c["key"])  # only a failing check has a server-made detail

	def test_the_problem_messages_of_the_gate_stay_the_english_they_were(self):
		f = F.facts(attestations=F.attestations(voice_en=None))
		msgs = [p["message"] for p in gate.gate_check(f["version"], f)]
		self.assertEqual(msgs, ["Human voice gate (English): Not checked yet."])
		self.assertIs(type(msgs[0]), str)


class TestMissedError(unittest.TestCase):
	def test_the_stored_line_is_recognised_and_worded_for_the_reader(self):
		stored = "Missed: the slot was more than 3 h ago, so it was not posted. Move its slot to send it."
		line = stored_lines.recognise(stored)
		self.assertIsInstance(line, words.Line)
		self.assertEqual((en(line), str(line)), (stored, stored))
		self.assertEqual(ar(line), "فات الميعاد: عدّت أكتر من 3 ساعة على الميعاد فمانزلش. انقل الميعاد عشان يتبعت.")
		self.assertEqual(en(stored_lines.recognise("Missed: the slot was more than 1.5 h ago, so it was not posted. Move its slot to send it.")).split(" than ")[1][:5], "1.5 h")

	def test_what_the_scheduler_stores_is_what_is_recognised(self):
		frappe = mock.MagicMock()
		frappe.db.get_value.return_value = {"status": "Scheduled"}
		with mock.patch.object(schedule, "frappe", frappe), mock.patch.object(schedule.resume, "write_log"), mock.patch.object(schedule, "tell"):
			schedule.mark_missed("SP-1", 3)
			schedule.mark_missed("SP-1", 1.5)
		texts = [c.args[2]["last_error"] for c in frappe.db.set_value.call_args_list]
		self.assertEqual(len(texts), 2)
		for text in texts:
			line = stored_lines.recognise(text)
			self.assertIsInstance(line, words.Line, text)
			self.assertEqual(str(line), text)  # the stored English never changes
			self.assertRegex(ar(line), ARABIC)

	def test_any_other_error_stays_as_it_is(self):
		for text in ("Graph error 190: token expired", "Missed: something else", "", None):
			self.assertEqual(stored_lines.recognise(text), text)
		self.assertNotIsInstance(stored_lines.recognise("Graph error 190: token expired"), words.Line)

	def test_the_post_on_the_wire_carries_the_worded_line(self):
		row = {"name": "SP-1", "status": "Failed", "studio_fail_kind": "Missed", "slot_time": "2026-11-25 10:00:00",
		       "last_error": "Missed: the slot was more than 3 h ago, so it was not posted. Move its slot to send it."}
		out = post_wire.post(row, summary={"id": "SP-1"}, files=[], frames=[], version_brief=None, checks=[], caption_problems=[], reads=[])
		self.assertIsInstance(out["last_error"], words.Line)
		self.assertEqual(str(out["last_error"]), row["last_error"])
		self.assertEqual(words.localize(out, "ar")["last_error"], "فات الميعاد: عدّت أكتر من 3 ساعة على الميعاد فمانزلش. انقل الميعاد عشان يتبعت.")
		self.assertEqual(words.localize(out, "en")["last_error"], row["last_error"])
		row["last_error"] = "Graph error 190: token expired"
		self.assertEqual(post_wire.post(row, summary={}, files=[], frames=[], version_brief=None, checks=[], caption_problems=[], reads=[])["last_error"], "Graph error 190: token expired")
		row["last_error"] = ""
		self.assertIsNone(post_wire.post(row, summary={}, files=[], frames=[], version_brief=None, checks=[], caption_problems=[], reads=[])["last_error"])


if __name__ == "__main__":
	unittest.main()
