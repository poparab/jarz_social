"""One import run from an empty site is final: a second run creates and updates nothing, and the state is identical.

The stub emulates what made the old importer need a second run (``FakeSite.emulate_frappe_saves``): an insert fills
DocField defaults (a Select with no blank option takes its first option), a save sanitises string fields as Frappe does,
and the real Studio Reference / Studio Task controllers run their ``validate``. Rows are invented.
"""

import copy
import unittest

import frappe

from jarz_social.jarz_studio.doctype.studio_reference.studio_reference import StudioReference
from jarz_social.jarz_studio.doctype.studio_task.studio_task import StudioTask
from jarz_social.migrate import verify
from jarz_social.tests.studio._stub import frappe_sanitize
from jarz_social.tests.studio.migrate._export import PREFIX, body
from jarz_social.tests.studio.migrate.test_import_run import Base
from jarz_social.tests.studio.migrate.test_prune import SITE, PruneBase

T = "2026-11-10T10:00:00+00:00"
LO, HI = "‹", "›"


class TestConverges(Base):
	def setUp(self):
		super().setUp()
		self.site.emulate_frappe_saves()
		self.site.validators["Studio Reference"] = lambda doc: StudioReference.validate(doc)
		self.site.validators["Studio Task"] = lambda doc: StudioTask.validate(doc)
		# a reference with no competitor and no market (a Select default must not stay), angle brackets in its words
		self.ex.add("ref", {"id": "ad-3", "status": "new", "created": T, "updated": T,
		                    "body": body(title="Fix <Two words> now", brand="Own", media="reel", text="see <Another bit> here")})
		self.ex.rows["st_shoot"][0]["kit"] = "Tripod <Two more> lens"
		# a done task with no tick time at all
		self.ex.add("st_task", {**self.ex.rows["st_task"][0], "id": 10, "kind": "todo", "text": "Done long ago", "done": 1,
		                        "done_by": "", "done_at": "", "created": "2026-11-03T09:00:00+00:00"})
		self.ex.write()

	def snapshot(self):
		"""Every table as stored; a parent's embedded child list is left out (the child tables hold those rows)."""
		return {dt: [{k: copy.deepcopy(v) for k, v in r.items() if not isinstance(v, list)} for r in rows] for dt, rows in self.site.tables.items()}

	def test_the_second_run_creates_and_updates_nothing(self):
		first = self.run_import()
		self.assertEqual(self.totals(first, "failed"), 0, first["failed"])
		self.assertEqual(self.totals(first, "updated"), 0)  # a document is final when the run that creates it ends
		state = self.snapshot()
		second = self.run_import()
		self.assertEqual((self.totals(second, "created"), self.totals(second, "updated"), self.totals(second, "failed")), (0, 0, 0))
		self.assertEqual(self.snapshot(), state)

	def test_a_claude_made_hand_post_is_repaired_by_a_rerun_and_then_stays(self):
		from jarz_social.tests.studio.migrate._export import _post

		self.ex.add("st_post", _post("ev-60", "cx-1", "Feed carousel", "2026-11-29", "13:00", "planned", team="claude"))
		self.ex.write()
		self.run_import()
		self.assertEqual(self.row("Social Post", "ev-60")["posting_mode"], "By hand")
		self.assertFalse(self.row("Social Post", "ev-60").get("assignee_team"))
		self.row("Social Post", "ev-60")["assignee_team"] = "claude"  # a row the earlier import left on the staging site
		again = self.run_import()
		self.assertEqual((self.totals(again, "updated"), self.totals(again, "failed")), (1, 0))
		self.assertFalse(self.row("Social Post", "ev-60").get("assignee_team"))
		state = self.snapshot()
		last = self.run_import()
		self.assertEqual((self.totals(last, "created"), self.totals(last, "updated"), self.totals(last, "failed")), (0, 0, 0))
		self.assertEqual(self.snapshot(), state)

	def test_words_inside_angle_brackets_are_kept(self):
		self.run_import()
		ref = self.row("Studio Reference", "ad-3")
		self.assertEqual((ref["title"], ref["text"]), (f"Fix {LO}Two words{HI} now", f"see {LO}Another bit{HI} here"))
		self.assertEqual(self.row("Studio Shoot", "sh-1")["kit"], f"Tripod {LO}Two more{HI} lens")
		self.assertEqual(frappe_sanitize(ref["title"]), ref["title"])  # Frappe has nothing left to strip

	def test_a_done_task_without_a_time_gets_its_creation_time_not_now(self):
		self.run_import()
		task = self.row("Studio Task", "10")
		self.assertEqual(str(task["done_at"]), "2026-11-03 11:00:00")  # created 09:00 UTC, Cairo +2
		self.assertFalse(task.get("done_by"))  # nobody is invented

	def test_a_select_default_does_not_stay_on_a_reference_with_no_market(self):
		self.run_import()
		ref = self.row("Studio Reference", "ad-3")
		self.assertFalse(ref.get("market"))
		self.assertFalse(ref.get("remake"))  # "learn" is derived from the default market EG; the old data has none

	def test_a_reference_with_no_market_is_stored_with_an_empty_market_after_one_run(self):
		self.run_import()
		ref = self.row("Studio Reference", "ad-3")
		self.assertEqual(ref["market"], "")  # the Select has a blank first option: Frappe fills nothing in
		self.assertEqual(ref["remake"], "")

	def test_market_selects_have_a_blank_first_option(self):
		doc = frappe.get_doc({"doctype": "Studio Reference", "reference_id": "x", "title": "t", "status": "New"})
		doc.insert()
		self.assertEqual((doc.market, doc.remake), ("", ""))
		self.assertEqual(frappe.get_doc({"doctype": "Studio Competitor", "competitor_key": "c", "competitor_name": "c",
		                                 "competitor_group": "oom", "competitor_status": "Active"}).insert().market, "")

	def test_the_settle_step_still_guards_a_default_a_save_adds(self):
		# a controller (or a schema default) that fills a field on insert: the same run puts the old data back
		def fill(doc):
			if doc.is_new() and not doc.note:
				doc.note = "filled on insert"

		self.site.validators["Studio Flavour"] = fill
		self.run_import()
		self.assertFalse(self.row("Studio Flavour", "tiramisu").get("note"))
		again = self.run_import()
		self.assertEqual((self.totals(again, "created"), self.totals(again, "updated")), (0, 0))

	def test_a_run_that_changes_nothing_saves_nothing(self):
		self.run_import()
		saved = []
		for dt in ("Studio Reference", "Studio Task", "Studio Shoot", "Studio Flavour", "Studio Piece"):
			prev = self.site.validators.get(dt)
			self.site.validators[dt] = (lambda d, prev=prev: (saved.append(d.doctype), prev(d) if prev else None))
		self.run_import()
		self.assertEqual(saved, [])

	def test_the_verify_line_says_zero_after_a_run(self):
		self.run_import()
		r = verify.report(self.ex.dir, PREFIX)
		self.assertEqual(r["second_run"]["n"], 0)
		self.assertIn("second run would change: 0 documents", r["text"])

	def test_the_verify_line_counts_what_a_second_run_would_change(self):
		self.run_import()
		self.row("Studio Task", "10")["done_at"] = None
		r = verify.report(self.ex.dir, PREFIX)
		self.assertEqual(r["second_run"]["by_doctype"], {"Studio Task": 1})
		self.assertIn("second run would change: 1 documents", r["text"])
		self.assertFalse(r["checks"]["a second run would change nothing"])


class TestConvergesWithPrune(PruneBase):
	"""Import + prune, then import + prune again: the second pass creates, updates and deletes nothing."""

	def setUp(self):
		super().setUp()
		self.site.emulate_frappe_saves()
		self.site.validators["Studio Reference"] = lambda doc: StudioReference.validate(doc)
		self.site.validators["Studio Task"] = lambda doc: StudioTask.validate(doc)
		self.ex.add("ref", {"id": "ad-3", "status": "new", "created": T, "updated": T,
		                    "body": body(title="Fix <Two words> now", brand="Own", media="reel", text="see <Another bit> here")})
		self.ex.write()

	def snapshot(self):
		return {dt: [{k: copy.deepcopy(v) for k, v in r.items() if not isinstance(v, list)} for r in rows] for dt, rows in self.site.tables.items()}

	def test_a_second_import_and_prune_changes_nothing(self):
		self.run_import()
		self.hist_pair(1)
		self.hist_pair(2)
		piece = self.stale("Studio Piece", "cx-gone")
		self.stale("Studio Version", "gone-v1", piece=piece["name"])
		first = self.run_import(prune=True, confirm_site=SITE)
		self.assertEqual(first["prune"]["totals"], {"stale": 6, "deleted": 6, "kept": 0})
		self.assertEqual(self.totals(first, "failed"), 0, first["failed"])
		state, calls = self.snapshot(), len(self.calls)
		second = self.run_import(prune=True, confirm_site=SITE)
		self.assertEqual((self.totals(second, "created"), self.totals(second, "updated"), self.totals(second, "failed")), (0, 0, 0))
		self.assertEqual(second["prune"]["totals"], {"stale": 0, "deleted": 0, "kept": 0})
		self.assertEqual((self.snapshot(), len(self.calls)), (state, calls))

	def test_a_row_deleted_in_the_old_studio_between_two_runs_does_not_survive(self):
		self.run_import(prune=True, confirm_site=SITE)
		self.assertIn("ev-12", {r.get("legacy_id") for r in self.rows("Social Post")})
		del self.ex.rows["st_post"][2]  # ev-12 removed in the old system
		self.ex.write()
		rep = self.run_import(prune=True, confirm_site=SITE)
		self.assertEqual(rep["prune"]["per_doctype"]["Social Post"]["deleted_ids"], ["ev-12"])
		self.assertNotIn("ev-12", {r.get("legacy_id") for r in self.rows("Social Post")})


if __name__ == "__main__":
	unittest.main()


class TestConvergesWithSeed(Base):
	"""Import + seed, then import + seed again: nothing is created, updated or saved, and the stored state is identical.

	A decision whose page has no date gets its ``waiting_since`` from the real Studio Decision controller (the time of its
	first save); the second run must leave that stored time alone, as it leaves a reference's derived ``remake``."""

	def setUp(self):
		super().setUp()
		self.site.emulate_frappe_saves()
		self.site.validators["Studio Reference"] = lambda doc: StudioReference.validate(doc)
		self.site.validators["Studio Task"] = lambda doc: StudioTask.validate(doc)
		from jarz_social.tests.studio.migrate.test_import_seed import seed_dir

		self.seed = seed_dir(self)

	def snapshot(self):
		return {dt: [{k: copy.deepcopy(v) for k, v in r.items() if not isinstance(v, list)} for r in rows] for dt, rows in self.site.tables.items()}

	def test_a_decision_with_no_date_keeps_the_time_it_was_first_saved(self):
		self.run_import(seed_dir=self.seed)
		dated, undated = self.row("Studio Decision", "seed:A1:picks:d1"), self.row("Studio Decision", "seed:A1:picks:d3")
		self.assertTrue(undated["waiting_since"])  # the controller filled it
		self.assertEqual(str(dated["answered_at"]), "2026-11-20 10:15:30")

	def test_the_second_import_and_seed_changes_and_saves_nothing(self):
		first = self.run_import(seed_dir=self.seed)
		self.assertEqual(self.totals(first, "failed"), 0, first["failed"])
		state = self.snapshot()
		saved = []
		prev = self.site.validators["Studio Decision"]
		self.site.validators["Studio Decision"] = lambda d: (saved.append(d.name), prev(d))
		second = self.run_import(seed_dir=self.seed)
		self.assertEqual((self.totals(second, "created"), self.totals(second, "updated"), self.totals(second, "failed")), (0, 0, 0))
		self.assertEqual(saved, [])
		self.assertEqual(self.snapshot(), state)

	def test_the_verify_line_covers_import_and_seed_and_says_zero(self):
		self.run_import(seed_dir=self.seed)
		r = verify.report(self.ex.dir, PREFIX, self.seed)
		self.assertEqual(r["second_run"]["n"], 0, r["second_run"])
		self.assertIn("second run would change: 0 documents", r["text"])
