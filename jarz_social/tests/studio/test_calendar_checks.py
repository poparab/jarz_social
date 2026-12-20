"""The calendar consistency checks R1 to R10 (DATA_MODEL 11), pure: every check at its threshold edges."""

from __future__ import annotations

import unittest

from jarz_social.services.studio import calendar_checks as c

ON = "2026-11-25"


def item(post="SP-1", date="2026-11-27", time="20:00", channel="Feed reel", title="A post", **kw):
	base = {
		"kind": "post", "post": post, "piece": f"PC-{post}", "date": date, "time": time, "channel": channel, "title": title,
		"pinned": None, "pinned_flavour": None, "tease": False, "shown_text": [], "assoc_text": [], "copy_text": [],
		"assoc_flavours": [], "shows": [],
	}  # fmt: skip
	base.update(kw)
	return base


def show(**kw):
	base = {
		"media": "PC-1-v1::read", "text_ar": "", "text_en": "", "flavours_named": [], "flavours_shown": [], "prices": [],
		"claims": [], "date_words": [], "date_ref": "", "label": "", "tease": False,
	}  # fmt: skip
	base.update(kw)
	return base


FLAVOURS = {
	"mango": {"name": "Mango Cheesecake", "status": "live", "available_from": "", "keywords": ["mango", "مانجو"]},
	"carrot": {"name": "Carrot Cake", "status": "paused", "available_from": "", "keywords": ["carrot"]},
	"apple": {"name": "Apple Pie", "status": "coming", "available_from": "", "keywords": ["apple pie"]},
	"blue": {"name": "Blueberry Cheesecake", "status": "live", "available_from": "", "keywords": ["blueberry"]},
}


def launch(id="L-mango", date="2026-11-26", flavour_id="mango", reveal="12:00", stage="teasing", label="old", name_rule=True, **kw):
	return {
		"id": id, "date": date, "reveal_time": reveal, "stage": stage, "label": label, "name_rule": name_rule,
		"flavour_id": flavour_id, "flavour": FLAVOURS[flavour_id]["name"], "archived": 0, **kw,
	}  # fmt: skip


RULES = {"check_back_days": 3, "check_feed_day_warn": 2, "check_feed_day_block": 4, "check_repeat_days": 14}


def facts(items=(), **kw):
	base = {"on": ON, "days": 60, "rules": dict(RULES), "items": list(items), "flavours": FLAVOURS, "launches": [], "claims": [], "prices": [], "default_label": "old", "pieces": []}
	base.update(kw)
	return base


def codes(rows):
	return [(r["code"], r["level"]) for r in rows]


class TestWindow(unittest.TestCase):
	def test_the_window_runs_from_three_days_back_to_days_ahead(self):
		def dated(d):
			return facts([item(date=d, copy_text=["cheap"])], claims=[{"id": "x", "status": "HOLD", "label": "cheap", "keywords": ["cheap"]}])

		for d, hit in (("2026-11-21", False), ("2026-11-22", True), ("2026-11-25", True), ("2027-01-24", True), ("2027-01-25", False)):
			self.assertEqual(bool(c.run_checks(dated(d))), hit, d)

	def test_the_back_days_come_from_the_rule(self):
		f = facts([item(date="2026-11-21", copy_text=["cheap"])], claims=[{"id": "x", "status": "HOLD", "label": "cheap", "keywords": ["cheap"]}])
		f["rules"] = {**RULES, "check_back_days": 4}
		self.assertEqual(len(c.run_checks(f)), 1)

	def test_an_empty_world_has_no_problems(self):
		self.assertEqual(c.run_checks(facts()), [])


class TestR1R2(unittest.TestCase):
	def run_one(self, it, launches=(), **kw):
		return c.run_checks(facts([it], launches=list(launches), **kw))

	def test_r1_a_flavour_named_before_its_launch_blocks(self):
		rows = self.run_one(item(date="2026-11-25", shown_text=["Mango Cheesecake is here"]), [launch()])
		self.assertEqual(codes(rows), [("R1", "block")])
		self.assertIn("launches Thu 26 Nov at 12:00", rows[0]["message"])
		self.assertEqual((rows[0]["post"], rows[0]["flavour"], rows[0]["launch"]), ("SP-1", "mango", "L-mango"))

	def test_r1_launch_day_before_the_reveal_time_blocks_after_it_does_not(self):
		for hhmm, want in (("11:59", 1), ("12:00", 0), ("12:01", 0)):
			rows = self.run_one(item(date="2026-11-26", time=hhmm, shown_text=["mango"]), [launch()])
			self.assertEqual(len(rows), want, hhmm)

	def test_r1_reveal_time_only_holds_feed_posts_and_stories(self):
		rows = self.run_one(item(date="2026-11-26", time="10:00", channel="Trial reel", shown_text=["mango"]), [launch()])
		self.assertEqual(rows, [])
		rows = self.run_one(item(date="2026-11-26", time="10:00", channel="Story", kind="story", shown_text=["mango"]), [launch()])
		self.assertEqual(codes(rows), [("R1", "block")])
		self.assertIn("The story", rows[0]["message"])

	def test_r1_a_not_live_flavour_with_no_launch_has_no_launch_date_yet(self):
		rows = self.run_one(item(shown_text=["apple pie"]))
		self.assertEqual(codes(rows), [("R1", "block")])
		self.assertIn("no launch date yet", rows[0]["message"])

	def test_r1_a_live_flavour_with_no_launch_is_fine(self):
		self.assertEqual(self.run_one(item(shown_text=["blueberry"])), [])

	def test_r1_the_flavours_own_available_from_stands_in_for_a_launch(self):
		flav = {**FLAVOURS, "apple": {**FLAVOURS["apple"], "available_from": "2026-11-30"}}
		rows = c.run_checks(facts([item(date="2026-11-29", shown_text=["apple pie"])], flavours=flav))
		self.assertEqual(codes(rows), [("R1", "block")])
		rows = c.run_checks(facts([item(date="2026-11-30", shown_text=["apple pie"])], flavours=flav))
		self.assertEqual(rows, [])

	def test_r1_a_link_only_is_exempt_for_a_tease_or_a_post_pinned_to_that_launch(self):
		self.assertEqual(self.run_one(item(date="2026-11-25", assoc_flavours=["mango"], tease=True), [launch()]), [])
		self.assertEqual(self.run_one(item(date="2026-11-25", assoc_flavours=["mango"], pinned="L-mango", pinned_flavour="mango"), [launch()]), [])
		rows = self.run_one(item(date="2026-11-25", assoc_flavours=["mango"]), [launch()])
		self.assertEqual(codes(rows), [("R1", "block")])

	def test_r1_a_tease_file_is_fine_unless_the_name_rule_is_off_for_the_name_only(self):
		it = item(date="2026-11-25", shows=[show(flavours_named=["mango"], tease=True)])
		self.assertEqual(codes(self.run_one(it, [launch()])), [("R1", "block")])  # name_rule on: saying the name breaks it
		self.assertEqual(self.run_one(it, [launch(name_rule=False)]), [])
		shown = item(date="2026-11-25", shows=[show(flavours_shown=["mango"], tease=True)])
		self.assertEqual(self.run_one(shown, [launch()]), [])  # a tease may show the jar

	def test_r2_a_paused_flavour_blocks(self):
		rows = self.run_one(item(shown_text=["Carrot cake is back"]))
		self.assertEqual(codes(rows), [("R2", "block")])
		self.assertIn("paused right now", rows[0]["message"])

	def test_r2_a_launch_on_or_before_the_post_date_brings_it_back(self):
		back = launch(id="L-carrot", flavour_id="carrot", date="2026-11-27")
		self.assertEqual(self.run_one(item(date="2026-11-27", shown_text=["carrot"]), [back]), [])
		rows = self.run_one(item(date="2026-11-26", shown_text=["carrot"]), [back])
		self.assertEqual(codes(rows), [("R2", "block")])
		self.assertIn("back on Fri 27 Nov", rows[0]["message"])

	def test_r2_a_launch_in_the_paused_stage_does_not_bring_it_back(self):
		held = launch(id="L-carrot", flavour_id="carrot", date="2026-11-19", stage="paused")
		self.assertEqual(codes(self.run_one(item(shown_text=["carrot"]), [held])), [("R2", "block")])

	def test_one_problem_is_reported_once(self):
		rows = self.run_one(item(shown_text=["carrot", "carrot again"], assoc_text=["carrot"]))
		self.assertEqual(len(rows), 1)


class TestR3R4(unittest.TestCase):
	CLAIMS = [
		{"id": "thaw", "status": "HOLD", "label": "thawing instructions", "keywords": ["thaw", "فك التجميد"]},
		{"id": "sealed", "status": "RETIRED", "label": "sealed", "keywords": ["sealed"]},
	]

	def test_r3_hold_and_retired_claims_block_with_their_own_words(self):
		rows = c.run_checks(facts([item(copy_text=["Thaw it for an hour"])], claims=self.CLAIMS))
		self.assertEqual(codes(rows), [("R3", "block")])
		self.assertIn("on HOLD", rows[0]["message"])
		rows = c.run_checks(facts([item(copy_text=["sealed jar"])], claims=self.CLAIMS))
		self.assertIn("retired", rows[0]["message"])

	def test_r3_latin_keywords_match_whole_words_arabic_as_substrings(self):
		self.assertEqual(c.run_checks(facts([item(copy_text=["unsealed"])], claims=self.CLAIMS)), [])
		self.assertEqual(len(c.run_checks(facts([item(copy_text=["بعد فك التجميد"])], claims=self.CLAIMS))), 1)

	def test_r3_words_read_from_the_file_and_its_claims_count(self):
		rows = c.run_checks(facts([item(shows=[show(text_en="thaw me")])], claims=self.CLAIMS))
		self.assertEqual([r["media"] for r in rows], ["PC-1-v1::read"])
		rows = c.run_checks(facts([item(shows=[show(claims=["sealed"])])], claims=self.CLAIMS))
		self.assertEqual(codes(rows), [("R3", "block")])

	def test_r4_a_price_not_in_the_catalogue_blocks(self):
		f = facts([item(shows=[show(prices=[120, 170])])], prices=[120, 160, 480])
		rows = c.run_checks(f)
		self.assertEqual(codes(rows), [("R4", "block")])
		self.assertIn("170 EGP", rows[0]["message"])
		self.assertIn("120, 160, 480", rows[0]["message"])

	def test_r4_a_catalogue_price_passes_and_a_rounding_error_does_not_matter(self):
		self.assertEqual(c.run_checks(facts([item(shows=[show(prices=[120.004, "160"])])], prices=[120, 160])), [])

	def test_r4_with_no_catalogue_to_compare_nothing_is_flagged(self):
		self.assertEqual(c.run_checks(facts([item(shows=[show(prices=[999])])], prices=[])), [])

	def test_r4_an_unreadable_price_is_ignored(self):
		self.assertEqual(c.run_checks(facts([item(shows=[show(prices=["abc"])])], prices=[120])), [])


class TestR5R6(unittest.TestCase):
	def day(self, n, date="2026-11-27", channel="Feed static"):
		return [item(post=f"SP-{i}", date=date, time=f"{9 + i}:00".zfill(5), channel=channel, title=f"Post {i}") for i in range(n)]

	def test_r5_two_a_day_is_fine_three_warns_four_blocks(self):
		self.assertEqual(c.run_checks(facts(self.day(2))), [])
		rows = c.run_checks(facts(self.day(3)))
		self.assertEqual(codes(rows), [("R5", "warn")])
		self.assertEqual(rows[0]["post"], "SP-2")  # reported on the last post of the day
		self.assertIn("move one", rows[0]["message"])
		rows = c.run_checks(facts(self.day(4)))
		self.assertEqual(codes(rows), [("R5", "block")])
		self.assertIn("never more than 3; move at least 1", rows[0]["message"])

	def test_r5_the_thresholds_come_from_the_rules(self):
		f = facts(self.day(3))
		f["rules"] = {**RULES, "check_feed_day_warn": 3, "check_feed_day_block": 5}
		self.assertEqual(c.run_checks(f), [])
		f = facts(self.day(5))
		f["rules"] = {**RULES, "check_feed_day_warn": 3, "check_feed_day_block": 5}
		self.assertEqual(codes(c.run_checks(f)), [("R5", "block")])

	def test_r5_counts_the_feed_only_and_one_day_at_a_time(self):
		self.assertEqual(c.run_checks(facts(self.day(4, channel="Trial reel"))), [])
		mixed = self.day(2, date="2026-11-27") + self.day(2, date="2026-11-28")
		for i, it in enumerate(mixed):
			it["post"], it["piece"] = f"SP-{i}", f"PC-{i}"
		self.assertEqual(c.run_checks(facts(mixed)), [])

	def two(self, gap, channels=("Feed reel", "Feed reel"), piece="PC-9"):
		a = item(post="SP-A", date="2026-11-27", channel=channels[0], piece=piece, title="Pick one")
		b = item(post="SP-B", date=c.dplus("2026-11-27", gap), channel=channels[1], piece=piece, title="Pick one")
		return facts([a, b])

	def test_r6_the_same_piece_less_than_14_days_apart_warns_at_14_it_does_not(self):
		for gap, want in ((13, 1), (14, 0), (1, 1)):
			rows = c.run_checks(self.two(gap))
			self.assertEqual(len(rows), want, gap)
		rows = c.run_checks(self.two(13))
		self.assertEqual(codes(rows), [("R6", "warn")])
		self.assertEqual(rows[0]["post"], "SP-B")

	def test_r6_the_gap_comes_from_the_rule(self):
		f = self.two(14)
		f["rules"] = {**RULES, "check_repeat_days": 21}
		self.assertEqual(codes(c.run_checks(f)), [("R6", "warn")])

	def test_r6_feed_trial_and_tiktok_are_different_families(self):
		self.assertEqual(c.run_checks(self.two(2, ("Feed reel", "Trial reel"))), [])
		self.assertEqual(c.run_checks(self.two(2, ("Feed reel", "TikTok"))), [])
		self.assertEqual(codes(c.run_checks(self.two(2, ("Feed reel", "Feed static")))), [("R6", "warn")])  # one family: feed
		self.assertEqual(codes(c.run_checks(self.two(2, ("Trial reel", "Trial reel → feed")))), [("R6", "warn")])

	def test_r6_stories_are_not_counted(self):
		a = item(post="SP-A", date="2026-11-27", channel="Story", kind="story", piece="PC-9")
		b = item(post="SP-B", date="2026-11-28", channel="Story", kind="story", piece="PC-9")
		self.assertEqual(c.run_checks(facts([a, b])), [])


class TestR7R8(unittest.TestCase):
	def one(self, it, **kw):
		return c.run_checks(facts([it], launches=[launch()], **kw))

	def test_r7_a_date_on_the_file_must_be_the_launch_date(self):
		it = item(date="2026-11-26", pinned="L-mango", pinned_flavour="mango", shows=[show(date_ref="2026-11-27")])
		rows = self.one(it)
		self.assertEqual(codes(rows), [("R7", "block")])
		self.assertIn("shows the date Fri 27 Nov", rows[0]["message"])
		ok = item(date="2026-11-26", pinned="L-mango", pinned_flavour="mango", shows=[show(date_ref="2026-11-26")])
		self.assertEqual(self.one(ok), [])

	def test_r7_date_words_belong_to_the_day_before_or_the_day_of(self):
		def at(day, word):
			return self.one(item(date=day, pinned="L-mango", pinned_flavour="mango", shows=[show(date_words=[word])]))

		self.assertEqual(at("2026-11-25", "tomorrow"), [])
		self.assertEqual(at("2026-11-25", "بكرة"), [])
		self.assertEqual(codes(at("2026-11-24", "tomorrow")), [("R7", "block")])
		self.assertEqual(at("2026-11-26", "Tonight"), [])
		self.assertEqual(codes(at("2026-11-25", "today")), [("R7", "block")])
		self.assertEqual(at("2026-11-24", "weekend"), [])  # not a date word

	def test_r7_two_files_about_one_launch_must_show_the_same_date(self):
		a = item(post="SP-A", piece="PC-A", date="2026-11-26", title="A", pinned="L-mango", pinned_flavour="mango", shows=[show(media="a", date_ref="2026-11-26")])
		b = item(post="SP-B", piece="PC-B", date="2026-11-26", title="B", pinned="L-mango", pinned_flavour="mango", shows=[show(media="b", date_ref="2026-11-27")])
		rows = c.run_checks(facts([a, b], launches=[launch()]))
		self.assertEqual(sorted(r["key"] for r in rows if r["code"] == "R7"), ["R7|SP-B|b|ref|2026-11-26", "R7|conflict|L-mango"])

	def test_r7_the_launch_is_found_from_the_flavour_a_file_names_when_not_pinned(self):
		it = item(date="2026-11-26", shows=[show(flavours_named=["mango"], date_ref="2026-11-30")])
		self.assertIn("R7", [r["code"] for r in self.one(it)])

	def test_r8_the_other_jar_label_warns(self):
		it = item(pinned="L-mango", pinned_flavour="mango", date="2026-11-26", shows=[show(label="new")])
		rows = self.one(it)
		self.assertEqual(codes(rows), [("R8", "warn")])
		self.assertIn("shows the new jar label; the current label is the old one", rows[0]["message"])
		self.assertEqual(self.one(item(pinned="L-mango", pinned_flavour="mango", date="2026-11-26", shows=[show(label="old")])), [])
		self.assertEqual(self.one(item(pinned="L-mango", pinned_flavour="mango", date="2026-11-26", shows=[show(label="")])), [])

	def test_r8_with_no_launch_the_default_label_is_the_rule(self):
		it = item(shows=[show(label="old")])
		self.assertEqual(codes(c.run_checks(facts([it], default_label="new"))), [("R8", "warn")])


class TestR9(unittest.TestCase):
	def pieces(self, **kw):
		return [{"id": "PC-1", "title": "Thank you, me", "stage": "In review", "parked": None, "archived": 0, "has_dated_post": False, **kw}]

	def test_a_piece_in_review_with_no_dated_post_blocks_with_no_date(self):
		rows = c.run_checks(facts(pieces=self.pieces()))
		self.assertEqual(codes(rows), [("R9", "block")])
		self.assertEqual((rows[0]["post"], rows[0]["piece"], rows[0]["date"]), (None, "PC-1", ""))
		self.assertIn("Give it a slot, or park it with a reason", rows[0]["message"])

	def test_each_of_the_three_stages_counts_and_the_others_do_not(self):
		for stage, want in (("In review", 1), ("Approved", 1), ("Scheduled", 1), ("To edit", 0), ("Posted", 0), ("Idea", 0)):
			self.assertEqual(len(c.run_checks(facts(pieces=self.pieces(stage=stage)))), want, stage)

	def test_parked_archived_and_dated_pieces_are_fine(self):
		for kw in ({"parked": "Waiting for the shoot"}, {"archived": 1}, {"has_dated_post": True}):
			self.assertEqual(c.run_checks(facts(pieces=self.pieces(**kw))), [], kw)

	def test_a_campaign_piece_needs_no_dated_post(self):
		self.assertEqual(c.run_checks(facts(pieces=self.pieces(campaign="CMP-00001"))), [])
		self.assertEqual(codes(c.run_checks(facts(pieces=self.pieces(campaign=None)))), [("R9", "block")])


class TestOrderAndDiff(unittest.TestCase):
	def test_blocks_come_first_then_date_then_code(self):
		f = facts(
			[item(post="SP-1", date="2026-11-29", copy_text=["cheap"]), item(post="SP-2", date="2026-11-27", copy_text=["cheap"], shows=[show(label="new")])],
			claims=[{"id": "x", "status": "HOLD", "label": "cheap", "keywords": ["cheap"]}],
		)
		f["items"][1]["pinned"], f["items"][1]["pinned_flavour"] = "L-mango", "mango"
		f["launches"] = [launch()]
		rows = c.run_checks(f)
		self.assertEqual([(r["code"], r["date"]) for r in rows], [("R3", "2026-11-27"), ("R3", "2026-11-29"), ("R8", "2026-11-27")])

	def test_new_problems_is_what_a_write_adds(self):
		before = c.run_checks(facts([item(post="SP-1", copy_text=["cheap"])], claims=[{"id": "x", "status": "HOLD", "label": "cheap", "keywords": ["cheap"]}]))
		after = c.run_checks(
			facts([item(post="SP-1", copy_text=["cheap"]), item(post="SP-2", copy_text=["cheap"])], claims=[{"id": "x", "status": "HOLD", "label": "cheap", "keywords": ["cheap"]}])
		)
		self.assertEqual([r["post"] for r in c.new_problems(before, after)], ["SP-2"])
		self.assertEqual(c.new_problems(after, before), [])

	def test_the_codes_are_stable(self):
		self.assertEqual(c.CODES, ("R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10"))
		self.assertEqual(set(c.RULE_KEYS), {"check_back_days", "check_feed_day_warn", "check_feed_day_block", "check_repeat_days"})


class TestFlavourDateRule(unittest.TestCase):
	def fl(self, **kw):
		return {"id": "apple", "name": "Apple Pie", "is_live": False, "status": "coming", "available_from": "", "available_to": "", **kw}

	def test_a_live_flavour_is_fine(self):
		self.assertEqual(c.flavour_date_problems([self.fl(is_live=True)], "2026-11-27"), [])

	def test_each_way_of_not_being_on_sale_says_why(self):
		cases = (
			(self.fl(available_from="2026-12-01"), "is out from 2026-12-01"),
			(self.fl(status="live", available_to="2026-11-20"), "was on sale until 2026-11-20"),
			(self.fl(status="paused"), "is paused"),
			(self.fl(), "is coming with no date"),
		)
		for f, words in cases:
			(msg,) = c.flavour_date_problems([f], "2026-11-27")
			self.assertIn(words, msg)
			self.assertIn("unless it is pinned to the Apple Pie launch", msg)

	def test_a_post_pinned_to_that_flavours_launch_is_exempt(self):
		self.assertEqual(c.flavour_date_problems([self.fl()], "2026-11-27", ["apple"]), [])


class TestR10ChannelFitsPiece(unittest.TestCase):
	def r10(self, **kw):
		return [r for r in c.run_checks(facts([item(**kw)])) if r["code"] == "R10"]

	def test_a_misfit_post_blocks(self):
		rows = self.r10(piece_format="reel", piece_use="Trial + paid", channel="Feed reel", status="Scheduled")
		self.assertEqual(codes(rows), [("R10", "block")])
		self.assertEqual(rows[0]["key"], "R10|SP-1")

	def test_a_trial_piece_on_tiktok_blocks(self):
		self.assertEqual(len(self.r10(piece_format="trial", channel="TikTok", status="Draft")), 1)

	def test_a_fitting_post_does_not(self):
		self.assertEqual(self.r10(piece_format="reel", piece_use="Feed only", channel="Feed reel", status="Draft"), [])
		self.assertEqual(self.r10(), [])  # no format or use on the piece

	def test_published_and_cancelled_posts_do_not(self):
		for st in ("Published", "Cancelled"):
			self.assertEqual(self.r10(piece_format="reel", piece_use="Trial + paid", channel="Feed reel", status=st), [])


if __name__ == "__main__":
	unittest.main()
