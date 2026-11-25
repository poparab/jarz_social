"""The ``results`` endpoint group: scorecard, scorecard_note, read_set, by_piece, summary."""

from __future__ import annotations

from datetime import date, datetime
from unittest import mock

from jarz_social.api.studio import results as api
from jarz_social.services.studio import results as service
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio import scorecard as scorecard_rules
from jarz_social.tests.studio._seed_shoots import CREATOR, FOUNDER, LEAD, SERVICE, STORY, UPLOADER, Base
from jarz_social.tests.studio.contract import assert_matches_shape

TODAY = date(2026, 11, 25)
NOW = datetime(2026, 11, 25, 15, 0)
WEEK = "2026-11-22"


class ResultsBase(Base):
	def setUp(self):
		super().setUp()
		for patcher in (
			mock.patch.object(service, "_today", return_value=TODAY),
			mock.patch.object(service, "_now", return_value=NOW),
		):
			patcher.start()
			self.addCleanup(patcher.stop)
		rule_service.clear_cache()
		self.seed_results()

	def seed_results(self):
		s = self.site
		for key, unit, value in (
			("again_max_cpp", "EGP", 185),
			("freq_warn_7d", "x", 3.0),
			("retire_new_customer_cpp", "EGP", 300),
			("read_72h_offset", "days", 3),
		):
			s.add("Studio Rule", name=key, rule_key=key, unit=unit, default_value=value)
		s.add(
			"Studio Scorecard", name="SC-2026-11-22", week_start=date(2026, 11, 22), week_end=date(2026, 11, 28), status="Filling",
			orders=388, tagged_order_share=71, ad_spend=28350, ad_purchases=142, cost_per_purchase=200, frequency_max=2.4,
			new_creatives=9, hold3_avg=21.4, whatsapp_first_reply_min=None, gate_pixel=0, gate_holdout=0, gate_new_customer_cost=0,
			gate_frequency=1, gate_whatsapp=0, gates_held_weeks=0, modified=datetime(2026, 11, 24, 21, 0),
		)  # fmt: skip
		s.add(
			"Studio Scorecard",
			name="SC-2026-11-15",
			week_start=date(2026, 11, 15),
			week_end=date(2026, 11, 21),
			status="Reviewed",
			orders=300,
			modified=datetime(2026, 11, 22, 21, 0),
		)
		s.add(
			"Studio Scorecard Line",
			parent="SC-2026-11-22",
			parenttype="Studio Scorecard",
			idx=1,
			label="Google Trends: Jarz",
			value="62",
			source="person",
			added_by="ali",
			at=datetime(2026, 11, 23, 10, 0),
		)
		s.add(
			"Studio Flavour",
			name="blueberry-cheesecake",
			flavour_id="blueberry-cheesecake",
			flavour_name="Blueberry Cheesecake",
			status="live",
			archived=0,
		)
		s.add("Studio Piece", name="PC-00237", legacy_id="cx-237", title="Third jar she tried", format="trial", use="Trial + paid", stage="Posted", persona="Self-treater", situation="One jar for me", layer="Hub", level=2, assignee_team="creators", current_version="PC-00237-v1", verdict_label="RUN", verdict_phase="final", verdict_stale=0, next_post="SP-2026-00190", modified=datetime(2026, 11, 21, 20, 5), archived=0)  # fmt: skip
		s.add("Studio Piece", name="PC-00078", legacy_id="cx-78", title="Aya: come hear my experience", format="reel", use="Trial + paid", stage="Read", persona="Household", situation="Jars for the house", layer="Hero", level=3, series="Aya", modified=datetime(2026, 11, 20, 20, 5), archived=0)  # fmt: skip
		s.add(
			"Studio Piece Flavour",
			parent="PC-00237",
			parenttype="Studio Piece",
			idx=1,
			flavour="blueberry-cheesecake",
		)
		s.add(
			"Studio Version",
			name="PC-00237-v1",
			piece="PC-00237",
			version_no=1,
			kind="video",
			review_outcome="Approved",
			is_current=1,
		)
		s.add(
			"Studio Version Media",
			parent="PC-00237-v1",
			parenttype="Studio Version",
			idx=1,
			media="MED-000000310",
		)
		s.add(
			"Studio Verdict", name="V-1", piece="PC-00237", verdict="RUN", phase="final", sell=4.3, pct=83.0, judged_on=date(2026, 11, 20)
		)
		post = dict(
			status="Published",
			post_type="Reel",
			posting_mode="By system",
			caption_ready=1,
			modified=datetime(2026, 11, 24, 18, 30),
		)
		s.add("Social Post", name="SP-2026-00190", title="Third jar she tried", studio_piece="PC-00237", studio_version="PC-00237-v1", studio_channel="Trial reel", slot_time=datetime(2026, 11, 21, 20, 0), published_at=datetime(2026, 11, 21, 20, 2), ig_permalink="https://social.example.test/reel/1/", views=900, reach=1500, **post)  # fmt: skip
		s.add(
			"Social Post",
			name="SP-2026-00150",
			title="Aya",
			studio_piece="PC-00078",
			studio_channel="Feed reel",
			slot_time=datetime(2026, 11, 10, 20, 0),
			**post,
		)
		s.add(
			"Social Post",
			name="SP-2026-00200",
			title="Aya again",
			studio_piece="PC-00078",
			studio_channel="Feed reel",
			slot_time=datetime(2026, 11, 23, 20, 0),
			**post,
		)
		s.add(
			"Social Post",
			name="SP-2026-00201",
			title="Draft",
			studio_piece="PC-00078",
			studio_channel="Feed reel",
			slot_time=datetime(2026, 11, 24, 20, 0),
			status="Draft",
			modified=datetime(2026, 11, 24),
		)
		s.add("Post Results", name="PR-1", social_post="SP-2026-00150", age_bucket="72h", views=6000, reach=9000, hold3_pct=22.0, sends=40, avg_watch_time_ms=7500, source="hand", entered_by="kareem", pulled_at=datetime(2026, 11, 14, 10, 0))  # fmt: skip
		s.add(
			"Post Results",
			name="PR-2",
			social_post="SP-2026-00150",
			age_bucket="7d",
			views=7000,
			source="api",
			pulled_at=datetime(2026, 11, 17, 10, 0),
		)
		s.add("Studio Round", name="R2", round_code="R2", archived=0)
		s.add(
			"Studio Ad",
			name="AD-00013",
			ad_name="Aya hook",
			piece="PC-00078",
			round="R2",
			social_ad="ad-1",
			state="Testing",
			archived=0,
		)
		s.add(
			"Studio Ad",
			name="AD-00014",
			ad_name="No spend yet",
			piece="PC-00078",
			social_ad="ad-2",
			state="Queued",
			archived=0,
		)
		s.add(
			"Social Ad Daily",
			name="ad-1-2026-11-12",
			social_ad="ad-1",
			date=date(2026, 11, 12),
			spend=900.4,
			purchases=5,
		)
		s.add(
			"Social Ad Daily",
			name="ad-1-2026-11-13",
			social_ad="ad-1",
			date=date(2026, 11, 13),
			spend=600.2,
			purchases=3,
		)
		s.add(
			"Social Ad Daily",
			name="ad-1-2026-10-01",
			social_ad="ad-1",
			date=date(2026, 10, 1),
			spend=5000,
			purchases=40,
		)


class TestScorecard(ResultsBase):
	def test_newest_by_default_matches_shape(self):
		out = api.scorecard()
		assert_matches_shape(out, "results.scorecard")
		self.assertEqual(
			(out["id"], out["week_start"], out["week_end"]), ("SC-2026-11-22", WEEK, "2026-11-28")
		)
		numbers = {n["key"]: n for n in out["numbers"]}
		self.assertEqual(
			(
				numbers["cost_per_purchase"]["value"],
				numbers["cost_per_purchase"]["line"],
				numbers["cost_per_purchase"]["ok"],
			),
			(200.0, 185.0, False),
		)
		self.assertEqual((numbers["frequency_max"]["line"], numbers["frequency_max"]["ok"]), (3.0, True))
		self.assertEqual(
			(numbers["tagged_order_share"]["line"], numbers["tagged_order_share"]["ok"]), (90.0, False)
		)
		self.assertEqual((numbers["orders"]["source"], numbers["orders"]["ok"]), ("system", None))
		self.assertEqual(
			(numbers["whatsapp_first_reply_min"]["value"], numbers["whatsapp_first_reply_min"]["source"]),
			(None, "missing"),
		)
		self.assertEqual(numbers["cpm"]["source"], "missing")
		gates = {g["key"]: g for g in out["gates"]}
		self.assertEqual((gates["gate_pixel"]["ok"], gates["gate_pixel"]["detail"]), (False, "71% tagged"))
		self.assertEqual(gates["gate_new_customer_cost"]["detail"], "200 against 185")
		self.assertEqual(gates["gate_whatsapp"]["detail"], "Not entered yet")
		self.assertTrue(gates["gate_frequency"]["ok"])
		self.assertEqual(
			out["lines"],
			[
				{
					"label": "Google Trends: Jarz",
					"value": "62",
					"source": "person",
					"by": {"key": "ali", "full_name": "Ali"},
					"at": "2026-11-23T10:00:00+02:00",
				}
			],
		)
		self.assertEqual(out["actions"], ["note", "add_line", "mark_reviewed"])

	def test_a_given_week_and_not_found(self):
		out = api.scorecard(week_start="2026-11-15")
		assert_matches_shape(out, "results.scorecard")
		self.assertEqual(out["status"], "Reviewed")
		self.assertEqual(out["actions"], ["note", "add_line"])
		self.assertIsNone(api.scorecard(week_start="2026-11-08"))
		self.assertFails("NOT_FOUND", 404)

	def test_creator_reads_and_adds_lines_only(self):
		self.as_(CREATOR)
		self.assertEqual(api.scorecard()["actions"], ["add_line"])

	def test_roles(self):
		for role in (STORY, SERVICE, UPLOADER):
			self.as_(role)
			self.assertIsNone(api.scorecard())
			self.assertFails("NOT_PERMITTED", 403)


class TestScorecardNote(ResultsBase):
	def note(self, **kw):
		return api.scorecard_note(week_start=WEEK, request_id=self.rid(), **kw)

	def test_review_notes_and_agreed_actions(self):
		self.as_(LEAD)
		out = self.note(review_notes="Cost per purchase over the line", actions_agreed="Hold spend")
		assert_matches_shape(out, "results.scorecard_note")
		self.assertEqual(
			(out["review_notes"], out["actions_agreed"], out["status"]),
			("Cost per purchase over the line", "Hold spend", "Filling"),
		)

	def test_a_line_from_any_of_the_three_roles(self):
		for role in (FOUNDER, LEAD, CREATOR):
			self.as_(role)
			out = self.note(line={"label": f"From {role}", "value": "7"})
			self.assertEqual(out["lines"][-1]["label"], f"From {role}")
		self.assertEqual(len(out["lines"]), 4)
		last = out["lines"][-1]
		self.assertEqual(
			(last["source"], last["by"]["key"], last["at"]), ("person", "kareem", "2026-11-25T15:00:00+02:00")
		)
		self.assertEqual(out["actions"], ["add_line"])

	def test_creator_cannot_write_the_review(self):
		self.as_(CREATOR)
		for kw in (dict(review_notes="x"), dict(actions_agreed="x"), dict(mark_reviewed="true")):
			self.assertIsNone(self.note(**kw))
			self.assertFails("NOT_PERMITTED", 403)
		self.assertIsNone(self.site.row("Studio Scorecard", "SC-2026-11-22").get("review_notes"))

	def test_mark_reviewed(self):
		self.as_(LEAD)
		out = self.note(mark_reviewed="true", review_notes="Done")
		self.assertEqual(
			(out["status"], out["reviewed_by"]["key"], out["reviewed_at"]),
			("Reviewed", "ali", "2026-11-25T15:00:00+02:00"),
		)
		self.assertEqual(out["actions"], ["note", "add_line"])

	def test_system_numbers_are_untouched_by_a_note(self):
		self.as_(LEAD)
		before = dict(self.site.row("Studio Scorecard", "SC-2026-11-22"))
		self.note(review_notes="x")
		after = self.site.row("Studio Scorecard", "SC-2026-11-22")
		for field in scorecard_rules.SYSTEM_FIELDS:
			self.assertEqual(before.get(field), after.get(field), field)

	def test_validation(self):
		self.as_(LEAD)
		self.assertIsNone(
			api.scorecard_note(week_start="2026-11-23", review_notes="x", request_id=self.rid())
		)
		self.assertFails("VALIDATION", 422, "week_start")
		self.assertIsNone(self.note())
		self.assertFails("VALIDATION", 422)
		for line in ({"label": "", "value": "1"}, {"label": "x"}, {"label": "x", "value": " "}, '"text"'):
			self.assertIsNone(self.note(line=line))
			self.assertFails("VALIDATION", 422, "line")
		self.assertIsNone(api.scorecard_note(request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "week_start")

	def test_not_found_stale_shadow_roles_replay(self):
		self.as_(LEAD)
		self.assertIsNone(
			api.scorecard_note(week_start="2026-11-08", review_notes="x", request_id=self.rid())
		)
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNone(self.note(review_notes="x", base_modified="2026-11-24T10:00:00+02:00"))
		self.assertFails("STALE", 409)
		assert_matches_shape(self.site.error["error"]["current"], "Scorecard")
		rid = self.rid()
		first = api.scorecard_note(week_start=WEEK, line={"label": "Once", "value": "1"}, request_id=rid)
		again = api.scorecard_note(week_start=WEEK, line={"label": "Once", "value": "1"}, request_id=rid)
		self.assertEqual(first, again)
		self.assertEqual(self.site.count("Studio Scorecard Line", {"label": "Once"}), 1)
		for role in (STORY, SERVICE):
			self.as_(role)
			self.assertIsNone(self.note(review_notes="x"))
			self.assertFails("NOT_PERMITTED", 403)
		self.site.login("ali@example.test", [LEAD], mode="Shadow")
		self.assertIsNone(self.note(review_notes="x"))
		self.assertFails("SHADOW_MODE", 423)


class TestReadSet(ResultsBase):
	def file(self, post="SP-2026-00190", **kw):
		return api.read_set(post_id=post, request_id=self.rid(), **kw)

	def test_file_the_72h_read(self):
		self.as_(CREATOR)
		out = self.file(hold3_pct="24.5", sends="31", reel_len_s="22", avg_watch_s="6.5")
		assert_matches_shape(out, "results.read_set")
		self.assertEqual(
			(out["post_id"], out["piece_id"], out["bucket"], out["filed"], out["due"]),
			("SP-2026-00190", "PC-00237", "72h", True, False),
		)
		self.assertEqual(
			(out["hold3_pct"], out["sends"], out["reel_len_s"], out["avg_watch_s"]), (24.5, 31, 22.0, 6.5)
		)
		self.assertEqual(
			(out["views"], out["reach"]), (900, 1500)
		)  # carried over from the post: he adds only what is missing
		self.assertEqual(
			(out["source"], out["entered_by"], out["opens_on"]), ("hand", "kareem", "2026-11-24")
		)
		self.assertEqual(out["missing"], [])
		row = self.site.rows("Post Results")[-1]
		self.assertEqual((row["age_bucket"], row["source"], row["avg_watch_time_ms"]), ("72h", "hand", 6500))

	def test_the_person_can_correct_the_numbers_from_the_post(self):
		out = self.file(hold3_pct=20, views=1000, shares=12)
		self.assertEqual((out["views"], out["shares"]), (1000, 12))

	def test_window_not_open_yet(self):
		self.assertIsNone(self.file(post="SP-2026-00200", hold3_pct=20))
		self.assertFails("VALIDATION", 422, "bucket")

	def test_other_refusals(self):
		cases = (
			(dict(post="SP-2026-00201", hold3_pct=20), "post_id"),  # a draft is not published
			(dict(hold3_pct=None), "hold3_pct"),
			(dict(hold3_pct=140), "hold3_pct"),
			(dict(hold3_pct=20, bucket="24h"), "bucket"),
		)
		for kw, field in cases:
			self.assertIsNone(self.file(**kw), kw)
			self.assertFails("VALIDATION", 422, field)

	def test_already_filed_answers_with_the_current_read(self):
		self.assertIsNone(self.file(post="SP-2026-00150", hold3_pct=30))
		self.assertFails("ALREADY_DONE", 409)
		current = self.site.error["error"]["current"]
		assert_matches_shape(current, "Read")
		self.assertEqual((current["hold3_pct"], current["views"], current["avg_watch_s"]), (22.0, 6000, 7.5))

	def test_not_found_roles_shadow_replay(self):
		self.assertIsNone(self.file(post="SP-404", hold3_pct=20))
		self.assertFails("NOT_FOUND", 404)
		rid = self.rid()
		first = api.read_set(post_id="SP-2026-00190", hold3_pct=20, request_id=rid)
		self.assertEqual(first, api.read_set(post_id="SP-2026-00190", hold3_pct=20, request_id=rid))
		self.assertEqual(self.site.count("Post Results", {"social_post": "SP-2026-00190"}), 1)
		for role in (STORY, SERVICE):
			self.as_(role)
			self.assertIsNone(self.file(post="SP-2026-00150", hold3_pct=20))
			self.assertFails("NOT_PERMITTED", 403)
		self.site.login("ali@example.test", [LEAD], mode="Shadow")
		self.assertIsNone(self.file(hold3_pct=20))
		self.assertFails("SHADOW_MODE", 423)


class TestByPiece(ResultsBase):
	def test_by_piece_shape_and_content(self):
		out = api.by_piece(**{"from": "2026-11-01", "to": "2026-11-25"})
		assert_matches_shape(out, "results.by_piece")
		self.assertEqual(
			[i["piece"]["id"] for i in out["items"]], ["PC-00078", "PC-00237"]
		)  # newest post first
		third = out["items"][1]
		self.assertEqual(
			third["piece"]["flavours"], [{"id": "blueberry-cheesecake", "name": "Blueberry Cheesecake"}]
		)
		self.assertEqual(
			third["piece"]["verdict"],
			{"label": "RUN", "phase": "final", "stale": False, "sell": 4.3, "pct": 83.0},
		)
		self.assertEqual(third["piece"]["picture"]["id"], "MED-000000310")
		self.assertEqual(third["piece"]["current_version"]["thumb"]["id"], "MED-000000310")
		self.assertEqual((third["best_views"], third["best_hold3"]), (None, None))
		self.assertEqual([r["filed"] for r in third["reads"]], [False])
		self.assertTrue(third["reads"][0]["due"])
		self.assertEqual(third["reads"][0]["missing"], ["hold3_pct"])
		self.assertEqual(third["posts"][0]["permalink"], "https://social.example.test/reel/1/")
		aya = out["items"][0]
		self.assertEqual(
			[p["id"] for p in aya["posts"]], ["SP-2026-00150", "SP-2026-00200"]
		)  # the draft is left out
		self.assertEqual((aya["best_views"], aya["best_hold3"]), (6000, 22.0))
		self.assertEqual([a["name"] for a in aya["ads"]], ["Aya hook", "No spend yet"])
		self.assertEqual(aya["ads"][0]["round_code"], "R2")
		self.assertEqual(aya["ads"][0]["state"], "Testing")

	def test_filters_sort_and_window(self):
		self.assertEqual([i["piece"]["id"] for i in api.by_piece(format="reel")["items"]], ["PC-00078"])
		self.assertEqual(
			[i["piece"]["id"] for i in api.by_piece(persona="Self-treater")["items"]], ["PC-00237"]
		)
		self.assertEqual([i["piece"]["id"] for i in api.by_piece(layer="Hero")["items"]], ["PC-00078"])
		self.assertEqual(
			[i["piece"]["id"] for i in api.by_piece(sort="views")["items"]], ["PC-00078", "PC-00237"]
		)
		self.assertEqual(
			[i["piece"]["id"] for i in api.by_piece(sort="hold3")["items"]], ["PC-00078", "PC-00237"]
		)
		self.assertEqual(
			[i["piece"]["id"] for i in api.by_piece(**{"from": "2026-11-20"})["items"]],
			["PC-00078", "PC-00237"],
		)
		self.assertEqual(
			[i["piece"]["id"] for i in api.by_piece(**{"to": "2026-11-15"})["items"]], ["PC-00078"]
		)
		self.assertIsNone(api.by_piece(sort="best"))
		self.assertFails("VALIDATION", 422, "sort")

	def test_paging(self):
		first = api.by_piece(limit="1")
		self.assertEqual(len(first["items"]), 1)
		second = api.by_piece(limit="1", after=first["next"])
		self.assertNotEqual(first["items"][0]["piece"]["id"], second["items"][0]["piece"]["id"])
		self.assertIsNone(second["next"])
		self.assertIsNone(api.by_piece(after="garbage"))
		self.assertFails("VALIDATION", 422, "after")

	def test_roles(self):
		for role in (CREATOR, STORY, SERVICE):
			self.as_(role)
			self.assertIsNone(api.by_piece())
			self.assertFails("NOT_PERMITTED", 403)
		self.as_(LEAD)
		assert_matches_shape(api.by_piece(), "results.by_piece")


class TestSummary(ResultsBase):
	def summary(self, group_by, **kw):
		return api.summary(group_by=group_by, **{"from": "2026-11-01", "to": "2026-11-25", **kw})

	def test_by_format(self):
		out = self.summary("format")
		assert_matches_shape(out, "results.summary")
		self.assertEqual((out["from"], out["to"], out["group_by"]), ("2026-11-01", "2026-11-25", "format"))
		groups = {g["key"]: g for g in out["groups"]}
		self.assertEqual(set(groups), {"reel", "trial"})
		reel = groups["reel"]
		self.assertEqual((reel["label"], reel["pieces"], reel["posts"], reel["reads"]), ("Reels", 1, 2, 1))
		self.assertEqual((reel["avg_views"], reel["avg_hold3"]), (6000.0, 22.0))
		self.assertEqual(
			(reel["ads"], reel["spend"], reel["purchases"]), (1, 1501, 8)
		)  # October spend is outside the window
		trial = groups["trial"]
		self.assertEqual(
			(trial["label"], trial["posts"], trial["reads"], trial["avg_views"], trial["avg_hold3"]),
			("Trial reels", 1, 0, None, None),
		)
		self.assertEqual((trial["ads"], trial["spend"]), (0, 0))

	def test_every_group_by(self):
		for group_by in ("persona", "situation", "layer", "flavour", "series"):
			assert_matches_shape(self.summary(group_by), "results.summary")
		by_flavour = {g["key"]: g for g in self.summary("flavour")["groups"]}
		self.assertEqual(by_flavour["blueberry-cheesecake"]["pieces"], 1)
		self.assertEqual(by_flavour["none"]["label"], "Not set")
		self.assertEqual(by_flavour["none"]["spend"], 1501)
		by_series = {g["key"]: g for g in self.summary("series")["groups"]}
		self.assertEqual(set(by_series), {"Aya", "none"})

	def test_the_window_decides_what_counts(self):
		out = self.summary("format", **{"from": "2026-11-20", "to": "2026-11-25"})
		self.assertEqual({g["key"] for g in out["groups"]}, {"reel", "trial"})
		self.assertEqual({g["key"]: g["posts"] for g in out["groups"]}, {"reel": 1, "trial": 1})
		empty = self.summary("format", **{"from": "2026-01-01", "to": "2026-01-31"})
		self.assertEqual(empty["groups"], [])

	def test_validation(self):
		for kw, field in (
			(dict(group_by="colour"), "group_by"),
			(dict(group_by=None), "group_by"),
			(dict(group_by="format", **{"from": None}), "from"),
			(dict(group_by="format", **{"to": None}), "to"),
			(dict(group_by="format", **{"from": "2026-11-25", "to": "2026-11-01"}), "to"),
		):
			args = {"from": "2026-11-01", "to": "2026-11-25", **kw}
			self.assertIsNone(api.summary(**args), kw)
			self.assertFails("VALIDATION", 422, field)

	def test_roles(self):
		for role in (CREATOR, STORY, SERVICE):
			self.as_(role)
			self.assertIsNone(self.summary("format"))
			self.assertFails("NOT_PERMITTED", 403)
