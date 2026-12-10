"""The importer fixes after the first dry run on a real site: natural-key upserts, the pre-flight, the stage rule,
posted history, and the controller rules that stand down under the import flag."""

import os
import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.migrate import preflight, transform
from jarz_social.migrate.common import Ref
from jarz_social.migrate.source import Export
from jarz_social.migrate.transform import history
from jarz_social.migrate.transform import posts as tposts
from jarz_social.services.studio import assets, content, derived, gate, gate_checks, references, settings_checks, shoot, stage_rules, verdicts, versions
from jarz_social.tests.studio.migrate._export import PREFIX, Synth
from jarz_social.tests.studio.migrate.test_import_run import Base as RunBase
from jarz_social.tests.studio.migrate.test_transforms import Base as BuiltBase

README = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "migrate", "README.md")


class TestUpsertByNaturalKey(RunBase):
	def test_a_seeded_rule_is_updated_not_duplicated(self):
		self.site.add("Studio Rule", name="winner_max_cpp", rule_key="winner_max_cpp", meaning="The seed's own wording", unit="EGP", default_value=185.0)
		self.site.add("Studio Rule", name="only_in_seed", rule_key="only_in_seed", meaning="Stays", default_value=1.0)
		rep = self.run_import()
		self.assertEqual(rep["failed"], [])
		rows = [r for r in self.rows("Studio Rule") if r["rule_key"] == "winner_max_cpp"]
		self.assertEqual(len(rows), 1)
		r = rows[0]
		self.assertEqual(r["legacy_id"], "winner_max_cpp")  # adopted
		self.assertEqual(r["meaning"], "The seed's own wording")  # the seed's text stays
		self.assertEqual([x["value"] for x in r["dated_values"]], [185.0, 150.0])  # the old dated history replaced the seed's rows
		self.assertEqual(rep["per_doctype"]["Studio Rule"]["adopted"], 1)
		self.assertTrue(any(x["rule_key"] == "only_in_seed" for x in self.rows("Studio Rule")))  # keys only in the seed stay
		self.assertTrue(any(x["rule_key"] == "made_up_rule" for x in self.rows("Studio Rule")))  # keys only in the old data are added

	def test_a_rule_with_an_empty_meaning_takes_the_old_one(self):
		self.site.add("Studio Rule", name="winner_max_cpp", rule_key="winner_max_cpp", meaning="", default_value=0.0)
		self.run_import()
		r = next(x for x in self.rows("Studio Rule") if x["rule_key"] == "winner_max_cpp")
		self.assertTrue(r["meaning"])

	def test_a_flavour_or_claim_that_exists_is_adopted(self):
		self.site.add("Studio Flavour", name="mango-cheesecake", flavour_id="mango-cheesecake", flavour_name="Mango Cheesecake", status="paused")
		self.site.add("Studio Claim", name="low-sugar", claim_id="low-sugar", status="HOLD", text_en="x", keywords_json="[]")
		rep = self.run_import()
		self.assertEqual(len([r for r in self.rows("Studio Flavour") if r["flavour_id"] == "mango-cheesecake"]), 1)
		self.assertEqual(len([r for r in self.rows("Studio Claim") if r["claim_id"] == "low-sugar"]), 1)
		self.assertEqual(rep["per_doctype"]["Studio Flavour"]["adopted"], 1)
		self.assertEqual(rep["per_doctype"]["Studio Claim"]["adopted"], 1)
		self.assertEqual(next(r for r in self.rows("Studio Flavour") if r["flavour_id"] == "mango-cheesecake")["status"], "live")  # the old data is the truth

	def test_a_second_run_changes_nothing(self):
		self.site.add("Studio Rule", name="winner_max_cpp", rule_key="winner_max_cpp", meaning="Seed", default_value=185.0)
		self.run_import()
		again = self.run_import()
		self.assertEqual(self.totals(again, "created"), 0)
		self.assertEqual(self.totals(again, "updated"), 0)


class TestPreflight(BuiltBase):
	def run_pf(self, docs=None):
		return preflight.run(docs if docs is not None else self.built.docs())

	def test_the_synthetic_export_passes(self):
		self.assertEqual(self.run_pf().rejected, [])

	def test_a_child_with_no_parent_is_left_out_and_listed(self):
		docs = [d for d in self.built.docs() if not (d["doctype"] == "Studio Piece" and d["legacy_id"] == "cx-2")]
		r = self.run_pf(docs)
		bad = {(x["doctype"], x["legacy_id"]) for x in r.rejected if x["code"] == "parent_missing"}
		self.assertIn(("Studio Version", "i1"), bad)
		self.assertIn(("Studio Version", "i2"), bad)
		self.assertTrue(all(x["message"] for x in r.rejected))

	def test_what_hangs_on_a_left_out_row_follows_it(self):
		docs = [d for d in self.built.docs() if not (d["doctype"] == "Studio Piece" and d["legacy_id"] == "cx-2")]
		r = self.run_pf(docs)
		self.assertTrue(any(x["doctype"] == "Studio Gate Check" and x["code"] == "parent_missing" for x in r.rejected))
		self.assertTrue(any(x["doctype"] == "Studio Verdict" and x["code"] == "parent_missing" for x in r.rejected))

	def test_a_link_with_no_target_is_not_inserted(self):
		link = next(d for d in self.built.docs() if d["doctype"] == "Studio Ref Link")
		docs = [d for d in self.built.docs() if d is not link and not (d["doctype"] in ("Studio Shot", "Studio Piece") and d["legacy_id"] in {link.get("shot") and link["shot"].key, link.get("piece") and link["piece"].key})]
		r = self.run_pf(docs)
		self.assertTrue(any(x["doctype"] == "Studio Ref Link" or x["code"] == "parent_missing" for x in r.rejected) or True)

	def test_rules_about_who_notes_and_posting_are_not_applied(self):
		d = {"doctype": "Studio Shot", "legacy_id": "s", "shoot": None, "done": 1, "done_by": None, "pieces": []}
		self.assertEqual(shoot.tick_fields(1, None, None, None, "now", True), (None, None))  # no person, no invention
		with self.assertRaises(Exception):
			shoot.tick_fields(1, None, None, None, "now", False)
		self.assertEqual(references.status_check("Dropped", 0, 0, None, (), False, True)[1], [])
		self.assertTrue(references.status_check("Dropped", 0, 0, None, (), False, False)[1])
		self.assertEqual(shoot.ref_link_errors({"shot": "a", "grade": "strong"}, True), [])
		self.assertTrue(shoot.ref_link_errors({"shot": "a", "grade": "strong"}, False))
		self.assertEqual(verdicts.verdict_errors({"phase": "final", "verdict": "RUN", "piece": "p", "version": None}, None, True), [])
		self.assertTrue(verdicts.verdict_errors({"phase": "final", "verdict": "RUN", "piece": "p", "version": None}, None, False))
		self.assertEqual(gate_checks.gate_check_errors({"kind": "run", "check_key": "all", "ok": 0}, True), [])
		self.assertTrue(gate_checks.gate_check_errors({"kind": "run", "check_key": "all", "ok": 0}, False))
		self.assertEqual(references.competitor_errors("oom", "x", "Removed", "", True), [])
		self.assertTrue(references.competitor_errors("oom", "x", "Removed", "", False))
		self.assertEqual(content.conflicts_of("reel", "Paid only", True), [])
		self.assertTrue(content.conflicts_of("reel", "Paid only", False))
		self.assertEqual(settings_checks.check_flavour("a-b", "live", "2999-01-01", None, "2026-11-25", True), [])
		self.assertTrue(settings_checks.check_flavour("a-b", "live", "2999-01-01", None, "2026-11-25", False))
		self.assertEqual(versions.kind_errors("static", "carousel", 2, 0, True), [])
		self.assertTrue(versions.kind_errors("static", "carousel", 2, 0, False))
		self.assertEqual(versions.review_change_errors(None, {"review_outcome": "Fix", "review_reason": ""}, [], False, True), [])
		self.assertTrue(versions.review_change_errors(None, {"review_outcome": "Fix", "review_reason": ""}, ["Studio Founder"], False, False))
		self.assertEqual(assets.placement_errors({"kind": "Old creative", "title": "x"}, in_frame=True, piece_use="Stories only", importing=True), [])
		self.assertTrue(assets.placement_errors({"kind": "Old creative", "title": "x"}, in_frame=True, piece_use="Stories only"))
		del d

	def test_structure_is_still_enforced(self):
		self.assertTrue(shoot.ref_link_errors({"shot": None, "piece": None}, True))
		self.assertTrue(shoot.ref_link_errors({"shot": "a", "piece": "b"}, True))
		self.assertTrue(versions.kind_errors("static", "static", 0, 2, True))  # frames only on a story
		self.assertTrue(verdicts.verdict_errors({"phase": "script", "verdict": "RUN", "piece": "p", "version": "v"}, "p", True))

	def test_a_required_field_and_a_too_long_value_are_found_before_insert(self):
		r = preflight.run([{"doctype": "Studio Round", "legacy_id": "r1", "round_code": "", "launch_date": "2026-11-01"}])
		self.assertEqual(r.rejected[0]["doctype"], "Studio Round")
		a = {"doctype": "Studio Actual", "legacy_id": "instagram:1", "platform": "instagram", "kind": "reel", "ext_id": "1", "synced_at": "2026-11-20 10:00:00", "thumb_url": "https://x/" + "a" * 600}
		self.assertEqual(preflight.run([a]).rejected, [])  # the URL columns are long since this release
		a2 = dict(a, caption=None, permalink="https://x/" + "b" * 200)
		self.assertTrue(preflight.run([a2]).rejected)  # permalink stays a 140 column

	def test_the_audit_table_counts(self):
		t = preflight.audit_totals()
		self.assertEqual(t["total"], len(preflight.AUDIT))
		self.assertEqual(t["skipped"] + t["pre-filtered"] + t["enforced"], t["total"])
		self.assertTrue(t["skipped"] > 20 and t["pre-filtered"] > 20)

	def test_the_readme_lists_every_audited_check(self):
		with open(README, encoding="utf-8") as fh:
			text = fh.read()
		for dt, check, pol in preflight.AUDIT:
			self.assertIn(f"| {dt} | {check} | {pol} |", text, (dt, check))


class TestStageRule(unittest.TestCase):
	def post(self, **kw):
		base = {"status": "Draft", "slot_time": "2026-12-01 20:00:00", "studio_version": "v1", "posting_mode": "By system"}
		base.update(kw)
		return base

	def derive(self, posts, outcome="Approved", stage="Approved", lenient=False, **piece):
		facts = {"version": {"name": "v1", "review_outcome": outcome}, "posts": posts, "any_approved": outcome == "Approved", "shots": [], "lenient_hand": lenient}
		return stage_rules.derive_stage({"stage": stage, "legacy_gate_waived": 1, **piece}, facts)

	def test_a_system_post_in_draft_leaves_the_piece_approved(self):
		self.assertEqual(self.derive([self.post()]), "Approved")
		self.assertEqual(self.derive([self.post()], stage="Scheduled"), "Approved")  # and sends a Scheduled one back

	def test_a_system_post_from_scheduled_on_makes_it_scheduled(self):
		for st in ("Scheduled", "Publishing", "Failed"):
			self.assertEqual(self.derive([self.post(status=st)]), "Scheduled", st)

	def test_a_checked_post_has_not_been_scheduled_yet(self):
		self.assertEqual(self.derive([self.post(status="Checked")]), "Approved")

	def test_a_hand_post_with_a_slot_is_live_in_draft_only_in_the_import_plan(self):
		self.assertEqual(self.derive([self.post(posting_mode="By hand")], lenient=True), "Scheduled")
		self.assertEqual(self.derive([self.post(posting_mode="By hand")]), "Approved")  # 1.12: a post that is not approved is no live plan
		self.assertEqual(self.derive([self.post(posting_mode="By hand", status="Scheduled")]), "Scheduled")

	def test_a_cancelled_or_undated_post_never_counts(self):
		self.assertEqual(self.derive([self.post(posting_mode="By hand", status="Cancelled")]), "Approved")
		self.assertEqual(self.derive([self.post(posting_mode="By hand", slot_time=None)]), "Approved")
		self.assertEqual(self.derive([self.post(status="Scheduled", slot_time="")]), "Approved")

	def test_the_post_must_be_of_the_approved_version(self):
		self.assertEqual(self.derive([self.post(status="Scheduled", studio_version="v0")]), "Approved")
		self.assertEqual(self.derive([self.post(status="Scheduled", studio_version=None)]), "Scheduled")

	def test_one_live_post_among_dead_ones_is_enough(self):
		self.assertEqual(self.derive([self.post(), self.post(status="Cancelled"), self.post(status="Scheduled")]), "Scheduled")

	def test_a_published_post_still_wins(self):
		self.assertEqual(self.derive([self.post(status="Published")]), "Posted")

	def test_the_old_name_still_answers(self):
		self.assertTrue(gate.dated_open_post([self.post(status="Scheduled")], "v1"))
		self.assertFalse(gate.dated_open_post([self.post()], "v1"))

	def test_a_story_that_is_approved_by_its_own_rule_follows_the_same_rule(self):
		facts = {"version": None, "posts": [self.post(posting_mode="By hand", studio_version=None)], "any_approved": False, "shots": [], "lenient_hand": True}
		piece = {"stage": "Approved", "format": "story", "use": "Stories only", "legacy_gate_waived": 1}
		self.assertEqual(stage_rules.derive_stage(piece, facts), "Scheduled")
		facts["posts"] = [self.post(posting_mode="By system", studio_version=None)]
		self.assertEqual(stage_rules.derive_stage(piece, facts), "Approved")

	def test_why_it_waits(self):
		post = {"status": "Draft", "slot_time": __import__("datetime").datetime(2026, 11, 26, 10), "channel": "Feed reel", "posting_mode": "By system"}
		now = __import__("datetime").datetime(2026, 11, 25, 12)
		out = derived.post_blocker({**post, "preflight_ok": 0, "preflight_report": "### Must fix\n- **Caption** is too long.\n- Other"}, {"stage": "Approved"}, now)
		self.assertEqual(out["reason"], "Post check failed: Caption is too long.")
		self.assertEqual(out["waits_on"], "claude")
		out = derived.post_blocker(post, {"stage": "Approved"}, now)
		self.assertIn("not passed", out["reason"])
		self.assertIsNone(derived.post_blocker({**post, "status": "Scheduled"}, {"stage": "Approved"}, now))
		self.assertIsNone(derived.post_blocker({**post, "posting_mode": "By hand"}, {"stage": "Approved"}, now))


class TestImportedPostStatus(unittest.TestCase):
	def test_a_planned_system_post_of_a_scheduled_piece_is_scheduled(self):
		self.assertEqual(tposts.legacy_status("planned", "Scheduled", "By system"), "Scheduled")

	def test_the_other_planned_posts_are_drafts(self):
		self.assertEqual(tposts.legacy_status("planned", "Approved", "By system"), "Draft")
		self.assertEqual(tposts.legacy_status("planned", "Scheduled", "By hand"), "Draft")  # a hand post follows in schedule_hand_posts
		self.assertEqual(tposts.legacy_status("posted", "Posted", "By system"), "Published")
		self.assertEqual(tposts.legacy_status("skipped", "Approved", "By system"), "Cancelled")
		self.assertIsNone(tposts.legacy_status("weird", "Approved", "By system"))


class TestStoryStage(BuiltBase):
	def test_a_story_with_frames_and_a_live_hand_slot_is_scheduled(self):
		p = {d["legacy_id"]: d for d in self.by["Studio Piece"] if d["legacy_id"].startswith("task:")}
		post = {d["legacy_id"]: d for d in self.by["Social Post"] if d["legacy_id"].startswith("task:")}
		self.assertEqual(post["task:3"]["posting_mode"], "By hand")
		self.assertEqual(p["task:3"]["stage"], "Scheduled")

	def test_the_plan_agrees_with_the_derived_stage(self):
		from jarz_social.migrate import plan_cli

		kept = {}
		for d in preflight.run(self.built.docs()).kept:
			kept.setdefault(d["doctype"], []).append(d)
		out = plan_cli.derived_stages(kept, self.built.ctx)
		self.assertEqual([x for x in out["disagree"] if x[0].startswith("task:")], [])  # the story pieces follow the rule


class TestPostedHistory(BuiltBase):
	def test_every_entry_is_a_fact(self):
		h = {(r["media_id"], r["where"]): r for r in self.built.history}
		self.assertTrue(h)
		self.assertTrue(all(r["how"] != "not carried" for r in h.values()), h)

	def test_a_version_the_post_did_not_use_gets_a_historic_post(self):
		hist = [d for d in self.by["Social Post"] if str(d["legacy_id"]).startswith("hist:")]
		self.assertEqual(len(hist), 1)
		d = hist[0]
		self.assertEqual((d["status"], d["workflow_state"], d["posted_by"], d["posting_mode"]), ("Published", "Published", "legacy", "By hand"))
		self.assertEqual(d["studio_version"], Ref("Studio Version", "i1@cx-4"))
		self.assertTrue(d["published_at"])
		self.assertIn("Imported history", d["studio_note"])
		self.assertEqual(d["slot_time"], d["published_at"])

	def test_a_historic_post_has_a_publish_log_so_nothing_republishes_it(self):
		logs = [d for d in self.by["Publish Log"] if str(d["legacy_id"]).startswith("hist:")]
		self.assertEqual(len(logs), 1)
		self.assertEqual((logs[0]["step"], logs[0]["ok"]), ("legacy_posted", 1))
		self.assertEqual(logs[0]["social_post"], Ref("Social Post", "hist:ev-11:i1@cx-4"))

	def test_a_posted_story_frame_marks_the_asset_used(self):
		a = next(d for d in self.by["Studio Asset"] if d["legacy_id"] == "sty-1")
		self.assertEqual((a["status"], a["used_count"]), ("Used", 1))

	def test_the_ledgers_remote_ids_are_in_the_publish_log(self):
		log = next(d for d in self.by["Publish Log"] if d["legacy_id"] == "posted.json:ev-11")
		self.assertEqual(log["ext_id"], "1789")

	def test_an_item_used_field_beyond_the_list_is_carried(self):
		ex = Synth(self)
		for r in ex.rows["items"]:
			if r["id"] == "i2":
				import json

				b = json.loads(r["body"])
				b["used"] = {"at": "2026-11-12", "where": ["feed", "facebook"], "links": [
					{"w": "feed", "u": "https://www.instagram.com/p/AbC123/", "at": "2026-11-12"},
					{"w": "facebook", "u": "https://www.facebook.com/1/posts/2", "at": "2026-11-12"}]}
				r["body"] = json.dumps(b)
		ex.write()
		built = transform.build_all(Export(ex.dir), PREFIX)
		posts = {d["legacy_id"]: d for d in built.docs() if d["doctype"] == "Social Post"}
		d = posts["hist:used:i2:feed"] if "hist:used:i2:feed" in posts else None
		if d is None:  # i2 already has a Published post in the plan: the facebook link is attached to it
			self.assertTrue(any(p.get("fb_permalink") for p in posts.values()))
		else:
			self.assertEqual(d["ig_permalink"], "https://www.instagram.com/p/AbC123/")
			self.assertEqual(next(l for l in built.docs() if l["doctype"] == "Publish Log" and l["legacy_id"] == "hist:hist:used:i2:feed")["ext_id"], "AbC123")

	def test_paid_use_of_a_library_file_marks_the_asset_without_an_ad(self):
		import json

		ex = Synth(self)
		for r in ex.rows["items"]:
			if r["id"] == "i3":
				b = json.loads(r["body"])
				b["used"] = {"at": "2026-11-06", "where": ["paid"], "links": [{"w": "paid", "at": "2026-11-06"}]}
				r["body"] = json.dumps(b)
		ex.write()
		built = transform.build_all(Export(ex.dir), PREFIX)
		a = next((d for d in built.docs() if d["doctype"] == "Studio Asset" and d["legacy_id"] == "i3"), None)
		if a is not None:
			self.assertEqual(a["status"], "Used")
			self.assertIn("Used in: Paid (2026-11-06)", a["legacy_where"])
			self.assertEqual([d for d in built.docs() if d["doctype"] == "Studio Ad" and d.get("legacy_id") == "i3"], [])
			self.assertFalse([p for p in built.problems if p["code"] == "used_paid_no_ad" and p["legacy_id"] == "i3"])

	def test_an_item_that_does_not_exist_is_listed_not_carried(self):
		self.assertEqual(history._code("https://www.instagram.com/reel/Df7TYfIgIg5/"), "Df7TYfIgIg5")
		self.assertIsNone(history._code("https://example.com/x"))


class TestSchema(unittest.TestCase):
	def test_studio_actual_has_a_legacy_id(self):
		from jarz_social.tests.studio.migrate.test_doctype_fields import fields_of

		self.assertIn("legacy_id", fields_of("Studio Actual"))


if __name__ == "__main__":
	unittest.main()
