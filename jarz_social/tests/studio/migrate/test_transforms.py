"""Every transform on the small synthetic export: the good rows, and the bad rows that must become problems."""

import unittest
from collections import Counter

from jarz_social.migrate import checks, media_keys, transform
from jarz_social.migrate.common import Ref, cairo_dt, date_of, owner_split, slot, time_of
from jarz_social.migrate.source import Export
from jarz_social.tests.studio.migrate._export import PREFIX, Synth


class Base(unittest.TestCase):
	def setUp(self):
		self.ex = Synth(self)
		self.src = Export(self.ex.dir)
		self.built = transform.build_all(self.src, PREFIX)
		self.by = self.built.by_doctype()

	def one(self, doctype, legacy_id):
		return next(d for d in self.by[doctype] if d.get("legacy_id") == legacy_id)

	def codes(self, code=None):
		c = Counter(p["code"] for p in self.built.problems)
		return c if code is None else c.get(code, 0)

	def problem(self, code, legacy_id=None):
		return [p for p in self.built.problems if p["code"] == code and (legacy_id is None or p["legacy_id"] == legacy_id)]


class TestCommon(unittest.TestCase):
	def test_dates_and_times(self):
		self.assertEqual(cairo_dt("2026-11-25T01:43:14+00:00"), "2026-11-25 03:43:14")
		self.assertEqual(cairo_dt("2026-11-10T22:34:20+02:00"), "2026-11-10 22:34:20")
		self.assertEqual(cairo_dt("2026-11-13 20:10"), "2026-11-13 20:10:00")
		self.assertIsNone(cairo_dt("not a date"))
		self.assertIsNone(cairo_dt(""))
		self.assertEqual(date_of("2026-11-01"), "2026-11-01")
		self.assertIsNone(date_of(""))
		self.assertEqual(time_of("9:05"), "09:05:00")
		self.assertIsNone(time_of("25:00"))
		self.assertEqual(slot("2026-11-01", ""), "2026-11-01 12:00:00")  # no time means 12:00
		self.assertIsNone(slot("", "10:00"))

	def test_owner_split(self):
		people = {"ali"}
		self.assertEqual(owner_split("creators", "", people), (None, "creators", None))
		self.assertEqual(owner_split("ali", "claude", people)[0], Ref("Studio Person", "ali"))
		a, t, problem = owner_split("zed", "", people)
		self.assertIsNone(a)
		self.assertIn("zed", problem)


class TestMediaKeys(unittest.TestCase):
	def test_planned_key_uses_the_parameter_prefix(self):
		self.assertEqual(media_keys.planned_s3_key("2026-11-10-x/a.jpg", PREFIX), PREFIX + "/2026-11-10-x/a.jpg")
		self.assertEqual(media_keys.planned_s3_key("/review/media/ref-1/a.jpg", PREFIX), PREFIX + "/ref-1/a.jpg")

	def test_refusals(self):
		with self.assertRaises(ValueError):
			media_keys.planned_s3_key("a/../b.jpg", PREFIX)
		with self.assertRaises(ValueError):
			media_keys.planned_s3_key("a.jpg", "review/legacy-xyz")
		with self.assertRaises(ValueError):
			media_keys.planned_s3_key("", PREFIX)

	def test_locate(self):
		cf = media_keys.locate(media_keys.CLOUDFRONT_PREFIX + "b/x.mp4", PREFIX)
		self.assertEqual((cf["storage"], cf["s3_key"], cf["planned_s3_key"]), ("s3", "review/b/x.mp4", "review/b/x.mp4"))
		sv = media_keys.locate("b/x.mp4", PREFIX)
		self.assertEqual((sv["storage"], sv["s3_key"], sv["server_rel"]), ("review_server", None, "b/x.mp4"))
		self.assertEqual(sv["cdn_url"], "https://erp.orderjarz.com/review/media/b/x.mp4")
		self.assertIsNone(media_keys.locate("b/x.mp4")["planned_s3_key"])  # no prefix, no key
		self.assertIsNone(media_keys.locate(""))


class TestPeopleCatalog(Base):
	def test_people(self):
		self.assertEqual({p["person_key"]: p["studio_role"] for p in self.by["Studio Person"]},
		                 {"abdelrahman": "Founder", "ali": "Marketing Lead", "reem": "Story Lead", "asmaa": "Creator"})  # fmt: skip
		self.assertEqual(self.one("Studio Person", "asmaa")["must_rate"], 0)
		self.assertNotIn("user", self.one("Studio Person", "ali"))  # no login is created

	def test_bad_person_rows_are_problems(self):
		ex = Synth(self, lambda r: r["people"].extend([{"k": "", "n": "x", "role": "creator"}, {"k": "zed", "n": "Zed", "role": "wizard", "admin": 0}]))
		b = transform.build_all(Export(ex.dir), PREFIX)
		codes = Counter(p["code"] for p in b.problems)
		self.assertEqual((codes["person_no_key"], codes["person_role_unknown"]), (1, 1))
		self.assertEqual(len(b.by_doctype()["Studio Person"]), 5)

	def test_flavour_claim(self):
		f = self.one("Studio Flavour", "mango-cheesecake")
		self.assertEqual((f["flavour_name"], f["available_from"], f["name_keywords"]), ("Mango Cheesecake", "2026-11-09", "Mango Cheesecake\nMango"))
		self.assertEqual(self.one("Studio Claim", "low-sugar")["keywords_json"], '["low sugar"]')

	def test_rules(self):
		r = self.one("Studio Rule", "winner_max_cpp")
		self.assertEqual([v["value"] for v in r["dated_values"]], [185.0, 150.0])
		self.assertTrue(r["unit"] and r["meaning"] and r["default_value"] > 0)  # from the registry
		self.assertNotIn("veto_hours", {d["legacy_id"] for d in self.by["Studio Rule"]})
		m = self.one("Studio Rule", "made_up_rule")
		self.assertEqual(m["meaning"], "A rule nobody registered")
		self.assertEqual([v["archived"] for v in m["dated_values"]], [1, 0])  # two live rows on one date: the later wins
		self.assertEqual((self.codes("rule_not_in_registry"), self.codes("rule_duplicate_date")), (1, 1))

	def test_moments(self):
		launch = self.one("Studio Moment", "ev-1")
		self.assertEqual((launch["reveal_time"], launch["launch_stage"], launch["approved_lines"]), ("12:00:00", "live", [{"line": "A line"}]))
		hero = self.one("Studio Moment", "ev-2")
		self.assertEqual((hero["parent_moment"], hero["effective_date"]), (Ref("Studio Moment", "ev-1"), "2026-11-10"))


class TestPieces(Base):
	def test_stage_kept_and_waiver(self):
		stages = {p["legacy_id"]: (p["stage"], p["legacy_gate_waived"], p["archived"]) for p in self.built.by_group["pieces"]}
		self.assertEqual(stages["cx-1"], ("Idea", 0, 0))
		self.assertEqual(stages["cx-2"], ("In review", 1, 0))
		self.assertEqual(stages["cx-3"], ("To shoot", 0, 1))  # archived pieces arrive archived
		self.assertEqual(stages["cx-4"], ("Posted", 1, 0))

	def test_fields_script_lines_flavours(self):
		p = self.one("Studio Piece", "cx-2")
		self.assertEqual((p["assignee"], p["assignee_team"], p["level"], p["launch"]), (Ref("Studio Person", "ali"), None, 2, Ref("Studio Moment", "ev-1")))
		self.assertEqual([l["lang"] for l in p["script_lines"]], ["ar", "en"])  # by lang then ord; the blank line is dropped
		self.assertEqual(p["flavours"], [{"flavour": Ref("Studio Flavour", "mango-cheesecake")}])
		self.assertEqual(self.one("Studio Piece", "cx-4")["assignee_team"], "creators")
		self.assertEqual((self.codes("script_line_bad"), self.codes("flavour_missing") >= 1), (1, True))
		self.assertEqual(p["modified"], "2026-11-07 17:59:42")  # old updated, Cairo time

	def test_bad_selects_become_problems_not_errors(self):
		def mutate(rows):
			rows["st_piece"][0].update(use="Weird use", level=9, stage="Nowhere", fmt="hologram", launch_id="ev-zzz")

		ex = Synth(self, mutate)
		b = transform.build_all(Export(ex.dir), PREFIX)
		d = next(x for x in b.by_group["pieces"] if x["legacy_id"] == "cx-1")
		self.assertEqual((d["use"], d["level"], d["stage"], d["format"], d["launch"]), (None, None, "Idea", "reel", None))
		self.assertEqual({p["code"] for p in b.problems if p["legacy_id"] == "cx-1"}, {"select_value_unknown", "level_out_of_range", "stage_unknown", "format_unknown", "launch_missing"})


class TestVersionsAssets(Base):
	def test_numbering_and_links(self):
		v1, v2 = self.one("Studio Version", "i1"), self.one("Studio Version", "i2")
		self.assertEqual((v1["version_no"], v2["version_no"]), (1, 2))  # by body v, then st_version.ord
		self.assertEqual(self.one("Studio Version", "i1@cx-4")["piece"], Ref("Studio Piece", "cx-4"))  # one item, two pieces
		self.assertEqual(self.codes("item_in_many_pieces"), 1)
		self.assertEqual(self.codes("version_piece_missing"), 1)

	def test_fields(self):
		v = self.one("Studio Version", "i1")
		self.assertEqual(v["tags"], "Old version\nVoted")
		self.assertEqual((v["rating_open"], v["kind"]), (1, "video"))
		v2 = self.one("Studio Version", "i2")
		self.assertEqual((v2["rating_open"], v2["ad_route"], v2["ad_primary"]), (0, "ads + feed", "Primary text"))
		self.assertEqual(v["media"][0]["media"], Ref("Studio Media", "i1#0"))

	def test_review_outcome(self):
		self.assertEqual(self.one("Studio Version", "i2")["review_outcome"], "Approved")  # st_review row names this file
		self.assertEqual(self.one("Studio Version", "i2")["legacy_reviewed_by"], "abdelrahman")
		self.assertNotIn("review_outcome", self.one("Studio Version", "i1"))  # the withdrawn row is dropped

	def test_review_of_a_current_version_at_an_approved_stage(self):
		def mutate(rows):
			rows["st_piece"][1]["stage"] = "Scheduled"
			rows["st_review"].clear()

		b = transform.build_all(Export(Synth(self, mutate).dir), PREFIX)
		v = next(x for x in b.by_group["versions"] if x["legacy_id"] == "i2")
		self.assertEqual(v["review_outcome"], "Approved")
		self.assertIsNone(v.get("legacy_reviewed_by"))  # no reviewer is invented

	def test_assets(self):
		a = {d["legacy_id"]: d for d in self.by["Studio Asset"]}
		self.assertEqual(a["i3"]["kind"], "Kitchen shot")
		self.assertEqual((a["i4"]["kind"], a["i4"]["hidden"]), ("Story frame", 1))
		self.assertEqual(a["i4#1"]["title"], "Story frame (2)")  # more media entries become their own assets
		self.assertEqual(a["i6"]["title"], "i6")  # a damaged body still imports
		self.assertEqual(self.codes("body_not_json"), 1)
		self.assertEqual(a["sty-1"]["kind"], "Story photo")
		self.assertEqual((a["sty-1"]["status"], a["sty-1"]["status_by"], a["sty-1"]["uploaded_by"]), ("Used", Ref("Studio Person", "reem"), None))
		self.assertEqual(a["sty-1"]["flavour"], Ref("Studio Flavour", "mango-cheesecake"))

	def test_media_registry(self):
		m = {d["legacy_id"]: d for d in self.by["Studio Media"]}
		self.assertEqual((m["i1#0"]["storage"], m["i1#0"]["s3_key"]), ("s3", "review/b1/reel-1.mp4"))
		self.assertEqual((m["i2#0"]["storage"], m["i2#0"]["s3_key"], m["i2#0"]["_planned_s3_key"]), ("review_server", None, PREFIX + "/2026-11-05-batch/reel-2.mp4"))
		self.assertNotIn("i5#0", m)  # the same file as i4#0: one Studio Media
		self.assertEqual(self.one("Studio Asset", "i5")["media"], Ref("Studio Media", "i4#0"))
		self.assertEqual(m["story:sty-1"]["sha256"], "a" * 64)
		self.assertIsNone(m["story:sty-1"].get("duration_s"))  # photos carry no duration
		self.assertEqual(self.codes("media_path_refused"), 1)  # '..' never raises
		self.assertEqual(m["comp:rival"]["source"], "legacy_reference")
		self.assertEqual(len(transform.media.copy_manifest(self.by["Studio Media"])), sum(1 for d in m.values() if d["storage"] == "review_server"))

	def test_no_prefix_means_no_planned_key(self):
		b = transform.build_all(self.src, None)
		self.assertTrue(all(d["_planned_s3_key"] is None for d in b.by_group["media"] if d["storage"] == "review_server"))


class TestRatingsVerdicts(Base):
	def test_every_valid_vote_arrives(self):
		r = self.by["Studio Rating"]
		self.assertEqual(len(r), 3)
		self.assertEqual(self.one("Studio Rating", "i1::reem")["version"], Ref("Studio Version", "i1"))
		self.assertEqual(self.one("Studio Rating", "i3::reem")["asset"], Ref("Studio Asset", "i3"))
		self.assertEqual(self.codes("vote_person_missing") + self.codes("vote_item_missing"), 2)  # listed, not silent

	def test_score_zero_is_a_comment(self):
		c = self.by["Comment"][0]
		self.assertEqual((c["reference_doctype"], c["reference_name"], c["comment_type"]), ("Studio Asset", Ref("Studio Asset", "i4"), "Comment"))
		self.assertIn("frame comment", c["content"])

	def test_checksum(self):
		src_sum = checks.source_ratings(self.src)
		self.assertEqual((src_sum["count"], src_sum["sum"]), (6, 16))
		plan = checks.rating_checksum((d["person"].key, d["score"]) for d in self.by["Studio Rating"])
		self.assertEqual((plan["count"], plan["sum"], plan["per_rater"]), (3, 12, {"ali": 1, "reem": 2}))
		self.assertEqual(checks.rating_checksum([("a", 5), ("a", 3), ("b", 1)])["per_rater_sum"], {"a": 8, "b": 1})

	def test_verdicts(self):
		s, f = self.one("Studio Verdict", "1"), self.one("Studio Verdict", "2")
		self.assertEqual((s["phase"], s["version"], [x["fix"] for x in s["fixes"]]), ("script", None, ["one", "two"]))
		self.assertEqual(f["version"], Ref("Studio Version", "i2"))  # newest version created before the verdict
		self.assertEqual(f["judged_on"], "2026-11-06")

	def test_item_label_only_when_no_final_verdict(self):
		def mutate(rows):
			rows["st_verdict"].pop()  # no final verdict on cx-2

		b = transform.build_all(Export(Synth(self, mutate).dir), PREFIX)
		lbl = next(d for d in b.by_doctype()["Studio Verdict"] if d["legacy_id"] == "lbl:i1")
		self.assertEqual((lbl["verdict"], lbl["legacy_label"], lbl["judged_by"], lbl["phase"]), ("RUN", "Run", "review-room", "final"))

	def test_item_label_is_dropped_when_the_version_has_a_final_verdict(self):
		def mutate(rows):
			rows["st_verdict"][1]["created"] = "2026-11-03T09:00:00+00:00"  # judged before cut two existed: it is about i1

		b = transform.build_all(Export(Synth(self, mutate).dir), PREFIX)
		ids = {d["legacy_id"] for d in b.by_doctype()["Studio Verdict"]}
		self.assertNotIn("lbl:i1", ids)
		self.assertEqual(next(d for d in b.by_doctype()["Studio Verdict"] if d["legacy_id"] == "2")["version"], Ref("Studio Version", "i1"))

	def test_hold_label_has_no_verdict(self):
		def mutate(rows):
			rows["st_verdict"].pop()
			rows["items"][0]["body"] = rows["items"][0]["body"].replace('"Run"', '"Hold"')

		b = transform.build_all(Export(Synth(self, mutate).dir), PREFIX)
		lbl = next(d for d in b.by_doctype()["Studio Verdict"] if d["legacy_id"] == "lbl:i1")
		self.assertIsNone(lbl["verdict"])
		self.assertEqual(lbl["legacy_label"], "Hold")

	def test_gate_checks_and_readings(self):
		g = {d["legacy_id"]: d for d in self.by["Studio Gate Check"]}
		self.assertEqual(set(g), {"1", "2"})  # the unknown key is skipped
		self.assertEqual(g["2"]["detail"], "(no detail recorded)")  # a failing check always has a reason
		self.assertEqual(g["1"]["version"], Ref("Studio Version", "i2"))
		r = self.by["Studio Creative Reading"][0]
		self.assertEqual(r["version"], Ref("Studio Version", "i2"))
		self.assertEqual(r["flavours_shown"], [{"flavour": Ref("Studio Flavour", "mango-cheesecake")}])
		self.assertEqual(r["prices_json"], "[120]")


class TestShootsReferences(Base):
	def test_shoots_and_shots(self):
		s = self.one("Studio Shoot", "sh-1")
		self.assertEqual((s["footage"], s["shoot_time"], s["status"]), ("Drive folder A", "10:00:00", "Prep"))
		self.assertNotIn("sh-2", {d["legacy_id"] for d in self.by["Studio Shoot"]})  # archived shoots are not imported
		shot = self.one("Studio Shot", "1")
		self.assertEqual((shot["brief_why"], shot["brief_frame"], shot["done"], shot["done_by"]), ("Because", "9:16", 1, Ref("Studio Person", "ali")))
		self.assertEqual(shot["pieces"], [{"piece": Ref("Studio Piece", "cx-2")}])
		self.assertEqual(self.codes("shot_shoot_missing"), 1)

	def test_competitors(self):
		c = self.one("Studio Competitor", "rival")
		self.assertEqual((c["competitor_group"], c["followers"], c["notes"][0]["text"], c["image"]), ("eg-cafe", 10, "A note", Ref("Studio Media", "comp:rival")))
		g = self.one("Studio Competitor", "gone")
		self.assertEqual((g["competitor_status"], g["removed_why"]), ("Removed", "closed"))

	def test_references(self):
		r = self.one("Studio Reference", "ad-1")
		self.assertEqual(r["status"], "Remade")  # made rows force Remade
		self.assertEqual(r["made"], [{"version": Ref("Studio Version", "i2")}])
		self.assertEqual((r["format_no"], r["hook_no"], r["persona"]), (None, 3, "self"))
		self.assertEqual(r["metrics_json"], '{"reach": 5}')
		self.assertEqual(r["links"], [{"label": "Playbook", "url": "https://example.test/p"}])
		b = self.one("Studio Reference", "ad-2")
		self.assertEqual((b["status"], b["competitor"]), ("New", None))

	def test_ref_links(self):
		l = {d["legacy_id"]: d for d in self.by["Studio Ref Link"]}
		self.assertEqual(set(l), {"1", "2"})
		self.assertEqual((l["1"]["shot"], l["1"]["piece"], l["1"]["grade"]), (Ref("Studio Shot", "1"), None, "strong"))
		self.assertEqual(l["2"]["piece"], Ref("Studio Piece", "cx-2"))


class TestPostsStories(Base):
	def test_post_status_and_channel(self):
		p = self.one("Social Post", "ev-10")
		self.assertEqual((p["status"], p["studio_channel"], p["post_type"], p["trial_reel"], p["share_to_feed"], p["slot_time"]), ("Draft", "Feed reel", "Reel", 0, 1, "2026-11-20 20:00:00"))
		self.assertEqual((p["posting_mode"], p["studio_version"]), ("By system", Ref("Studio Version", "i2")))
		q = self.one("Social Post", "ev-11")
		self.assertEqual((q["status"], q["graduation_flag"], q["trial_reel"], q["posted_how"], q["posted_by"]), ("Published", "Graduate", 1, "hand", "ali"))
		self.assertEqual((q["ig_media_id"], q["ig_permalink"]), ("1789", "https://www.instagram.com/reel/X/"))
		self.assertEqual(q["published_at"], "2026-11-13 16:49:00")
		c = self.one("Social Post", "ev-12")
		self.assertEqual((c["status"], c["skip_reason"], c["slot_time"], c["posting_mode"]), ("Cancelled", "Not posted", "2026-11-01 12:00:00", "By hand"))

	def test_archived_and_unknown_channel_are_not_imported(self):
		ids = {d["legacy_id"] for d in self.by["Social Post"]}
		self.assertNotIn("ev-13", ids)
		self.assertNotIn("ev-14", ids)
		self.assertEqual(self.codes("post_channel_unknown"), 1)

	def test_results_log_actuals(self):
		r = self.by["Post Results"]
		self.assertEqual(len(r), 1)
		self.assertEqual((r[0]["avg_watch_time_ms"], r[0]["hold3_pct"], r[0]["age_bucket"], r[0]["source"]), (5500, 55.5, "72h", "legacy"))
		log = self.by["Publish Log"][0]
		self.assertEqual((log["legacy_id"], log["channel"], log["step"], log["ext_id"]), ("posted.json:ev-11", "Instagram", "legacy_posted", "1789"))
		self.assertEqual(self.codes("ledger_post_missing"), 1)
		act = {d["legacy_id"]: d for d in self.by["Studio Actual"]}
		self.assertEqual(set(act), {"instagram:s1", "instagram:r1"})  # the meta_ads row is not carried
		self.assertEqual(act["instagram:s1"]["post"], Ref("Social Post", "task:2"))  # a task id maps to the story post
		self.assertEqual((act["instagram:r1"]["post"], act["instagram:r1"]["match"]), (None, None))  # an unknown post clears the match

	def test_story_tasks(self):
		p = {d["legacy_id"]: d for d in self.by["Studio Piece"] if d["legacy_id"].startswith("task:")}
		self.assertEqual({k: v["stage"] for k, v in p.items()}, {"task:2": "Posted", "task:3": "Approved", "task:4": "Script", "task:5": "Script", "task:9": "Script"})
		self.assertEqual((p["task:4"]["archived"], p["task:4"]["parked"], p["task:4"]["parked_by"]), (1, "Won't post: no photos", "migration"))
		self.assertEqual((p["task:2"]["format"], p["task:2"]["use"], p["task:2"]["assignee"]), ("story", "Stories only", Ref("Studio Person", "reem")))
		sp = {d["legacy_id"]: d for d in self.by["Social Post"] if d["legacy_id"].startswith("task:")}
		self.assertEqual(set(sp), {"task:2", "task:3", "task:4", "task:5"})  # none without a due date
		self.assertEqual((sp["task:2"]["status"], sp["task:2"]["posted_by"], sp["task:2"]["published_at"]), ("Published", "reem", "2026-11-10 20:30:00"))
		self.assertEqual((sp["task:3"]["status"], sp["task:3"]["posting_mode"], sp["task:3"]["studio_channel"]), ("Draft", "By hand", "Story"))
		self.assertEqual((sp["task:4"]["status"], sp["task:4"]["skip_reason"]), ("Cancelled", "Won't post: no photos"))
		v = {d["legacy_id"]: d for d in self.by["Studio Version"] if d["legacy_id"].startswith("task:")}
		self.assertEqual(set(v), {"task:2", "task:3"})  # only tasks with frames get a version
		self.assertEqual([f["status"] for f in v["task:2"]["frames"]], ["posted", "skipped"])
		self.assertEqual(v["task:2"]["frames"][1]["reason"], "Skipped (no reason recorded)")
		self.assertEqual(len(v["task:3"]["frames"]), 1)  # a frame that is a piece version is skipped
		self.assertEqual((v["task:2"]["review_outcome"], "review_outcome" in v["task:3"]), ("Approved", False))


class TestPaid(Base):
	def test_rounds_ads(self):
		r = self.one("Studio Round", "R1")
		self.assertEqual((r["round_code"], r["launch_date"], r["meta_json"]), ("R1", "2026-11-07", '{"exception": "x"}'))
		a = self.one("Studio Ad", "1")
		self.assertEqual((a["state"], a["version"], a["round"], a["cbo_on"], a["headline_ar"], a["primary_text"]), ("In scale", Ref("Studio Version", "i2"), Ref("Studio Round", "R1"), "2026-11-15", "اسمعوا", "Primary text"))
		b = self.one("Studio Ad", "2")
		self.assertEqual((b["version"], b["legacy_media_id"], b["meta_ad_id"]), (None, "i3", "12025"))  # i3 is not a version

	def test_tasks(self):
		t = {d["legacy_id"]: d for d in self.by["Studio Task"]}
		self.assertEqual(set(t), {"1", "6"})  # stories, ticks and the prep of an archived shoot are not tasks
		self.assertEqual((t["1"]["assignee"], t["1"]["due_time"]), (Ref("Studio Person", "ali"), "09:00:00"))
		self.assertEqual((t["6"]["kind"], t["6"]["shoot"], t["6"]["src_key"]), ("prep", Ref("Studio Shoot", "sh-1"), "jars:sh-1"))


class TestPipeline(Base):
	def test_every_doc_has_legacy_id_and_doctype_order(self):
		docs = self.built.docs()
		self.assertTrue(all(d.get("legacy_id") is not None for d in docs))
		ranks = [transform.DOCTYPE_ORDER.index(d["doctype"]) for d in docs]
		self.assertEqual(ranks, sorted(ranks))

	def test_only_selects_groups(self):
		docs = self.built.docs(["people", "flavours"])
		self.assertEqual({d["doctype"] for d in docs}, {"Studio Person", "Studio Flavour"})

	def test_problem_shape(self):
		for p in self.built.problems:
			self.assertEqual(set(p), {"table", "legacy_id", "code", "message"})

	def test_every_link_points_at_a_record_that_is_in_the_plan(self):
		have = {(d["doctype"], str(d["legacy_id"])) for d in self.built.docs()}
		bad = []

		def walk(d, v):
			if isinstance(v, Ref):
				if (v.doctype, v.key) not in have:
					bad.append((d["doctype"], d["legacy_id"], v))
			elif isinstance(v, dict):
				for x in v.values():
					walk(d, x)
			elif isinstance(v, list):
				for x in v:
					walk(d, x)

		for d in self.built.docs():
			walk(d, {k: v for k, v in d.items() if k != "reference_name"})
		self.assertEqual(bad, [])

	def test_a_bad_row_never_raises(self):
		def mutate(rows):
			for t, rs in rows.items():
				for r in rs:
					for k in list(r):
						if isinstance(r[k], str) and k == "body":
							r[k] = "{broken"

		b = transform.build_all(Export(Synth(self, mutate).dir), PREFIX)
		self.assertTrue(b.problems)
		self.assertTrue(b.docs())


if __name__ == "__main__":
	unittest.main()
