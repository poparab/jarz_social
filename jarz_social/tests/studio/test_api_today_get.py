"""``today.get``: the endpoint against the contract for each role, and the lines it derives."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from unittest import mock

import frappe

from jarz_social.api.studio import today as api
from jarz_social.services.studio import inbox_api, today_facts, today_rules, words
from jarz_social.services.studio import rules as rule_service
from jarz_social.tests.studio._seed_shoots import CREATOR, FOUNDER, LEAD, STORY
from jarz_social.tests.studio._today_world import NOW, TodayBase, dt
from jarz_social.tests.studio.contract import assert_matches_shape


def _base_rules() -> dict:
	import json
	from pathlib import Path

	seed = json.loads((Path(__file__).resolve().parents[2] / "jarz_studio" / "seed" / "rules.json").read_text(encoding="utf8"))
	return {r["rule_key"]: int(r["default_value"]) for r in seed if r["rule_key"] in today_rules.RULE_KEYS}


BASE_RULES = _base_rules()


class TestShapes(TodayBase):
	def get(self, role):
		self.as_(role)
		out = api.get()
		assert_matches_shape(out, "today.get")
		return out

	def test_envelope(self):
		out = self.get(FOUNDER)
		self.assertEqual((out["date"], out["role"]), ("2026-11-25", "Founder"))
		self.assertEqual(out["generated_at"], "2026-11-25T14:05:00+02:00")

	def test_each_role_matches_the_contract_and_gets_its_block_order(self):
		order = {
			FOUNDER: ["to_approve", "decisions", "ready_to_post", "due_today", "reads_missing", "didnt_go_out", "unplanned", "unconfirmed", "shoot_tomorrow", "ideas", "advice", "warnings"],
			LEAD: ["blocked", "didnt_go_out", "due_today", "ready_to_post", "reads_missing", "unconfirmed", "shoot_tomorrow", "ads_due", "advice", "warnings"],
			CREATOR: ["sent_back", "due_today", "shoot_tomorrow", "reads_missing", "didnt_go_out"],
			STORY: ["stories", "due_today", "didnt_go_out"],
		}  # fmt: skip
		for role, expected in order.items():
			with self.subTest(role=role):
				got = self.keys(self.get(role))
				self.assertEqual(
					[k for k in expected if k in got], got
				)  # the role's order, empty blocks left out
				self.assertTrue(set(got) <= set(expected))

	def test_every_line_carries_every_field_and_a_known_route(self):
		fields = {
			"id",
			"kind",
			"title",
			"subtitle",
			"level",
			"due",
			"route",
			"thumb",
			"ref",
			"badge",
			"actions",
			"post_state",
			"post_reason",
			"post_stage",
			"where",
		}
		for role in (FOUNDER, LEAD, CREATOR, STORY):
			for b in self.get(role)["blocks"]:
				for l in b["lines"]:
					self.assertEqual(set(l), fields, (role, b["key"], l["id"]))
					self.assertTrue(l["route"].startswith("/"), l)

	def test_refused(self):
		self.site.login("mod@example.test", ["Studio Moderator"])
		self.assertIsNone(api.get())
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("bot@example.test", ["Studio Service"])
		self.assertIsNone(api.get())
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("Guest", [])
		self.assertIsNone(api.get())
		self.assertFails("UNAUTHENTICATED", 401)

	def test_another_day_is_the_days_list_with_no_actions(self):
		self.as_(FOUNDER)
		self.assertIsNotNone(api.get(date(2026, 11, 25)))
		out = api.get(date(2026, 11, 26))
		assert_matches_shape(out, "today.get")
		self.assertEqual(out["date"], "2026-11-26")
		self.assertTrue(all(l["actions"] == [] for b in out["blocks"] for l in b["lines"]))


class TestFounder(TodayBase):
	def setUp(self):
		super().setUp()
		self.out = api.get()

	def line(self, key, id):
		return next(l for l in self.block(self.out, key)["lines"] if l["id"] == id)

	def test_versions_waiting_oldest_first_with_thumb_and_badge(self):
		self.assertEqual(self.ids(self.out, "to_approve"), ["PC-00163-v2", "PC-00188-v1"])
		first = self.line("to_approve", "PC-00163-v2")
		self.assertEqual(first["route"], "/inbox/approve/PC-00163-v2")
		self.assertEqual(first["actions"], ["approve", "fix", "open"])
		self.assertEqual(
			(first["title"], first["badge"], first["level"]), ("#3 Thank you, me", "RUN 4.2", "warn")
		)
		self.assertEqual(first["subtitle"], "Static · waiting 2 days")
		self.assertEqual(first["thumb"]["thumb_url"], "https://cdn.example.test/1/thumb.jpg")
		self.assertEqual(self.line("to_approve", "PC-00188-v1")["level"], "info")  # 1 day
		self.assertEqual(self.block(self.out, "to_approve")["count"], 2)

	def test_decisions_and_ideas(self):
		self.assertEqual(self.ids(self.out, "decisions"), ["DEC-00007"])
		self.assertEqual(self.line("decisions", "DEC-00007")["route"], "/inbox/decisions/DEC-00007")
		ideas = self.block(self.out, "ideas")
		self.assertEqual(
			(ideas["count"], ideas["lines"][0]["title"], ideas["lines"][0]["route"]),
			(2, "2 ideas are waiting", "/inbox/ideas"),
		)
		self.assertEqual(ideas["lines"][0]["subtitle"], "Newest: A jar for the late shift")

	def test_ready_to_post_only_inside_the_hour_and_only_mine(self):
		self.assertEqual(self.ids(self.out, "ready_to_post"), ["SP-2026-00221"])
		l = self.line("ready_to_post", "SP-2026-00221")
		self.assertEqual(
			(l["route"], l["actions"], l["due"]),
			("/calendar/post/SP-2026-00221", ["mark_posted", "open"], "2026-11-25T15:00:00+02:00"),
		)
		self.assertEqual(l["subtitle"], "Feed carousel · 15:00 · save the files, copy the caption")

	def test_didnt_go_out_missed_failed_and_a_story_left_open_but_not_cancelled(self):
		self.assertEqual(
			self.ids(self.out, "didnt_go_out"), ["SP-2026-00175", "SP-2026-00300", "SP-2026-00310"]
		)
		missed = self.line("didnt_go_out", "SP-2026-00175")
		self.assertEqual((missed["level"], missed["actions"]), ("stop", ["wont_post", "open"]))
		self.assertEqual(missed["subtitle"], "Feed reel · was due Tue 24 Nov, 20:00 · still Scheduled")
		self.assertIn("failed to go out", self.line("didnt_go_out", "SP-2026-00300")["subtitle"])

	def test_the_story_of_reem_is_never_in_the_founders_ready_to_post(self):
		self.assertNotIn("SP-2026-00310", self.ids(self.out, "ready_to_post"))

	def test_reads_missing(self):
		self.assertEqual(self.ids(self.out, "reads_missing"), ["SP-2026-00190:72h"])
		l = self.line("reads_missing", "SP-2026-00190:72h")
		self.assertEqual((l["badge"], l["route"]), ("72h", "/calendar/post/SP-2026-00190"))
		self.assertEqual(l["subtitle"], "Trial reel · posted Sat 21 Nov · 3-second hold missing")

	def test_unplanned_actuals_only(self):
		self.assertEqual(self.ids(self.out, "unplanned"), ["instagram:1801"])
		l = self.line("unplanned", "instagram:1801")
		self.assertEqual((l["route"], l["actions"], l["title"]), ("/calendar?actual=instagram:1801", ["match", "ignore"], "Instagram reel posted Mon 23 Nov, 19:42"))  # fmt: skip

	def test_the_founder_has_no_paid_action_on_today(self):  # contract 1.8: paid action is the lead's; he reads results
		self.assertIsNone(self.block(self.out, "ads_due"))
		self.assertEqual(self.out["counts"]["total"], self.out["counts"]["to_approve"] + self.out["counts"]["decisions"] + self.out["counts"]["ideas"])
		for b in self.out["blocks"]:
			self.assertFalse([l for l in b["lines"] if l["route"].startswith("/paid")], b["key"])

	def test_the_founder_does_not_see_the_paid_job_signals(self):
		self.site.add("Studio Signal", name="sig-paid-pause", signal_date=date(2026, 11, 25), section="paid", src="jobs-paid",
			level="warn", text="Pause T5a", owner_name="Abdelrahman", resolved=0, ids_json="{}")  # fmt: skip
		self.as_(FOUNDER)
		founder = api.get()
		self.assertNotIn("sig-paid-pause", self.ids(founder, "advice") + self.ids(founder, "warnings"))
		self.as_(LEAD)
		lead = api.get()
		self.assertIn("sig-paid-pause", self.ids(lead, "advice") + self.ids(lead, "warnings"))

	def test_not_confirmed_tasks_of_ali_are_hers_and_the_old_shoot_is_shown(self):
		self.assertEqual(self.ids(self.out, "unconfirmed"), ["SHOOT-0004"])
		self.assertEqual(self.line("unconfirmed", "SHOOT-0004")["route"], "/shoots/SHOOT-0004")

	def test_shoot_tomorrow_with_prep(self):
		self.assertEqual(self.ids(self.out, "shoot_tomorrow"), ["SHOOT-0006"])
		l = self.line("shoot_tomorrow", "SHOOT-0006")
		self.assertEqual(
			(l["subtitle"], l["level"], l["route"]),
			("Thu 26 Nov, 11:00 · prep 1 of 3", "warn", "/shoots/SHOOT-0006"),
		)

	def test_advice_and_warnings_come_from_todays_unresolved_signals(self):
		self.assertEqual(
			self.ids(self.out, "advice"), ["2026-11-25:ai:daily-run:ai1", "2026-11-25:ai:daily-run:ai2"]
		)
		self.assertEqual(self.ids(self.out, "warnings"), ["2026-11-25:paid:jobs-checks:gate1"])
		w = self.line("warnings", "2026-11-25:paid:jobs-checks:gate1")
		self.assertEqual(
			(w["level"], w["route"], w["subtitle"], w["actions"]),
			("stop", "/results", "Abdelrahman", ["open", "resolve"]),
		)
		self.assertEqual(self.line("advice", "2026-11-25:ai:daily-run:ai1")["route"], "/today")

	def test_his_own_work_in_due_today(self):
		self.assertEqual(
			self.ids(self.out, "due_today"), ["to_rate"]
		)  # two versions open to rate; nothing is assigned to him


class TestLead(TodayBase):
	def setUp(self):
		super().setUp()
		self.as_(LEAD)
		self.out = api.get()

	def test_blocked_says_who_and_what_and_parked_too_long(self):
		self.assertEqual(self.ids(self.out, "blocked"), ["SP-2026-00230", "PC-00160"])
		l = next(l for l in self.block(self.out, "blocked")["lines"] if l["id"] == "SP-2026-00230")
		self.assertEqual(l["title"], "TikTok: Pick one: Mango or Pistachio")
		self.assertEqual(
			l["subtitle"],
			"Thu 26 Nov, 20:30 · The piece is at In review, not approved yet · no caption yet · waits on Abdelrahman",
		)
		self.assertEqual((l["level"], l["route"]), ("warn", "/calendar/post/SP-2026-00230"))
		parked = next(l for l in self.block(self.out, "blocked")["lines"] if l["id"] == "PC-00160")
		self.assertEqual(
			(parked["subtitle"], parked["route"]), ("Parked for 15 days at Script", "/pieces/PC-00160")
		)

	def test_due_today_orders_overdue_then_today_then_waiting(self):
		ids = self.ids(self.out, "due_today")
		self.assertEqual(ids[0], "TASK-000201")  # due today 15:00 (the overdue one went to Not confirmed)
		self.assertLess(ids.index("TASK-000201"), ids.index("PC-00130"))  # piece due tomorrow: waiting, after
		self.assertLess(ids.index("PC-00130"), ids.index("TASK-000192"))  # undated prep task last
		self.assertNotIn("TASK-000211", ids)  # due 20 Dec: not yet
		self.assertNotIn("TASK-000203", ids)  # reem's

	def test_overdue_task_goes_to_not_confirmed_for_the_lead(self):
		self.assertEqual(
			[i for i in self.ids(self.out, "unconfirmed") if i.startswith("TASK")], ["TASK-000210"]
		)

	def test_ready_to_post_is_the_posters_not_the_leads(self):
		self.assertIsNone(self.block(self.out, "ready_to_post"))

	def test_advice_only_the_ones_owned_by_her(self):
		self.assertEqual(self.ids(self.out, "advice"), ["2026-11-25:ai:daily-run:ai2"])
		self.assertIsNone(self.block(self.out, "warnings"))

	def test_lead_has_no_decisions_ideas_or_approvals(self):
		for k in ("to_approve", "decisions", "ideas", "unplanned"):
			self.assertIsNone(self.block(self.out, k))
		self.assertEqual(
			{k: self.out["counts"][k] for k in ("to_approve", "decisions", "ideas", "total")},
			{"to_approve": 0, "decisions": 0, "ideas": 0, "total": 0},
		)

	def line(self, key, id):
		return next(l for l in self.block(self.out, key)["lines"] if l["id"] == id)

	def test_ads_due_day7_before_day4_with_numbers_and_the_round_launch(self):
		self.assertEqual(self.ids(self.out, "ads_due"), ["AD-00015:d4", "AD-00013:d7", "round:2026-11-25"])
		d7 = self.line("ads_due", "AD-00013:d7")
		self.assertEqual(
			(d7["route"], d7["badge"], d7["title"]), ("/paid?round=R2b", "d7", "reel-p18-v7: day 7 read")
		)
		self.assertEqual(d7["subtitle"], "Testing · 6 purchases · 168 EGP each")
		self.assertEqual(
			self.line("ads_due", "AD-00015:d4")["subtitle"], "Testing · 2 purchases · 231 EGP each"
		)
		self.assertNotIn("AD-00016:d7", self.ids(self.out, "ads_due"))  # already a Winner
		self.assertEqual(self.line("ads_due", "round:2026-11-25")["subtitle"], "1 ad in the queue")


class TestCreator(TodayBase):
	def setUp(self):
		super().setUp()
		self.as_(CREATOR)
		self.out = api.get()

	def test_sent_back_with_the_reason(self):
		self.assertEqual(self.ids(self.out, "sent_back"), ["PC-00112"])
		l = self.block(self.out, "sent_back")["lines"][0]
		self.assertEqual(
			(l["subtitle"], l["badge"], l["level"], l["route"]),
			("Abdelrahman: Open on the spoon by second 2", "Fix", "warn", "/pieces/PC-00112"),
		)

	def test_work_waiting_on_me_by_stage_and_the_teams_tasks(self):
		ids = self.ids(self.out, "due_today")
		self.assertEqual(ids[0], "PC-00120")  # overdue first
		self.assertIn("PC-00101", ids)  # shots to film
		self.assertIn("PC-00121", ids)  # a creators-team piece
		self.assertIn("TASK-000202", ids)  # the creators' task, due in 2 days
		self.assertNotIn("PC-00130", ids)  # ali's
		subs = {l["id"]: l["subtitle"] for l in self.block(self.out, "due_today")["lines"]}
		self.assertEqual(
			(subs["PC-00120"], subs["PC-00101"]), ("Script to write · due Tue 24 Nov", "Shots to film")
		)

	def test_creators_see_the_team_posts_only(self):
		self.assertEqual(
			self.ids(self.out, "didnt_go_out"), ["SP-2026-00175", "SP-2026-00300"]
		)  # their pieces' posts; not reem's story
		self.assertEqual(self.ids(self.out, "reads_missing"), ["SP-2026-00190:72h"])
		self.assertIsNone(self.block(self.out, "ready_to_post"))  # the founder's hand-post
		self.assertEqual(
			self.block(self.out, "didnt_go_out")["lines"][0]["actions"], ["open"]
		)  # only lead and founder skip a post

	def test_shoot_tomorrow(self):
		self.assertEqual(self.ids(self.out, "shoot_tomorrow"), ["SHOOT-0006"])


class TestStoryLead(TodayBase):
	def setUp(self):
		super().setUp()
		self.as_(STORY)
		self.out = api.get()

	def test_todays_story_with_frames(self):
		self.assertEqual(self.ids(self.out, "stories"), ["SP-2026-00310"])
		l = self.block(self.out, "stories")["lines"][0]
		self.assertEqual(
			(l["subtitle"], l["badge"], l["actions"], l["level"]),
			("3 frames · 1 posted · 2 to go", "1/3", ["frame_set", "open"], "warn"),
		)
		self.assertEqual(l["due"], "2026-11-25T11:00:00+02:00")

	def test_her_task_and_nothing_else(self):
		self.assertEqual(self.keys(self.out), ["stories", "due_today"])
		self.assertEqual(self.ids(self.out, "due_today")[0], "TASK-000203")

	def test_by_system_story_is_not_in_her_hand_stories_list(self):
		self.site.add(
			"Social Post", name="SP-SYS-STORY", title="System story", studio_piece="PC-00310",
			studio_version="PC-00310-v1", studio_channel="Story", status="Scheduled",
			posting_mode="By system", slot_time=dt(25, 16), assignee="reem", caption_ready=1, caption="x",
		)  # fmt: skip
		self.site.add(
			"Social Post", name="SP-SYS-FAIL", title="Missed system story", studio_piece="PC-00310",
			studio_version="PC-00310-v1", studio_channel="Story", status="Failed",
			studio_fail_kind="Missed", posting_mode="By system", slot_time=dt(25, 11),
			assignee="reem", caption_ready=1, caption="x",
		)  # fmt: skip
		out = api.get()
		self.assertEqual(self.ids(out, "stories"), ["SP-2026-00310"])
		self.assertEqual(self.ids(out, "didnt_go_out"), ["SP-SYS-FAIL"])
		self.assertEqual(self.block(out, "didnt_go_out")["lines"][0]["actions"], ["wont_post", "open"])


class TestTimingAndRules(TodayBase):
	"""Each line appears exactly when its rule says."""

	def lines(self, role=FOUNDER, now=None, **rules):
		self.as_(role)
		with mock.patch.object(today_facts, "rules_table", return_value={**BASE_RULES, **rules}):
			if now:
				with mock.patch("jarz_social.services.studio.load.cairo_now", return_value=now):
					return api.get()
			return api.get()

	def test_hand_post_opens_at_the_rule(self):
		self.assertIsNone(self.block(self.lines(ready_post_lead_min=30), "ready_to_post"))  # 55 minutes away
		self.assertEqual(self.ids(self.lines(ready_post_lead_min=55), "ready_to_post"), ["SP-2026-00221"])
		self.assertEqual(
			self.ids(self.lines(ready_post_lead_min=200), "ready_to_post"),
			["SP-2026-00221", "SP-2026-00222"],
		)

	def test_a_hand_post_with_no_poster_is_the_founders_and_one_named_claude_is_nobodys(self):
		row = self.site.row("Social Post", "SP-2026-00221")
		row.update(assignee=None, assignee_team=None)  # what the importer now leaves on a static the old plan gave to Claude
		self.assertEqual(self.ids(self.lines(FOUNDER, ready_post_lead_min=55), "ready_to_post"), ["SP-2026-00221"])
		self.assertIsNone(self.block(self.lines(LEAD, ready_post_lead_min=55), "ready_to_post"))
		row.update(assignee_team="claude")  # why it must not be kept: nobody would be reminded
		self.assertIsNone(self.block(self.lines(FOUNDER, ready_post_lead_min=55), "ready_to_post"))

	def test_hand_post_after_its_slot_stays_ready_today(self):
		out = self.lines(now=datetime(2026, 11, 25, 15, 30))
		l = next(l for l in self.block(out, "ready_to_post")["lines"] if l["id"] == "SP-2026-00221")
		self.assertEqual(l["level"], "warn")

	def test_a_planned_post_is_missed_after_the_rule_minutes(self):
		slot = dt(24, 20)
		for minutes, shown in ((179, False), (180, True)):
			now = slot.replace(hour=20) + __import__("datetime").timedelta(minutes=minutes)
			with self.subTest(minutes=minutes):
				out = self.lines(now=now)
				self.assertEqual("SP-2026-00175" in self.ids(out, "didnt_go_out"), shown)
		self.assertEqual(
			"SP-2026-00175" in self.ids(self.lines(drift_missing_min=2000), "didnt_go_out"), False
		)

	def test_a_missed_post_older_than_the_window_is_forgotten(self):
		self.assertNotIn("SP-2026-00175", self.ids(self.lines(drift_days=0), "didnt_go_out"))

	def test_trial_slot_uses_its_grace(self):
		self.site.row("Social Post", "SP-2026-00175")["studio_channel"] = "Trial reel"
		self.assertIn("SP-2026-00175", self.ids(self.lines(trial_grace_h=3), "didnt_go_out"))
		self.assertNotIn("SP-2026-00175", self.ids(self.lines(trial_grace_h=30), "didnt_go_out"))

	def test_read_opens_after_the_offset(self):
		self.assertEqual(self.ids(self.lines(read_72h_offset=3), "reads_missing"), ["SP-2026-00190:72h"])
		self.assertIsNone(self.block(self.lines(read_72h_offset=5), "reads_missing"))  # opens 26 Nov

	def test_an_old_read_is_forgotten(self):
		self.assertIsNone(self.block(self.lines(today_reads_days=2), "reads_missing"))

	def test_ad_reads_follow_the_round_offsets(self):
		out = self.lines(LEAD, read_d7_offset=8)
		self.assertNotIn("AD-00013:d7", self.ids(out, "ads_due"))
		self.assertIn("AD-00013:d4", self.ids(out, "ads_due"))  # day 4 was 21 Nov and nobody set a state

	def test_an_ad_with_a_state_set_after_day4_has_no_day4_line(self):
		self.site.row("Studio Ad", "AD-00015")["state_set_at"] = dt(24, 10)
		self.assertNotIn("AD-00015:d4", self.ids(self.lines(LEAD), "ads_due"))

	def test_launch_step_only_on_the_rule_weekdays_and_only_the_lead(self):
		thursday = datetime(2026, 11, 26, 9, 0)
		self.assertNotIn("round:2026-11-26", self.ids(self.lines(LEAD, now=thursday), "ads_due"))
		saturday = datetime(2026, 11, 28, 9, 0)
		self.assertIn("round:2026-11-28", self.ids(self.lines(LEAD, now=saturday), "ads_due"))
		self.assertIsNone(self.block(self.lines(FOUNDER, now=saturday), "ads_due"))
		self.site.add("Studio Round", name="R4", round_code="R4", launch_date=date(2026, 11, 28), archived=0)
		self.assertNotIn(
			"round:2026-11-28", self.ids(self.lines(LEAD, now=saturday), "ads_due")
		)  # already launched

	def test_tasks_show_from_the_rule_days_before(self):
		self.assertNotIn(
			"TASK-000202", self.ids(self.lines(CREATOR, today_task_days=1), "due_today")
		)  # due Fri 27
		self.assertIn("TASK-000202", self.ids(self.lines(CREATOR, today_task_days=2), "due_today"))

	def test_shoot_shows_from_the_rule_days_before(self):
		self.assertIsNone(self.block(self.lines(today_shoot_days=0), "shoot_tomorrow"))
		self.assertEqual(self.ids(self.lines(today_shoot_days=1), "shoot_tomorrow"), ["SHOOT-0006"])

	def test_waiting_turns_to_a_warning_at_the_rule(self):
		out = self.lines(today_approve_warn_days=1)
		self.assertEqual([l["level"] for l in self.block(out, "to_approve")["lines"]], ["warn", "warn"])
		self.assertEqual(self.block(out, "to_approve")["level"], "warn")
		out = self.lines(today_approve_warn_days=3)
		self.assertEqual([l["level"] for l in self.block(out, "to_approve")["lines"]], ["info", "info"])

	def test_the_line_cap_is_a_rule_and_the_count_stays_the_total(self):
		out = self.lines(today_line_cap=1)
		b = self.block(out, "to_approve")
		self.assertEqual((len(b["lines"]), b["count"], b["more_route"]), (1, 2, "/inbox/approve"))
		self.assertIsNone(self.block(self.lines(), "to_approve")["more_route"])

	def test_sunday_scorecard_until_reviewed(self):
		sunday = datetime(2026, 11, 29, 9, 0)
		out = self.lines(now=sunday)
		l = next(
			l
			for l in self.block(out, "due_today")["lines"]
			if l["kind"] == "summary" and l["id"].startswith("scorecard")
		)
		self.assertEqual((l["id"], l["route"], l["subtitle"]), ("scorecard:2026-11-28", "/results?week=2026-11-28", "Week from Sat 28 Nov: not started"))  # fmt: skip
		self.assertFalse(
			[i for i in self.ids(self.lines(), "due_today") if i.startswith("scorecard")]
		)  # not on a Wednesday
		self.site.add("Studio Scorecard", name="SC-1", week_start=date(2026, 11, 28), status="Reviewed")
		self.assertFalse(
			[i for i in self.ids(self.lines(now=sunday), "due_today") if i.startswith("scorecard")]
		)

	def test_a_resolved_signal_and_yesterdays_are_not_shown(self):
		ids = self.ids(self.lines(), "advice")
		self.assertNotIn("2026-11-25:ai:daily-run:done", ids)
		self.assertNotIn("2026-11-24:ai:daily-run:old", ids)

	def test_a_rule_row_in_the_table_is_read(self):
		self.site.add("Studio Rule", name="today_line_cap", default_value=1, unit="lines")
		self.as_(FOUNDER)
		self.assertEqual(len(self.block(api.get(), "to_approve")["lines"]), 1)
		self.site.add(
			"Studio Rule Value",
			parent="today_line_cap",
			parenttype="Studio Rule",
			valid_from=date(2026, 11, 1),
			value=5,
			archived=0,
		)
		self.assertEqual(len(self.block(api.get(), "to_approve")["lines"]), 2)


class TestCountsAgree(TodayBase):
	def test_counts_equal_inbox_counts_for_every_role(self):
		for role in (FOUNDER, LEAD, CREATOR, STORY):
			with self.subTest(role=role):
				self.as_(role)
				self.assertEqual(api.get()["counts"], inbox_api.counts())

	def test_the_block_counts_are_the_inbox_counts(self):
		self.as_(FOUNDER)
		out = api.get()
		for key in ("to_approve", "decisions", "ideas"):
			self.assertEqual(self.block(out, key)["count"], out["counts"][key])
		self.assertEqual(out["counts"]["to_approve"], len(inbox_api.awaiting_versions()))

	def test_rating_open_versions_count_for_everyone_who_has_not_rated(self):
		self.as_(CREATOR)
		out = api.get()
		self.assertEqual(out["counts"]["to_rate"], 2)
		l = next(l for l in self.block(out, "due_today")["lines"] if l["id"] == "to_rate")
		self.assertEqual((l["title"], l["route"]), ("2 versions to rate", "/inbox"))
		self.site.add("Studio Rating", name="RT-1", version="PC-00163-v2", person="kareem", score=4)
		out = api.get()
		self.assertEqual(out["counts"]["to_rate"], 1)
		self.assertEqual(out["counts"], inbox_api.counts())


class TestEmptyAndOrdering(unittest.TestCase):
	def setUp(self):
		from jarz_social.services.studio import load
		from jarz_social.tests.studio._stub import FakeSite

		p = mock.patch.object(
			load, "cairo_now", return_value=datetime(2026, 11, 26, 14, 5)
		)  # a Thursday: no test round to launch
		p.start()
		self.addCleanup(p.stop)
		self.site = FakeSite(self)
		self.site.add("Studio Person", name="newbie", person_key="newbie", full_name="Newbie", studio_role="Story Lead", user="n@example.test")  # fmt: skip

	def test_a_new_person_with_nothing_waiting_gets_an_empty_but_valid_day(self):
		for role in ("Studio Story Lead", "Studio Creator", "Studio Marketing Lead", "Studio Founder"):
			with self.subTest(role=role):
				self.site.login("n@example.test", [role])
				out = api.get()
				assert_matches_shape(out, "today.get")
				self.assertEqual(out["blocks"], [])
				self.assertEqual(out["counts"], {"to_approve": 0, "decisions": 0, "ideas": 0, "to_rate": 0, "unread_notifications": 0, "total": 0, "waiting_for_me": 0, "rate_open": 0})  # fmt: skip

	def test_lines_sort_overdue_then_today_then_waiting_then_by_time(self):
		person = {"key": "kareem", "role": "Creator", "name": "Kareem"}
		task = lambda n, due, tm=None: {
			"name": n,
			"kind": "todo",
			"text": n,
			"assignee": "kareem",
			"due": due,
			"due_time": tm,
			"done": 0,
			"skipped": 0,
		}  # noqa: E731
		facts = {
			"rules": BASE_RULES,
			"tasks": [task("late", date(2026, 11, 23)), task("later", date(2026, 11, 27)), task("noon", date(2026, 11, 25), "18:00:00"), task("early", date(2026, 11, 25), "14:30:00"), task("gone", date(2026, 11, 25), "09:00:00")],
		}  # fmt: skip
		lines = today_rules.today_lines(person, facts, NOW)
		self.assertEqual([l["id"] for l in lines], ["late", "gone", "early", "noon", "later"])
		self.assertEqual([l["_rank"] for l in lines], [0, 0, 1, 1, 2])

	def test_a_role_with_no_blocks_gets_nothing(self):
		self.assertEqual(today_rules.today_lines({"key": "x", "role": "Moderator"}, {}, NOW), [])


class TestQueryCount(TodayBase):
	def count(self, role):
		self.as_(role)
		rule_service.clear_cache()  # a request starts with an empty rule cache (v1.14: the Library snapshot fills it)
		words.caller_lang()  # a request finds the language in the site cache: it is not a query of the read
		n = {"q": 0}
		real_get_all, real_count, real_value = frappe.get_all, frappe.db.count, frappe.db.get_value

		def wrap(fn):
			def inner(*a, **k):
				n["q"] += 1
				return fn(*a, **k)

			return inner

		with (
			mock.patch.object(frappe, "get_all", wrap(real_get_all)),
			mock.patch.object(frappe.db, "count", wrap(real_count)),
			mock.patch.object(frappe.db, "get_value", wrap(real_value)),
		):
			api.get()
		return n["q"]

	def test_no_query_per_line(self):
		founder = self.count(FOUNDER)
		# v1.14: library_snapshot (the Library chip counts: posts, ads, versions, the rules) and pipeline_counts add a fixed 12 to 13 reads
		# to every role, none per line: 35 -> 47, 34 -> 46, 25 -> 37, 18 -> 31; the Ready rule reads the final verdicts once more (+1 each)
		self.assertLessEqual(founder, 48, founder)  # 27 plus the thumbs: one read per kind of row a line points at
		self.assertLessEqual(self.count(LEAD), 47)
		self.assertLessEqual(self.count(CREATOR), 38)
		self.assertLessEqual(self.count(STORY), 32)
		for i in range(20):  # 20 more waiting versions cost no more queries
			self.site.add("Studio Piece", name=f"PC-9{i}", title=f"P{i}", format="static", stage="In review", current_version=f"PC-9{i}-v1", archived=0, modified=dt(24, 12))  # fmt: skip
			self.site.add("Studio Version", name=f"PC-9{i}-v1", piece=f"PC-9{i}", kind="static", is_current=1)
		self.assertEqual(self.count(FOUNDER), founder)
		print(
			f"[today.get queries] founder={founder} lead={self.count(LEAD)} creator={self.count(CREATOR)} story={self.count(STORY)}"
		)


if __name__ == "__main__":
	unittest.main()
