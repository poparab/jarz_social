"""Importer: the post carries the piece's last version (hidden or not), history is not duplicated, statics and
carousels are always By hand, a system slot already missed at the export is Failed / Missed. Invented data only."""

import json
import os
import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.migrate import preflight, transform
from jarz_social.migrate.common import Ref
from jarz_social.migrate.source import Export
from jarz_social.migrate.transform import posts as tposts
from jarz_social.migrate.transform import versions as tv
from jarz_social.services.studio import gate, stage_rules
from jarz_social.tests.studio.migrate._export import PREFIX, Synth, _piece, _post, body


def build(test, mutate=None, exported=None):
	ex = Synth(test, mutate)
	if exported:
		with open(os.path.join(ex.dir, "_index.json"), "w", encoding="utf-8") as fh:
			json.dump({"exported": exported}, fh)
	built = transform.build_all(Export(ex.dir), PREFIX)
	return built, built.by_doctype()


def one(by, doctype, legacy_id):
	return next(d for d in by[doctype] if d.get("legacy_id") == legacy_id)


def add_hidden_last_version(rows):
	rows["items"].append({"id": "i8", "ord": 8.0, "status": "open", "updated": "2026-11-10T10:00:00+00:00",
	                      "body": body(title="Hidden cut", kind="video", v=3, hide=True, tags=["Old version"], media=[{"k": "video", "a": "x/h.mp4"}])})  # fmt: skip
	rows["st_version"].append({"id": 9, "piece_id": "cx-4", "media_id": "i8", "ord": 2})


class TestThePostCarriesTheLastVersion(unittest.TestCase):
	def test_a_hidden_last_version_is_the_current_one_and_the_post_carries_it(self):
		built, by = build(self, add_hidden_last_version)
		self.assertEqual(tv.current_version(built.ctx, "cx-4"), "i8")
		self.assertEqual(one(by, "Social Post", "ev-11")["studio_version"], Ref("Studio Version", "i8"))

	def test_the_version_the_post_carries_gets_no_historic_duplicate(self):
		built, by = build(self, add_hidden_last_version)
		hist = {d["legacy_id"] for d in by["Social Post"] if str(d["legacy_id"]).startswith("hist:ev-11:")}
		self.assertNotIn("hist:ev-11:i8", hist)
		self.assertEqual(hist, {"hist:ev-11:i1@cx-4", "hist:ev-11:i2@cx-4"})  # the two older versions of the posted piece

	def test_a_withdrawn_last_version_is_skipped(self):
		def withdrawn(rows):
			add_hidden_last_version(rows)
			rows["items"][-1] = dict(rows["items"][-1], body=body(title="Gone", kind="video", tags=["Withdrawn: wrong price"], media=[{"k": "video", "a": "x/h.mp4"}]))

		built, _by = build(self, withdrawn)
		self.assertEqual(tv.current_version(built.ctx, "cx-4"), "i2@cx-4")

	def test_every_post_of_a_piece_with_versions_has_one(self):
		_built, by = build(self)
		for d in by["Social Post"]:
			if d["legacy_id"] in ("ev-10", "ev-11"):
				self.assertIsInstance(d.get("studio_version"), Ref, d["legacy_id"])

	def test_the_approved_review_stays_on_the_version_the_post_carries(self):
		built, by = build(self, add_hidden_last_version)
		post = one(by, "Social Post", "ev-11")
		ver = one(by, "Studio Version", post["studio_version"].key)
		self.assertEqual(ver["review_outcome"], "Approved")  # a Posted piece's current version is auto-approved on import


class TestHandChannels(unittest.TestCase):
	def test_a_static_or_carousel_made_by_claude_is_by_hand_with_no_poster_assigned(self):
		def more(rows):
			rows["st_post"].append(_post("ev-30", "cx-1", "Feed static", "2026-12-02", "18:00", "planned", team="claude"))
			rows["st_post"].append(_post("ev-31", "cx-1", "Feed carousel", "2026-12-03", "18:00", "planned", team="claude"))
			rows["st_post"].append(_post("ev-32", "cx-1", "Feed reel", "2026-12-04", "18:00", "planned", team="claude"))

		_built, by = build(self, more)
		self.assertEqual(one(by, "Social Post", "ev-30")["posting_mode"], "By hand")
		self.assertEqual(one(by, "Social Post", "ev-31")["posting_mode"], "By hand")
		self.assertEqual(one(by, "Social Post", "ev-32")["posting_mode"], "By system")
		self.assertIsNone(one(by, "Social Post", "ev-30")["assignee_team"])  # who made it is not who posts it: no poster assigned

	def test_the_old_team_is_noted_by_count_and_a_named_person_keeps_the_post(self):
		def more(rows):
			rows["st_post"].append(_post("ev-30", "cx-1", "Feed static", "2026-12-02", "18:00", "planned", team="claude"))
			rows["st_post"].append(_post("ev-31", "cx-1", "Feed carousel", "2026-12-03", "18:00", "planned", team="claude", owner="ali"))
			rows["st_post"].append(_post("ev-33", "cx-1", "Story", "2026-12-04", "18:00", "planned", team="claude"))

		built, by = build(self, more)
		noted = [p["legacy_id"] for p in built.problems if p["code"] == "post_hand_poster_cleared"]
		self.assertEqual(sorted(noted), ["ev-30", "ev-31"])  # a story named claude goes out By system and is not touched
		p31 = one(by, "Social Post", "ev-31")
		self.assertEqual((p31["assignee"], p31["assignee_team"]), (Ref("Studio Person", "ali"), None))
		self.assertEqual(one(by, "Social Post", "ev-33")["assignee_team"], "claude")

	def test_the_plan_proves_no_imported_post_is_left_in_breach_of_the_hand_rule(self):
		from jarz_social.services.studio import post_rules

		def more(rows):
			rows["st_post"].append(_post("ev-30", "cx-1", "Feed static", "2026-12-02", "18:00", "planned", team="claude"))

		built, by = build(self, more)
		pf = preflight.run(built.docs(), None)
		self.assertEqual([r for r in pf.rejected if r["code"] == "post_hand_poster"], [])
		kept = [d for d in pf.kept if d["doctype"] == "Social Post"]
		self.assertTrue(kept)
		self.assertEqual([d["legacy_id"] for d in kept if post_rules.hand_posting_errors(d.get("assignee_team"), d.get("posting_mode"))], [])
		bad = dict(one(by, "Social Post", "ev-30"), assignee_team="claude")  # the pre-flight itself catches a row that would break it
		docs = [bad if (d["doctype"], d.get("legacy_id")) == ("Social Post", "ev-30") else d for d in built.docs()]
		self.assertEqual([r["legacy_id"] for r in preflight.run(docs, None).rejected if r["code"] == "post_hand_poster"], ["ev-30"])

	def test_the_controller_rule_still_refuses_a_live_save_and_stands_down_under_the_import_flag(self):
		from jarz_social.services.studio import post_rules

		self.assertTrue(post_rules.hand_posting_errors("claude", "By hand"))  # a live save is refused
		with open(os.path.join(os.path.dirname(post_rules.__file__), "..", "..", "jarz_social", "doctype", "social_post", "social_post.py"), encoding="utf-8") as fh:
			src = fh.read()
		self.assertLess(src.index("if importing:\n\t\t\treturn errors"), src.index("hand_posting_errors"))  # skipped under the import flag


class TestMissedAtTheExport(unittest.TestCase):
	EXPORTED = "2026-11-26T00:00:00"  # UTC: 02:00 in Cairo

	def mutate(self, rows):
		for pid in ("cx-20", "cx-21", "cx-22"):
			rows["st_piece"].append(_piece(pid, "Scheduled " + pid, "Scheduled", "reel"))
		rows["st_version"] += [{"id": 20 + n, "piece_id": pid, "media_id": "i3", "ord": 0} for n, pid in enumerate(("cx-20", "cx-21", "cx-22"))]
		rows["st_post"] += [
			_post("ev-40", "cx-20", "Feed reel", "2026-11-25", "12:00", "planned"),  # 14 h before the export: past the 3 h grace
			_post("ev-41", "cx-21", "Feed reel", "2026-11-27", "12:00", "planned"),  # ahead
			_post("ev-42", "cx-22", "Trial reel", "2026-11-26", "00:00", "planned"),  # 2 h before the export: inside the grace
			_post("ev-43", "cx-1", "Feed static", "2026-11-01", "12:00", "planned", team="creators"),  # a hand post, long past
		]

	def test_a_past_system_slot_is_failed_as_missed_silently(self):
		built, by = build(self, self.mutate, self.EXPORTED)
		p = one(by, "Social Post", "ev-40")
		self.assertEqual((p["status"], p["workflow_state"], p["studio_fail_kind"]), ("Failed", "Failed", "Missed"))
		self.assertTrue(p["last_error"].startswith("Missed:"))
		self.assertNotIn("Publish Log", [d["doctype"] for d in by.get("Publish Log", []) if d.get("social_post") == Ref("Social Post", "ev-40")])  # no alert row
		self.assertTrue(any(x["code"] == "post_missed_at_export" and x["legacy_id"] == "ev-40" for x in built.problems))

	def test_a_future_or_inside_grace_slot_stays_scheduled(self):
		_built, by = build(self, self.mutate, self.EXPORTED)
		for pid in ("ev-41", "ev-42"):
			self.assertEqual(one(by, "Social Post", pid)["status"], "Scheduled", pid)

	def test_a_hand_post_is_never_decided_missed(self):
		_built, by = build(self, self.mutate, self.EXPORTED)
		p = one(by, "Social Post", "ev-43")
		self.assertEqual(p["posting_mode"], "By hand")
		self.assertNotEqual(p["status"], "Failed")
		self.assertIsNone(p.get("studio_fail_kind"))

	def test_the_clock_is_the_exports_not_the_wall_clock(self):
		_built, by = build(self, self.mutate, "2026-11-20T00:00:00")  # exported before any of the slots
		self.assertEqual(one(by, "Social Post", "ev-40")["status"], "Scheduled")
		_built, by = build(self, self.mutate)  # no stamp: nothing is decided
		self.assertEqual(one(by, "Social Post", "ev-40")["status"], "Scheduled")

	def test_the_piece_whose_only_slot_was_missed_is_approved_not_scheduled(self):
		built, by = build(self, self.mutate, self.EXPORTED)
		self.assertEqual(one(by, "Studio Piece", "cx-20")["stage"], "Approved")
		self.assertEqual(one(by, "Studio Piece", "cx-21")["stage"], "Scheduled")
		kept = {}
		for d in preflight.run(built.docs()).kept:
			kept.setdefault(d["doctype"], []).append(d)
		from jarz_social.migrate import plan_cli

		self.assertEqual([x for x in plan_cli.derived_stages(kept, built.ctx)["disagree"] if x[0] in ("cx-20", "cx-21", "cx-22")], [])

	def test_the_grace_is_the_exports_rule_else_the_seed(self):
		ex = Synth(self)
		self.assertEqual(tposts.grace_hours(Export(ex.dir)), 3.0)  # the seed's trial_grace_h
		ex.add("rule", {"id": 90, "key": "trial_grace_h", "value": "1", "valid_from": "2026-11-13", "note": "", "archived": 0, "created": "x", "updated": "x"})
		ex.write()
		self.assertEqual(tposts.grace_hours(Export(ex.dir)), 1.0)


if __name__ == "__main__":
	unittest.main()
