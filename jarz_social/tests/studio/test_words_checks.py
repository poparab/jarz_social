"""The calendar check lines R1 to R9, the gate's problem lines on a read and the caption checks come out in the reader's
language (``words`` keys ``chk.*``, ``gate.*``, ``pub.*``, ``cap.*``); English stays as it was, word for word."""

from __future__ import annotations

import re
import unittest

from jarz_social.api.studio import calendar
from jarz_social.services.studio import approval, calendar_checks as c, derived, gate, lifecycle, words
from jarz_social.tests.studio.contract import assert_matches_shape
from jarz_social.tests.studio.test_api_calendar_drift import Base as DriftBase
from jarz_social.tests.studio.test_calendar_checks import FLAVOURS, facts, item, launch, show
from jarz_social.tests.studio.test_words import set_lang

ARABIC = re.compile(r"[؀-ۿ]")
BRACES = re.compile(r"[{}]")


def by_code(rows, code):
	return [r for r in rows if r["code"] == code]


def en(line):
	return words.plain(line)


def ar(line):
	return words.render(line, "ar")


class TestEnglishIsUnchanged(unittest.TestCase):
	"""The English of every check, written out in full as the old free strings made it."""

	def one(self, code, it, **kw):
		rows = by_code(c.run_checks(facts([it], **kw)), code)
		self.assertEqual(len(rows), 1, rows)
		self.assertIsInstance(rows[0]["message"], words.Line)
		return str(rows[0]["message"])

	def test_r1_before_the_launch_and_with_no_launch_date(self):
		it = item(date="2026-11-25", time="20:00", title="Mango is here", shown_text=["mango"])
		self.assertEqual(
			self.one("R1", it, launches=[launch()]),
			'The post "Mango is here" names Mango Cheesecake but is dated Wed 25 Nov; Mango Cheesecake launches Thu 26 Nov at 12:00. '
			"Move it to launch day after 12:00 or later, or make it a tease that does not say the flavour.",
		)
		on_day = item(date="2026-11-26", time="09:00", title="Mango is here", shown_text=["mango"])
		self.assertEqual(
			self.one("R1", on_day, launches=[launch()]),
			'The post "Mango is here" names Mango Cheesecake but is dated Thu 26 Nov at 09:00; Mango Cheesecake launches Thu 26 Nov at 12:00. '
			"Move it to launch day after 12:00 or later, or make it a tease that does not say the flavour.",
		)
		self.assertEqual(
			self.one("R1", item(title="Apple", shown_text=["apple pie"])),
			'The post "Apple" names Apple Pie, which has no launch date yet. Give Apple Pie a launch record first, or take the name out.',
		)
		story = item(kind="story", title="Story one", shown_text=["apple pie"])
		self.assertTrue(self.one("R1", story).startswith('The story "Story one" names Apple Pie'))

	def test_r2_paused_and_disabled_with_and_without_a_return_date(self):
		it = item(title="Carrot day", shown_text=["carrot"])
		self.assertEqual(
			self.one("R2", it),
			'The post "Carrot day" names or shows Carrot Cake, which is paused right now. Take it out, or add a launch record for its return first.',
		)
		back = launch(id="L-c", flavour_id="carrot", date="2026-12-05", stage="teasing")
		self.assertEqual(
			self.one("R2", it, launches=[back]),
			'The post "Carrot day" names or shows Carrot Cake, which is paused right now (back on Sat 5 Dec). '
			"Take it out, or add a launch record for its return first.",
		)
		off = {**FLAVOURS, "carrot": {**FLAVOURS["carrot"], "status": "disabled"}}
		self.assertIn("which is disabled right now.", self.one("R2", it, flavours=off))

	def test_r3_hold_and_retired(self):
		it = item(title="Thaw", copy_text=["thaw it"])
		claim = {"id": "t", "status": "HOLD", "label": "thawing", "keywords": ["thaw"]}
		self.assertEqual(
			self.one("R3", it, claims=[claim]),
			'The post "Thaw" says something about "thawing", which is on HOLD in the facts registry. Take it out.',
		)
		self.assertEqual(
			self.one("R3", it, claims=[{**claim, "status": "RETIRED"}]),
			'The post "Thaw" says something about "thawing", which is retired in the facts registry. Take it out.',
		)

	def test_r4_a_price_outside_the_catalogue(self):
		it = item(title="Price", shows=[show(prices=[170])])
		self.assertEqual(
			self.one("R4", it, prices=[480, 120, 160]),
			'The post "Price" shows the price 170 EGP, which is not in the catalogue (120, 160, 480). '
			"Fix the picture, or add the price to the catalogue.",
		)

	def test_r5_a_crowded_day_warns_and_blocks(self):
		def day(n):
			return [item(post=f"SP-{i}", date="2026-11-27", time=f"{9 + i}:00".zfill(5), channel="Feed static", title=f"Post {i}") for i in range(n)]

		(warn,) = by_code(c.run_checks(facts(day(3))), "R5")
		self.assertEqual(
			str(warn["message"]),
			"3 feed posts are planned on Fri 27 Nov (Post 0, Post 1, Post 2). The feed runs 1 to 2 a day; move one.",
		)
		(block,) = by_code(c.run_checks(facts(day(4))), "R5")
		self.assertEqual(
			str(block["message"]),
			"4 feed posts are planned on Fri 27 Nov (Post 0, Post 1, Post 2, Post 3). "
			"The feed runs 1 to 2 a day, never more than 3; move at least 1.",
		)

	def test_r6_the_same_piece_twice_in_a_family(self):
		a = item(post="SP-A", date="2026-11-27", title="One", piece="PC-1")
		b = item(post="SP-B", date="2026-12-03", title="Two", piece="PC-1")
		(row,) = by_code(c.run_checks(facts([a, b])), "R6")
		self.assertEqual(
			str(row["message"]),
			'The post "Two" is booked in the same channel (feed) on Fri 27 Nov and again on Thu 3 Dec, less than 14 days apart. '
			"Use a different piece, or move one.",
		)

	def test_r7_date_word_and_conflict_and_r8_label_and_r9_slot(self):
		l = launch(date="2026-11-30", reveal="")
		on = item(title="Mango", date="2026-11-27", pinned="L-mango", shows=[show(date_ref="2026-12-01")])
		self.assertEqual(
			self.one("R7", on, launches=[l]),
			'The post "Mango" shows the date Tue 1 Dec, but the Mango Cheesecake launch record says Mon 30 Nov. '
			"The picture has to be redone, or the launch moved.",
		)
		word = item(title="Mango", date="2026-11-27", pinned="L-mango", shows=[show(date_words=["tomorrow"])])
		self.assertEqual(
			self.one("R7", word, launches=[l]),
			'The post "Mango" says "tomorrow" but is dated Fri 27 Nov; the Mango Cheesecake launch is Mon 30 Nov, '
			"so this wording belongs on Sun 29 Nov.",
		)
		a = item(post="SP-A", title="First", pinned="L-mango", shows=[show(date_ref="2026-11-30")])
		b = item(post="SP-B", title="Second", pinned="L-mango", shows=[show(date_ref="2026-12-01")])
		rows = [r for r in c.run_checks(facts([a, b], launches=[l])) if r["key"].startswith("R7|conflict")]
		self.assertEqual(
			str(rows[0]["message"]),
			"Pictures about the same launch show different dates (Mon 30 Nov on First; Tue 1 Dec on Second). "
			"They all have to match the launch record.",
		)
		label = item(title="Mango", pinned="L-mango", shows=[show(label="new")])
		self.assertEqual(
			self.one("R8", label, launches=[l]),
			'The post "Mango" shows the new jar label; the current label is the old one.',
		)
		pieces = [{"id": "PC-9", "title": "Not mine", "stage": "In review", "parked": 0, "archived": 0, "has_dated_post": False}]
		(r9,) = by_code(c.run_checks(facts(pieces=pieces)), "R9")
		self.assertEqual(
			str(r9["message"]),
			'The piece "Not mine" is at In review but has no post with a date, time and channel. Give it a slot, or park it with a reason.',
		)

	def test_r10_line_in_both_languages(self):
		it = item(title="Old reel", piece_format="reel", piece_use="Trial + paid", channel="Feed reel", status="Draft")
		(r10,) = by_code(c.run_checks(facts([it])), "R10")
		self.assertEqual(
			en(r10["message"]),
			'The post "Old reel" is planned on Feed reel, which does not fit what its piece is used for. '
			"Change the channel, or change the piece's use.",
		)
		F, P = words.FSI, words.PDI
		self.assertEqual(
			ar(r10["message"]),
			f"البوست «{F}Old reel{P}» متخطط على {F}Feed reel{P}، والقناة دي مش مناسبة لاستخدام القطعة بتاعته. غيّر القناة، أو غيّر استخدام القطعة.",
		)

	def test_a_launch_with_no_flavour_name_reads_right(self):
		"""The old line said "the launch launch record"; it now says "the launch record"."""
		l = {**launch(date="2026-11-30", reveal=""), "flavour": ""}
		it = item(title="Mango", pinned="L-mango", shows=[show(date_ref="2026-12-01")])
		(row,) = by_code(c.run_checks(facts([it], launches=[l])), "R7")
		self.assertIn("but the launch record says Mon 30 Nov.", str(row["message"]))


class TestArabicChecks(unittest.TestCase):
	def rows(self):
		l = launch(date="2026-11-30", reveal="12:00")
		items = [
			item(post="P1", date="2026-11-25", time="20:00", title="Mango is here", shown_text=["mango"]),
			item(post="P2", title="Carrot day", shown_text=["carrot"]),
			item(post="P3", title="Thaw", copy_text=["thaw it"]),
			item(post="P4", title="Price", shows=[show(prices=[170])]),
			item(post="P5", title="Mango", pinned="L-mango", shows=[show(date_ref="2026-12-01", date_words=["tomorrow"], label="new")]),
			item(post="P6", title="Apple", shown_text=["apple pie"]),
			item(post="P7", kind="story", title="قصة", shown_text=["apple pie"]),
			item(post="P10", title="Old reel", piece_format="reel", piece_use="Trial + paid", status="Draft"),
			item(post="A", date="2026-11-27", title="One", piece="PC-1"),
			item(post="B", date="2026-12-03", title="Two", piece="PC-1"),
		] + [item(post=f"D{i}", date="2026-11-28", time=f"{9 + i}:00".zfill(5), channel="Feed static", title=f"Post {i}") for i in range(5)]
		pieces = [{"id": "PC-9", "title": "Not mine", "stage": "In review", "parked": 0, "archived": 0, "has_dated_post": False}]
		claims = [{"id": "t", "status": "HOLD", "label": "thawing", "keywords": ["thaw"]}]
		return c.run_checks(facts(items, launches=[l], pieces=pieces, claims=claims, prices=[120, 160]))

	def test_every_code_is_worded_and_nothing_is_left_unfilled(self):
		rows = self.rows()
		self.assertEqual({r["code"] for r in rows}, set(c.CODES))
		for r in rows:
			msg = r["message"]
			self.assertIsInstance(msg, words.Line)
			text = ar(msg)
			self.assertTrue(ARABIC.search(text), r["code"])
			self.assertFalse(BRACES.search(text), text)
			self.assertNotEqual(text, en(msg), r["code"])
			self.assertEqual(str(msg), en(msg))

	def test_the_arabic_lines(self):
		F, P = words.FSI, words.PDI
		by = {(r["code"], r["post"] or r["piece"]): r["message"] for r in self.rows()}
		self.assertEqual(
			ar(by["R3", "P3"]),
			f"البوست «{F}Thaw{P}» فيه كلام عن «{F}thawing{P}»، وده في حالة HOLD في الـ registry. شيل الكلام ده.",
		)
		self.assertEqual(
			ar(by["R1", "P1"]),
			f"البوست «{F}Mango is here{P}» فيه {F}Mango Cheesecake{P} وميعاده يوم الأربع 25 نوفمبر، لكن الـ launch بتاع "
			f"{F}Mango Cheesecake{P} يوم الاتنين 30 نوفمبر الساعة 12:00. انقل الميعاد ليوم الـ launch بعد الساعة 12:00 أو بعده، "
			"أو اعمل tease من غير اسم الـ flavor.",
		)
		self.assertEqual(
			ar(by["R9", "PC-9"]),
			f"القطعة «{F}Not mine{P}» لسه في الريفيو، ومفيش لها بوست بتاريخ ووقت وقناة. حدّد لها ميعاد، أو أجّلها واكتب السبب.",
		)
		self.assertEqual(
			ar(by["R6", "B"]),
			f"البوست «{F}Two{P}» متحجز في نفس القناة ({F}Feed{P}) يوم الجمعة 27 نوفمبر ويوم الخميس 3 ديسمبر، بفرق أقل من 14 يوم. "
			"استخدم قطعة تانية، أو انقل واحد منهم.",
		)

	def test_a_story_is_worded_as_a_story(self):
		(row,) = [r for r in self.rows() if r["post"] == "P7" and r["code"] == "R1"]
		self.assertTrue(ar(row["message"]).startswith("الـ Story «"))

	def test_counts_take_the_plural_of_the_reader(self):
		def r5(n, lang, key="chk.r5_warn"):
			return words.say(key, lang, n=n, day="x", titles="t", top=3, move=1)

		self.assertTrue(r5(3, "ar").startswith("3 بوستات Feed متخططة"))
		self.assertTrue(r5(2, "ar").startswith("بوستين Feed متخططين"))
		self.assertTrue(r5(1, "ar").startswith("بوست Feed واحد متخطط"))
		self.assertTrue(r5(11, "ar").startswith("11 بوست Feed متخطط"))
		self.assertTrue(r5(4, "ar", "chk.r5_block").startswith("4 بوستات Feed متخططة"))
		self.assertTrue(r5(3, "en").startswith("3 feed posts are planned"))
		self.assertTrue(r5(1, "en").startswith("1 feed post is planned"))

	def test_the_gap_in_days_is_counted(self):
		a = item(post="A", date="2026-11-27", title="One", piece="PC-1")
		b = item(post="B", date="2026-11-28", title="Two", piece="PC-1")
		(row,) = by_code(c.run_checks(facts([a, b], rules={"check_back_days": 3, "check_feed_day_warn": 2, "check_feed_day_block": 4, "check_repeat_days": 1 + 1})), "R6")
		self.assertIn("less than 2 days apart", str(row["message"]))
		self.assertIn("بفرق أقل من يومين", ar(row["message"]))


class TestCalendarChecksRead(DriftBase):
	"""``calendar.checks`` for an Arabic reader differs from the English read only in the composed lines."""

	def scenario(self):
		self.site.add("Studio Claim", name="CL-1", claim_id="thawing", status="HOLD", text_en="thawing instructions", keywords_json='["thaw"]')
		self.site.row("Social Post", "SP-2026-00224")["caption"] = "Thaw it first #JarzEgypt"
		self.site.add("Social Post", name="SP-DUP", studio_piece="PC-00188", studio_version="PC-00188-v1", studio_channel="Feed reel", slot_time=__import__("datetime").datetime(2026, 11, 30, 20), status="Draft", posting_mode="By system", title="Again")  # fmt: skip
		self.site.row("Studio Piece", "PC-00004")["stage"] = "In review"

	def test_same_rows_other_words(self):
		self.scenario()
		self.addCleanup(words.lang.forget)
		set_lang(self.site, "ali", "en")
		english = self.call(calendar.checks)
		set_lang(self.site, "ali", "ar")
		arabic = self.call(calendar.checks)
		assert_matches_shape(arabic, "calendar.checks")
		self.assertGreaterEqual(len(arabic["items"]), 3)
		self.assertEqual(len(english["items"]), len(arabic["items"]))
		self.assertEqual((english["block"], english["warn"]), (arabic["block"], arabic["warn"]))
		for e, a in zip(english["items"], arabic["items"], strict=True):
			self.assertEqual({k: v for k, v in e.items() if k != "message"}, {k: v for k, v in a.items() if k != "message"})
			self.assertIsInstance(a["message"], str)
			self.assertTrue(ARABIC.search(a["message"]), a["message"])
		self.assertTrue(any(e["message"].startswith("The piece") for e in english["items"]))

	def test_the_post_checks_read_in_the_callers_language(self):
		self.scenario()
		self.addCleanup(words.lang.forget)
		set_lang(self.site, "ali", "ar")
		out = self.call(calendar.post_get, post_id="SP-2026-00224")
		assert_matches_shape(out, "calendar.post_get")
		self.assertTrue(out["checks"])
		self.assertTrue(all(ARABIC.search(x["message"]) for x in out["checks"] if x["code"] in c.CODES), out["checks"])


class TestGateAndCaptionLines(unittest.TestCase):
	def test_caption_problems_keep_their_english_and_have_arabic(self):
		rows = derived.caption_problems("hello #a #b #c #d #e #f")
		self.assertEqual(
			[(r["code"], str(r["message"])) for r in rows],
			[
				("arabic_first", "The caption should start in Arabic."),
				("jarzegypt", "The caption needs #JarzEgypt."),
				("format", "Use at most 5 hashtags and 2 emoji."),
			],
		)
		(none,) = derived.caption_problems("")
		self.assertEqual(str(none["message"]), "The post has no caption yet.")
		for r in rows + [none]:
			self.assertTrue(ARABIC.search(ar(r["message"])), r["code"])

	def test_the_move_problems_are_lines(self):
		piece = {"stage": "Script", "format": "reel"}
		got = {p["code"]: p["message"] for p in gate.gate_problems(piece, "To edit", {})}
		self.assertEqual(str(got["sell_needed"]), "Needs a RUN from the sell judge.")
		self.assertEqual(ar(got["sell_needed"]), "لازم RUN من الـ sell judge.")
		self.assertEqual(str(got["skip_reason_needed"]), "Say why this piece needs no shoot.")
		(auto,) = gate.gate_problems(piece, "Posted", {})
		self.assertEqual(str(auto["message"]), "Posted comes by itself when its post is marked posted.")
		self.assertEqual(ar(auto["message"]), "المرحلة «اتنشرت» بتبدأ لوحدها لما بوستها يتعلّم إنه اتنشر.")
		(unknown,) = gate.gate_problems(piece, "", {})
		self.assertEqual(str(unknown["message"]), "Blank is not a stage.")
		self.assertEqual(ar(unknown["message"]), "فاضي مش مرحلة.")
		labels = gate.label_problems({"stage": "Idea", "flavours": []})
		self.assertTrue(str(labels[0]["message"]).startswith("Set these first: "))
		self.assertIn("، ", ar(labels[0]["message"]))

	def test_a_move_that_does_not_exist(self):
		(no_such,) = lifecycle.move_problems({"stage": "Idea"}, "To shoot", actor=None)
		self.assertEqual(str(no_such["message"]), "A piece at Idea cannot be moved to To shoot by hand.")
		self.assertEqual(ar(no_such["message"]), "القطعة في مرحلة «فكرة» ما ينفعش تتنقل يدوي لمرحلة «للتصوير».")

	def test_what_stops_a_post_going_out_is_worded(self):
		post = {"studio_piece": "PC-1", "studio_version": "V-1", "studio_channel": "Feed reel", "status": "Draft", "posting_mode": "By system"}
		facts_ = {"studio_live": False, "piece": {"parked": 1}, "post_version": {"name": "V-2"}, "version": {}}
		out = {p["code"]: p["message"] for p in approval.publishable(post, facts_)}
		self.assertEqual(str(out["shadow_mode"]), "Jarz Studio is in Shadow mode: nothing is posted by the Studio yet.")
		self.assertEqual(str(out["not_scheduled"]), "The post is not scheduled.")
		self.assertEqual(str(out["parked"]), "The piece is parked or archived.")
		self.assertEqual(str(out["no_version"]), "The post has no version to send out.")
		for m in out.values():
			self.assertTrue(ARABIC.search(ar(m)))

	def test_flavour_dates_in_both_languages(self):
		fl = [{"flavour": "Mango Cheesecake", "status": "coming", "available_from": None, "available_to": None, "launch_moments": []}]
		(m,) = gate.flavour_problems({"flavours": fl, "posts": [{"name": "SP-1", "slot_time": "2026-11-27", "status": "Draft", "moment": None}]})
		self.assertEqual(str(m["message"]), "Mango Cheesecake is coming with no date yet, so post SP-1 cannot be planned.")
		self.assertIn("جاي", ar(m["message"]))
		fl[0].update(status="live", available_from="2026-12-01")
		(m,) = gate.flavour_problems({"flavours": fl, "posts": [{"name": "SP-1", "slot_time": "2026-11-27", "status": "Draft", "moment": None}]})
		self.assertEqual(str(m["message"]), "Post SP-1 is dated 2026-11-27, before Mango Cheesecake is out (2026-12-01).")
		fl[0].update(available_from=None, available_to="2026-11-01")
		(m,) = gate.flavour_problems({"flavours": fl, "posts": [{"name": "SP-1", "slot_time": "2026-11-27", "status": "Draft", "moment": None}]})
		self.assertEqual(str(m["message"]), "Post SP-1 is dated 2026-11-27, after Mango Cheesecake's last day on sale (2026-11-01).")


if __name__ == "__main__":
	unittest.main()
