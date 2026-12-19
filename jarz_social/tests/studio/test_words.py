"""Every sentence the server composes for a person comes out in that person's language (``services/studio/words``)."""

from __future__ import annotations

import ast
import re
import string
import unittest
from datetime import date, datetime
from pathlib import Path

import frappe

from jarz_social.api.studio import settings as settings_api
from jarz_social.api.studio import today as today_api
from jarz_social.services.studio import derived, notify, paid, words
from jarz_social.services.studio.jobs import delivery, reminders
from jarz_social.services.studio.words import ar as ar_words
from jarz_social.services.studio.words import en as en_words
from jarz_social.tests.studio._seed_shoots import CREATOR, FOUNDER, LEAD, Base
from jarz_social.tests.studio._today_world import TodayBase

STUDIO = Path(words.__file__).resolve().parents[1]
FSI, PDI = words.FSI, words.PDI
ARABIC_LETTERS = re.compile(r"[؀-ۿ]")


def fields(entry) -> set[str]:
	forms = entry.values() if isinstance(entry, dict) else [entry]
	return {name for form in forms for _, name, _, _ in string.Formatter().parse(form) if name}


def set_lang(site, person_key, lang):
	site.row("Studio Person", person_key)["studio_lang"] = lang
	words.lang.forget()
	frappe.cache().delete_value(f"studio_lang|{site.row('Studio Person', person_key).get('user')}")


class TestTables(unittest.TestCase):
	def test_both_languages_have_the_same_keys(self):
		en, ar = set(en_words.TEXT), set(ar_words.TEXT)
		self.assertEqual(sorted(en - ar), [], "keys missing in Arabic")
		self.assertEqual(sorted(ar - en), [], "keys missing in English")

	def test_same_parameters_in_both_languages(self):
		for key, entry in en_words.TEXT.items():
			self.assertEqual(fields(entry) - {"n"}, fields(ar_words.TEXT[key]) - {"n"}, key)

	def test_plural_entries_have_the_forms_of_their_language(self):
		for key, entry in en_words.TEXT.items():
			other = ar_words.TEXT[key]
			self.assertEqual(isinstance(entry, dict), isinstance(other, dict), key)
			if isinstance(entry, dict):
				self.assertEqual(set(entry), {"one", "other"}, key)
				self.assertEqual(set(other), {"one", "two", "few", "many"}, key)

	def test_no_key_is_unused(self):
		source = "\n".join(
			p.read_text(encoding="utf-8")
			for p in STUDIO.rglob("*.py")
			if ("words" not in p.parts or p.name == "core.py") and "compat" not in p.parts
		)
		unused = [
			k
			for k in en_words.TEXT
			if not k.startswith(words.core.DYNAMIC_PREFIXES) and f'"{k}"' not in source
		]
		self.assertEqual(unused, [])

	def test_every_dynamic_term_exists_in_both_languages(self):
		for prefix, values in {
			"stage": ("Idea", "Script", "To shoot", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read"),
			"fmt": ("reel", "trial", "static", "carousel", "story"),
			"adstate": ("Queued", "Testing", "Winner", "One more round", "Off", "In scale"),
			"pstatus": ("Draft", "Checked", "Scheduled", "Publishing", "Published", "Failed", "Cancelled"),
			"sstatus": ("Idea", "Prep", "Ready", "Shot", "Done", "Skipped"),
			"scstatus": ("Not started", "Filling", "Ready", "Reviewed"),
			"work": ("Script", "To shoot", "To edit"),
			"team": ("creators", "claude"),
			"reqfield": ("persona", "situation", "layer", "level", "flavours", "title_ar", "script", "caption"),
		}.items():
			for v in values:
				self.assertIn(f"{prefix}.{v}", ar_words.TEXT)
				self.assertIn(f"{prefix}.{v}", en_words.TEXT)
		for n in range(7):
			self.assertIn(f"wd.{n}", ar_words.TEXT)
			self.assertIn(f"wdf.{n}", ar_words.TEXT)
		for n in range(1, 13):
			self.assertIn(f"mon.{n}", ar_words.TEXT)

	def test_events_and_audiences_are_worded(self):
		for code in notify.CONTRACT_EVENTS:
			self.assertIn(f"event.{code}", ar_words.TEXT)
			self.assertIn(f"audience.{code}", ar_words.TEXT)

	# The sentences the converted modules used to write in English; none may come back as a literal.
	OLD_SENTENCES = (
		"waiting today", "save the files, copy the caption", "missed its slot", "not approved, so held back",
		"failed to go out",  "3-second hold missing", "Match it to a planned post",
		"no purchases yet", "Launch today's test round", "The queue is empty", "was it filmed?", "Prep list",
		"Sent back for a fix", "Script to write", "Shots to film", "Cut to deliver", "Parked for ",
		"Open the Inbox and rate them", "The post failed to go out.", "Ali plans the week", "not approved yet.",
		"Post check failed", "has not passed its pre-post check", "The reel has no video file yet",
		"needs a final RUN from the sell judge", "EGP spent", "Fast pass", "Day-7 winner", "never off.",
		"one more round.", "A decision is waiting for you", "A version is ready for your approval",
		"is yours to post", "A post was assigned to you", "Shoot assigned to you", "Task for you", "A scheduled job failed:",
		"is ready to review", "Ready for your approval", "The checks stopped a post",
		"was rated", "out of 5", "has a new comment", "A post did not go out", "A post was missed", "Post it now",
		"Not posted yet", "Shoot tomorrow:", "prep items are not done yet", "Waiting for your approval",
		"has waited", "Sent back and waiting", "Overdue: ", "Your daily digest", "Send to review", "Taken out of parking",
		"Assigned to ", "Due date set to", "approved {label}", "launched {_day_name",
		"which has no launch date yet", "which is on HOLD in the facts registry", "not in the catalogue (", "less than %d days apart",
		"jar label; the current", "has no post with a date, time and channel", "feed posts are planned", "right now%s",
		"comes by itself when", "Needs a RUN from the sell judge", "Put the piece on a shoot", "is parked. Unpark it first",
		"cannot be moved to", "Every shot needs a brief", "Needs a real, judged reference", "Say why this piece needs no shoot",
		"Needs the final sell-judge verdict", "The caption should start in Arabic", "Use at most 5 hashtags",
		"The post is not scheduled", "A newer version of the piece exists", "is dated {day}, before",
	)
	CONVERTED = (
		"today_rules.py", "wire/today.py", "wire/moves.py", "wire/results.py", "paid.py", "paid_api.py", "notify.py",
		"derived.py", "wire/piece.py", "jobs/reminders.py", "jobs/delivery.py", "jobs/base.py", "jobs/scorecard_fill.py",
		"publish/tell.py", "lifecycle.py", "pieces_api.py", "scheduling.py", "shoots_api.py", "tasks_api.py",
		"versions_api.py", "calendar_posting.py", "ideas.py", "decisions.py", "calendar_checks.py", "gate.py", "content.py",
	)

	def test_the_converted_services_hold_no_old_english_sentence(self):
		found = []
		for name in self.CONVERTED:
			source = (STUDIO / name).read_text(encoding="utf-8")
			constants = []
			tree = ast.parse(source)
			docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}  # docstrings and bare strings
			for node in ast.walk(tree):
				if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
					constants.append(node.value)
			blob = "\n".join(constants)
			for old in self.OLD_SENTENCES:
				needle = old.replace('"', "")
				if needle in blob:
					found.append((name, old))
		self.assertEqual(found, [])


class TestPlurals(unittest.TestCase):
	def test_arabic_forms_for_one_two_few_and_many(self):
		for noun, forms in {
			"day": ("يوم", "يومين", "3 أيام", "10 أيام", "11 يوم", "100 يوم"),
			"piece": ("قطعة", "قطعتين", "3 قطع", "10 قطع", "11 قطعة", "100 قطعة"),
			"task": ("مهمة", "مهمتين", "3 مهام", "10 مهام", "11 مهمة", "100 مهمة"),
			"purchase": ("عملية شراء", "عمليتين شراء", "3 عمليات شراء", "10 عمليات شراء", "11 عملية شراء", "100 عملية شراء"),
		}.items():
			for n, want in zip((1, 2, 3, 10, 11, 100), forms, strict=True):
				self.assertEqual(words.render(words.count(noun, n), "ar"), want, (noun, n))

	def test_english_forms(self):
		self.assertEqual(words.count_days(1), "1 day")
		self.assertEqual(words.count_days(2), "2 days")
		self.assertEqual(words.count_pieces(11), "11 pieces")
		self.assertEqual(words.count_tasks(1), "1 task")
		self.assertEqual(words.count_purchases(100), "100 purchases")

	def test_categories(self):
		self.assertEqual([words.plural_category(n, "ar") for n in (0, 1, 2, 3, 10, 11, 100)], ["many", "one", "two", "few", "few", "many", "many"])
		self.assertEqual([words.plural_category(n, "en") for n in (0, 1, 2)], ["other", "one", "other"])

	def test_a_plural_sentence_follows_n(self):
		self.assertEqual(words.say("today.ideas_waiting", "ar", n=2), "فكرتين مستنيين")
		self.assertEqual(words.say("today.ideas_waiting", "ar", n=12), "12 فكرة مستنية")
		self.assertEqual(words.say("today.ideas_waiting", "en", n=1), "1 idea is waiting")


class TestIsolates(unittest.TestCase):
	def test_english_text_in_an_arabic_sentence_is_isolated_and_only_it(self):
		title = "Spoon through: Tiramisu"
		out = words.say("note.ready", "ar", title=title)
		self.assertEqual(out, f"جاهز لموافقتك: {FSI}{title}{PDI}")
		self.assertEqual(out.replace(f"{FSI}{title}{PDI}", "").count(FSI) + out.count(PDI) - 1, 0)

	def test_arabic_text_in_an_english_sentence_is_isolated(self):
		title = "كريمة التيراميسو"
		out = words.say("note.ready", "en", title=title)
		self.assertEqual(out, f"Ready for your approval: {FSI}{title}{PDI}")

	def test_text_that_runs_the_same_way_gets_no_marks(self):
		self.assertNotIn(FSI, words.say("note.ready", "ar", title="تيراميسو"))
		self.assertNotIn(FSI, words.say("note.ready", "en", title="Tiramisu"))
		self.assertNotIn(FSI, words.say("note.rated_body", "ar", score=4))

	def test_our_own_words_are_not_wrapped(self):
		out = words.render(words.line("today.waiting", days=words.count_days(3)), "ar")
		self.assertEqual(out, "مستني من 3 أيام")
		self.assertNotIn(FSI, out)

	def test_a_line_keeps_the_english_text_as_its_value(self):
		line = words.line("today.waiting", days=words.count_days(3))
		self.assertEqual(line, "waiting 3 days")
		self.assertEqual(words.localize({"a": [line]}, "ar"), {"a": ["مستني من 3 أيام"]})
		self.assertEqual(words.localize({"a": [line]}, "en"), {"a": ["waiting 3 days"]})
		self.assertIs(type(words.localize(line, "en")), str)

	def test_a_line_survives_the_site_cache(self):
		import json
		import pickle

		line = words.line("today.waiting", days=words.count_days(3))
		back = pickle.loads(pickle.dumps({"r": line}))["r"]
		self.assertEqual((back, back.key, words.render(back, "ar")), (line, line.key, "مستني من 3 أيام"))
		self.assertEqual(json.dumps(line), '"waiting 3 days"')

	def test_a_trimmed_line_loses_its_full_stop_in_both_languages(self):
		line = words.line("blocker.no_video").trimmed()
		self.assertEqual(line, "The reel has no video file yet")
		self.assertFalse(words.render(line, "ar").endswith("."))


class TestNumbersAndDates(unittest.TestCase):
	def test_digits_are_western_and_egp_follows_the_language(self):
		en = words.say("paid.spent", "en", x=words.egp(1234.4))
		ar = words.say("paid.spent", "ar", x=words.egp(1234.4))
		self.assertEqual(en, "1,234 EGP spent")
		self.assertEqual(ar, "اتصرف 1,234 جنيه")
		self.assertFalse(re.search(r"[٠-٩]", ar))

	def test_dates_use_the_language_of_the_line(self):
		day = date(2026, 11, 25)
		self.assertEqual(words.render(words.dow(day), "en"), "Wed 25 Nov")
		self.assertEqual(words.render(words.dow(day), "ar"), "الأربع 25 نوفمبر")
		self.assertEqual(words.render(words.when(datetime(2026, 11, 26, 9, 5), datetime(2026, 11, 25, 14, 0)), "ar"), "الخميس 26 نوفمبر، 09:05")
		self.assertEqual(words.render(words.when(datetime(2026, 11, 25, 9, 5), datetime(2026, 11, 25, 14, 0)), "ar"), "09:05")

	def test_unset_language_is_english(self):
		self.assertEqual(words.norm_lang(None), "en")
		self.assertEqual(words.norm_lang(""), "en")
		self.assertEqual(words.norm_lang("fr"), "en")
		self.assertEqual(words.DEFAULT_LANG, "en")


	def test_the_scorecard_alert_names_its_week_in_words(self):
		"""The week is said as a day in words in each language, never as 2026-11-22."""
		line = words.line("note.scorecard", week=words.dow(date(2026, 11, 22)))
		en, ar = words.render(line, "en"), words.render(line, "ar")
		self.assertIn("Sun 22 Nov", en)
		self.assertNotIn("2026-11-22", en + ar)
		self.assertIn("22", ar)
		self.assertIn("22 نوفمبر", ar)


class TestPaidAndBlockerLines(unittest.TestCase):
	RULES = {
		"fast_pass_min_purchases": 3, "fast_pass_max_cpp": 150, "winner_min_purchases": 5, "winner_max_cpp": 170,
		"again_max_cpp": 250, "one_more_max_spend": 600, "cpp_line_30d": 200, "retire_cpp": 400, "retire_min_spend": 800,
	}  # fmt: skip

	def test_the_paid_state_line_in_both_languages(self):
		_, text, _ = paid.verdict_call("Testing", {"spend": 1008, "purchases": 6}, date(2026, 11, 30), date(2026, 11, 29), self.RULES)
		self.assertEqual(
			text,
			"6 purchases at 168 EGP, 1,008 EGP spent. Day 7 sets the winner: 5 purchases at 170 EGP or less.",
		)
		self.assertEqual(
			words.render(text, "ar"),
			"6 عمليات شراء بتكلفة 168 جنيه، اتصرف 1,008 جنيه. اليوم 7 بيحدد الكاسب: 5 عمليات شراء بتكلفة 170 جنيه أو أقل.",
		)

	def test_a_blocker_reason_in_arabic(self):
		now = datetime(2026, 11, 25, 14, 0)
		post = {"status": "Draft", "slot_time": datetime(2026, 11, 26, 9, 0), "channel": "Feed reel"}
		blocker = derived.post_blocker(post, {"stage": "In review"}, now)
		self.assertEqual(blocker["reason"], "The piece is at In review, not approved yet.")
		self.assertEqual(words.render(blocker["reason"], "ar"), "القطعة لسه في الريفيو، ومش معتمدة.")


class TestToday(TodayBase):
	def get(self, role, lang):
		self.as_(role)
		person = {FOUNDER: "abdelrahman", LEAD: "ali", CREATOR: "kareem"}[role]
		set_lang(self.site, person, lang)
		self.addCleanup(words.lang.forget)
		out = today_api.get()
		self.assertIsNone(self.site.error)
		return out

	def test_same_structure_different_words(self):
		for role in (FOUNDER, LEAD, CREATOR):
			en = self.get(role, "en")
			ar = self.get(role, "ar")
			self.assertEqual([b["key"] for b in en["blocks"]], [b["key"] for b in ar["blocks"]])
			self.assertEqual(
				[[l["id"] for l in b["lines"]] for b in en["blocks"]], [[l["id"] for l in b["lines"]] for b in ar["blocks"]]
			)
			self.assertEqual(
				[[(l["level"], l["route"], l["due"], l["badge"]) for l in b["lines"]] for b in en["blocks"]],
				[[(l["level"], l["route"], l["due"], l["badge"]) for l in b["lines"]] for b in ar["blocks"]],
			)
			self.assertNotEqual([b["title"] for b in en["blocks"]], [b["title"] for b in ar["blocks"]])

	def test_block_titles_and_subtitles_are_arabic(self):
		ar = self.get(FOUNDER, "ar")
		titles = {b["key"]: b["title"] for b in ar["blocks"]}
		self.assertEqual(titles["to_approve"], "للموافقة")
		approve = next(b for b in ar["blocks"] if b["key"] == "to_approve")
		self.assertIn("مستني من", approve["lines"][0]["subtitle"])
		self.assertEqual(approve["lines"][0]["title"], "#3 Thank you, me")  # what a person wrote is as written

	def test_a_person_with_no_language_reads_english(self):
		self.as_(FOUNDER)
		set_lang(self.site, "abdelrahman", "")
		out = today_api.get()
		self.assertEqual(next(b for b in out["blocks"] if b["key"] == "to_approve")["title"], "To approve")

	def test_no_sentence_is_left_that_a_line_could_have_made(self):
		ar = self.get(LEAD, "ar")
		for block in ar["blocks"]:
			self.assertFalse(re.search(r"\b(waiting|Due|prep|Sent back)\b", block["title"]), block["title"])
			for line in block["lines"]:
				if line["subtitle"]:
					self.assertFalse(re.search(r"\b(waiting|Due today|posted|still)\b", line["subtitle"]), line["subtitle"])

	def test_switching_language_changes_the_next_read(self):
		self.as_(FOUNDER)
		first = settings_api.set_my_notifications(lang="ar")
		self.assertEqual(first["lang"], "ar")
		self.assertEqual(next(b for b in today_api.get()["blocks"] if b["key"] == "to_approve")["title"], "للموافقة")
		self.assertEqual(settings_api.set_my_notifications(lang="en")["lang"], "en")
		self.assertEqual(next(b for b in today_api.get()["blocks"] if b["key"] == "to_approve")["title"], "To approve")
		self.assertIsNone(settings_api.set_my_notifications(lang=None)["lang"])
		self.addCleanup(words.lang.forget)


class TestSettingsLang(Base):
	def test_set_validate_and_clear(self):
		self.as_(FOUNDER)
		self.addCleanup(words.lang.forget)
		self.assertIsNone(settings_api.my_notifications()["lang"])
		self.assertEqual(settings_api.set_my_notifications(lang="ar")["lang"], "ar")
		self.assertEqual(self.site.row("Studio Person", "abdelrahman")["studio_lang"], "ar")
		settings_api.set_my_notifications(lang="fr")
		self.assertFails("VALIDATION", 422, "lang")
		self.assertEqual(self.site.row("Studio Person", "abdelrahman")["studio_lang"], "ar")  # refused: unchanged

	def test_event_labels_follow_the_language(self):
		self.as_(FOUNDER)
		self.addCleanup(words.lang.forget)
		settings_api.set_my_notifications(lang="ar")
		events = settings_api.my_notifications()["events"]
		self.assertTrue(events)
		self.assertTrue(all(ARABIC_LETTERS.search(e["label"]) and ARABIC_LETTERS.search(e["audience"]) for e in events))
		settings_api.set_my_notifications(lang="en")
		self.assertTrue(all(not ARABIC_LETTERS.search(e["label"]) for e in settings_api.my_notifications()["events"]))


class TestNotificationsAreWordedForTheRecipient(Base):
	def setUp(self):
		super().setUp()
		self.addCleanup(words.lang.forget)
		set_lang(self.site, "kareem", "ar")  # creator, Arabic
		set_lang(self.site, "ali", "en")  # lead, English
		words.lang.forget()

	def subjects(self, user):
		return [r["subject"] for r in self.site.rows("Notification Log") if r.get("for_user") == user]

	def test_an_english_actor_makes_an_arabic_notification_for_an_arabic_recipient(self):
		self.as_(LEAD)  # Ali (English) assigns the task
		today_api.task_create(text="Film the jar", assignee="kareem", request_id=self.rid())
		self.assertIsNone(self.site.error)
		self.assertEqual(self.subjects("kareem@example.test"), [f"مهمة ليك: {FSI}Film the jar{PDI}"])

	def test_an_arabic_actor_makes_an_english_notification_for_an_english_recipient(self):
		notify.notify("assigned", ["ali@example.test"], words.line("note.task_for_you", text="Film the jar"), doc=("Studio Task", "T1"))
		self.assertEqual(self.subjects("ali@example.test"), ["Task for you: Film the jar"])

	def test_the_bot_and_an_unset_language_get_english(self):
		notify.notify("assigned", ["studio-bot@example.test", "reem@example.test"], words.line("note.piece_assigned"), doc=("Studio Task", "T2"))
		self.assertEqual(self.subjects("studio-bot@example.test"), ["A piece was assigned to you"])
		self.assertEqual(self.subjects("reem@example.test"), ["A piece was assigned to you"])

	def test_one_event_two_recipients_two_languages(self):
		notify.notify(
			"decision_waiting", ["kareem@example.test", "ali@example.test"], words.line("event.decision_waiting"),
			"Mango or Pistachio?", doc=("Studio Decision", "D1"),
		)
		self.assertEqual(self.subjects("kareem@example.test"), ["قرار مستنيك"])
		self.assertEqual(self.subjects("ali@example.test"), ["A decision is waiting for you"])
		bodies = {r["for_user"]: r["email_content"] for r in self.site.rows("Notification Log")}
		self.assertEqual(bodies["kareem@example.test"], "Mango or Pistachio?")  # what a person wrote: as written
		self.assertEqual(bodies["ali@example.test"], "Mango or Pistachio?")

	def test_a_sent_notification_does_not_change_when_the_language_does(self):
		notify.notify("assigned", ["kareem@example.test"], words.line("note.piece_assigned"), doc=("Studio Task", "T3"))
		set_lang(self.site, "kareem", "en")
		self.assertEqual(self.subjects("kareem@example.test"), ["قطعة جديدة عليك"])

	def test_isolates_sit_only_around_the_inserted_text(self):
		notify.notify("assigned", ["kareem@example.test"], words.line("note.shoot_assigned", title="Jar shoot"), doc=("Studio Shoot", "S1"))
		(subject,) = self.subjects("kareem@example.test")
		self.assertEqual(subject, f"تصوير عليك: {FSI}Jar shoot{PDI}")
		self.assertEqual(subject.replace(f"{FSI}Jar shoot{PDI}", "").count(FSI), 0)

	def test_reminders_are_worded_for_each_recipient(self):
		now = datetime(2026, 11, 25, 20, 0)
		facts = {
			"founders": ["ali@example.test"], "leads": [],
			"tasks": [{"name": "T9", "text": "Send the box", "due": "2026-11-24", "assignees": ["kareem@example.test"]}],
			"shoots": [{"name": "S9", "title": "Jar shoot", "shoot_date": "2026-11-26", "status": "Prep", "crew": ["kareem@example.test"], "prep_open": ["Charge the light", "Wipe the table"]}],
		}  # fmt: skip
		for action in reminders.decide(facts, now, {"version_hours": 24, "decision_hours": 24, "sent_back_days": 2}):
			reminders.apply(action)
		rows = {(r["for_user"], r["studio_event"]): r for r in self.site.rows("Notification Log")}
		task = rows[("kareem@example.test", "studio_waited_too_long")]
		self.assertEqual(task["subject"], f"مهمة متأخرة: {FSI}Send the box{PDI}")
		self.assertEqual(task["email_content"], "ميعادها 2026-11-24.")
		shoot_ar = rows[("kareem@example.test", "studio_shoot_tomorrow")]
		self.assertEqual(shoot_ar["email_content"], f"فيه بندين تحضير لسه ما خلصوش:\n- {FSI}Charge the light{PDI}\n- {FSI}Wipe the table{PDI}")
		shoot_en = rows[("ali@example.test", "studio_shoot_tomorrow")]
		self.assertEqual(shoot_en["email_content"], "2 prep items are not done yet:\n- Charge the light\n- Wipe the table")

	def test_the_digest_is_worded_for_its_recipient(self):
		lines = [{"event": "version_waiting", "label": notify.CONTRACT_EVENTS["version_waiting"][0], "count": 3, "route": "/inbox/approve"}]
		title, body = delivery.digest_text(lines)
		self.assertEqual(title, "Your daily digest: 3 items")
		notify.notify("digest", ["kareem@example.test", "ali@example.test"], title, body)
		by_user = {r["for_user"]: r for r in self.site.rows("Notification Log")}
		self.assertEqual(by_user["kareem@example.test"]["subject"], "ملخصك اليومي: 3 حاجات")
		self.assertEqual(by_user["kareem@example.test"]["email_content"], f"3 × نسخة جاهزة لموافقتك ({FSI}/inbox/approve{PDI})")
		self.assertEqual(by_user["ali@example.test"]["subject"], "Your daily digest: 3 items")
		self.assertEqual(by_user["ali@example.test"]["email_content"], "3 x A version is ready for your approval (/inbox/approve)")


if __name__ == "__main__":
	unittest.main()
