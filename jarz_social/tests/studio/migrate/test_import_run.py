"""The importer on the in-memory site: dry run, idempotence, updates, link resolution, refusals, bad documents."""

import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.migrate import import_sqlite, transform, verify
from jarz_social.migrate.import_sqlite import ImportRefused
from jarz_social.tests.studio.migrate._export import PREFIX, Synth
from jarz_social.tests.studio._stub import FakeSite

CHILDREN = {
	"Studio Rule": {"dated_values": "Studio Rule Value"},
	"Studio Moment": {"approved_lines": "Studio Approved Line"},
	"Studio Piece": {"script_lines": "Studio Script Line", "flavours": "Studio Piece Flavour"},
	"Studio Version": {"media": "Studio Version Media", "frames": "Studio Version Frame"},
	"Studio Verdict": {"fixes": "Studio Verdict Fix"},
	"Studio Shot": {"pieces": "Studio Shot Piece"},
	"Studio Reference": {"links": "Studio Reference URL", "made": "Studio Reference Made", "notes": "Studio Note Row"},
	"Studio Competitor": {"notes": "Studio Note Row"},
}


class Base(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.site.tables["Studio Rule"] = []  # the plan counts the import's own documents only
		self.site.login("importer@example.test", [], mode="Shadow")
		self.site.children.update({k: dict(v) for k, v in CHILDREN.items()})
		self.flags = SimpleNamespace()
		p = mock.patch.object(frappe, "flags", self.flags, create=True)
		p.start()
		self.addCleanup(p.stop)
		self.ex = Synth(self)

	def run_import(self, **kw):
		kw.setdefault("legacy_media_prefix", PREFIX)
		kw.setdefault("dry_run", False)
		return import_sqlite.run(self.ex.dir, **kw)

	def rows(self, dt):
		return self.site.rows(dt)

	def row(self, dt, legacy_id):
		return next(r for r in self.rows(dt) if r.get("legacy_id") == legacy_id)

	def totals(self, rep, key):
		return sum(v[key] for v in rep["per_doctype"].values())


class TestRun(Base):
	def test_a_real_run_creates_every_planned_document(self):
		rep = self.run_import()
		plan = {dt: len(ds) for dt, ds in transform.build_all(__import__("jarz_social.migrate.source", fromlist=["x"]).Export(self.ex.dir), PREFIX).by_doctype().items()}
		for dt, n in plan.items():
			self.assertEqual(rep["per_doctype"][dt]["created"], n, dt)
			self.assertEqual(len(self.rows(dt)), n, dt)
		self.assertEqual(self.totals(rep, "failed"), 0, rep["failed"])
		self.assertFalse(rep["dry_run"])

	def test_dry_run_rolls_back_and_reports(self):
		with mock.patch.object(frappe.db, "rollback") as rb, mock.patch.object(frappe.db, "commit") as cm:
			rep = self.run_import(dry_run=True)
		self.assertTrue(rep["dry_run"])
		self.assertGreater(self.totals(rep, "created"), 50)
		rb.assert_called()
		cm.assert_not_called()

	def test_default_is_a_dry_run(self):
		with mock.patch.object(frappe.db, "commit") as cm:
			rep = import_sqlite.run(self.ex.dir, legacy_media_prefix=PREFIX)
		self.assertTrue(rep["dry_run"])
		cm.assert_not_called()

	def test_a_rerun_changes_nothing(self):
		self.run_import()
		before = {dt: len(rows) for dt, rows in self.site.tables.items()}
		rep = self.run_import()
		self.assertEqual((self.totals(rep, "created"), self.totals(rep, "updated"), self.totals(rep, "failed")), (0, 0, 0))
		self.assertGreater(self.totals(rep, "skipped"), 50)
		self.assertEqual({dt: len(rows) for dt, rows in self.site.tables.items()}, before)

	def test_a_changed_source_row_updates_only_that_document(self):
		self.run_import()
		self.ex.rows["st_piece"][1]["title"] = "Reviewed reel, renamed"
		self.ex.rows["st_script_line"][0]["line"] = "English changed"
		self.ex.write()
		rep = self.run_import()
		self.assertEqual((rep["per_doctype"]["Studio Piece"]["updated"], self.totals(rep, "created")), (1, 0))
		piece = self.row("Studio Piece", "cx-2")
		self.assertEqual(piece["title"], "Reviewed reel, renamed")
		self.assertIn("English changed", [l["line"] for l in self.rows("Studio Script Line") if l["parent"] == piece["name"]])
		self.assertEqual(self.totals(rep, "updated"), 1)
		rep = self.run_import()
		self.assertEqual(self.totals(rep, "updated"), 0)

	def test_links_resolve_to_document_names(self):
		rep = self.run_import()
		piece, version = self.row("Studio Piece", "cx-2"), self.row("Studio Version", "i2")
		self.assertEqual(version["piece"], piece["name"])
		self.assertEqual(self.row("Studio Rating", "i1::reem")["version"], self.row("Studio Version", "i1")["name"])
		self.assertEqual(self.row("Studio Moment", "ev-2")["parent_moment"], self.row("Studio Moment", "ev-1")["name"])  # parents first
		self.assertEqual(self.row("Social Post", "ev-10")["studio_version"], version["name"])
		self.assertEqual(self.row("Studio Ad", "1")["round"], self.row("Studio Round", "R1")["name"])
		media = [r for r in self.rows("Studio Version Media") if r["parent"] == version["name"]]
		self.assertEqual(media[0]["media"], self.row("Studio Media", "i2#0")["name"])
		self.assertEqual(rep["unresolved_count"], 0, rep["unresolved"])

	def test_timestamps_are_the_old_ones(self):
		self.run_import()
		self.assertEqual(str(self.row("Studio Piece", "cx-2")["modified"]), "2026-11-07 17:59:42")
		self.assertEqual(str(self.row("Studio Piece", "cx-2")["creation"]), "2026-11-04 12:00:00")

	def test_old_review_outcome_and_waiver_are_kept(self):
		self.run_import()
		self.assertEqual(self.row("Studio Piece", "cx-2")["legacy_gate_waived"], 1)
		self.assertEqual(self.row("Studio Version", "i2")["review_outcome"], "Approved")
		self.assertEqual(self.row("Studio Piece", "cx-2")["stage"], "In review")

	def test_post_status_is_written_after_insert(self):
		self.run_import()
		self.assertEqual(self.row("Social Post", "ev-11")["status"], "Published")
		self.assertEqual(self.row("Social Post", "ev-11")["workflow_state"], "Published")
		self.assertEqual(self.row("Social Post", "ev-12")["status"], "Cancelled")
		self.assertNotIn(self.row("Social Post", "ev-10").get("status"), ("Published", "Cancelled"))

	def test_score_zero_comment_is_not_duplicated(self):
		self.run_import()
		self.run_import()
		self.assertEqual(len(self.rows("Comment")), 1)

	def test_only_runs_the_named_groups(self):
		rep = self.run_import(only=["people", "flavours"])
		self.assertEqual(set(rep["per_doctype"]), {"Studio Person", "Studio Flavour"})
		self.assertEqual(self.rows("Studio Piece"), [])

	def test_unresolved_links_are_listed_not_fatal(self):
		rep = self.run_import(only=["ratings"])  # the versions are not on the site
		self.assertGreater(rep["unresolved_count"], 0)
		self.assertTrue(all("links_to" in u for u in rep["unresolved"]))

	def test_the_import_flag_is_set_during_the_run_and_restored(self):
		seen = []
		self.site.validators["Studio Flavour"] = lambda doc: seen.append(getattr(frappe.flags, "in_import_studio", None))
		self.flags.in_import_studio = "before"
		self.run_import(only=["flavours"])
		self.assertEqual(seen, [True, True])
		self.assertEqual(self.flags.in_import_studio, "before")

	def test_nothing_is_enqueued(self):
		with mock.patch.object(frappe, "enqueue") as enq, mock.patch.object(frappe, "sendmail") as mail:
			self.run_import()
		enq.assert_not_called()
		mail.assert_not_called()

	def test_a_bad_document_is_listed_and_the_run_goes_on(self):
		def refuse(doc):
			if doc.legacy_id == "tiramisu":
				raise frappe.ValidationError("no thanks")

		self.site.validators["Studio Flavour"] = refuse
		rep = self.run_import()
		self.assertEqual(rep["per_doctype"]["Studio Flavour"]["failed"], 1)
		self.assertEqual(rep["failed"][0]["legacy_id"], "tiramisu")
		self.assertIn("no thanks", rep["failed"][0]["error"])
		self.assertEqual(rep["per_doctype"]["Studio Piece"]["created"], 9)  # the rest arrived

	def test_the_copy_manifest_uses_the_prefix(self):
		rep = self.run_import()
		keys = {m["planned_s3_key"] for m in rep["media_copy_manifest"]}
		self.assertTrue(keys and all(k.startswith(PREFIX + "/") for k in keys))
		self.assertTrue(all(m["server_path"] for m in rep["media_copy_manifest"]))

	def test_batches_commit(self):
		with mock.patch.object(frappe.db, "commit") as cm:
			self.run_import(batch_size=20)
		self.assertGreater(cm.call_count, 3)


class TestRefusals(Base):
	def test_live_mode_refuses(self):
		self.site.login("a@example.test", [], mode="Live")
		with self.assertRaises(ImportRefused) as cm:
			self.run_import()
		self.assertIn("Live", str(cm.exception))
		self.assertEqual(self.rows("Studio Piece"), [])

	def test_live_mode_runs_only_when_forced(self):
		self.site.login("a@example.test", [], mode="Live")
		rep = self.run_import(force_live=True, only=["people"])
		self.assertEqual(rep["per_doctype"]["Studio Person"]["created"], 4)

	def test_shadow_mode_is_fine(self):
		self.site.login("a@example.test", [], mode="Shadow")
		self.run_import(only=["people"])
		self.assertEqual(len(self.rows("Studio Person")), 4)

	def test_a_missing_prefix_refuses_when_server_files_exist(self):
		self.site.login("a@example.test", [], mode="Shadow")
		with self.assertRaises(ImportRefused) as cm:
			import_sqlite.run(self.ex.dir, dry_run=False)
		self.assertIn("legacy_media_prefix", str(cm.exception))
		self.assertEqual({k: v for k, v in self.site.tables.items() if v}, {})  # nothing was written

	def test_a_missing_prefix_is_fine_when_no_media_is_imported(self):
		self.site.login("a@example.test", [], mode="Shadow")
		import_sqlite.run(self.ex.dir, dry_run=False, only=["people"])
		self.assertEqual(len(self.rows("Studio Person")), 4)

	def test_a_malformed_prefix_refuses(self):
		for bad in ("review/legacy-xyz", "review/legacy-0123456789abcdef/", "legacy-0123456789abcdef", ""):
			with self.assertRaises(ImportRefused, msg=bad):
				import_sqlite.run(self.ex.dir, dry_run=False, legacy_media_prefix=bad or "x")

	def test_unknown_group_refuses(self):
		with self.assertRaises(ImportRefused):
			self.run_import(only=["nonsense"])


class TestVerify(Base):
	def seed_app_rules(self):
		"""The site holds the rules the app seeds on install, besides the ones the old data brings."""
		from jarz_social.services.studio import rules as rule_seed

		rule_seed.seed_rules()

	def test_a_clean_import_verifies(self):
		self.seed_app_rules()  # install seeds the rules first; the import then adopts them by key
		self.run_import()
		r = verify.report(self.ex.dir, PREFIX)
		self.assertTrue(r["ok"], r["text"])
		self.assertEqual(r["verdict"], "PASS")
		self.assertEqual(r["text"].splitlines()[-1], "PASS")  # the last line is the verdict
		self.assertEqual(r["rules"]["expected"], r["rules"]["on_site"])
		self.assertIn("posted history:", r["text"])
		self.assertEqual(r["rating_checksum"]["source"]["count"], 6)  # 3 ratings + 1 comment + 2 votes skipped (listed)
		self.assertEqual(r["rating_checksum"]["site"]["count"], 3)
		self.assertIn("ALL CHECKS PASS", r["text"])

	def test_live_call_logs_are_not_import_documents(self):
		self.seed_app_rules()
		self.run_import()
		self.site.tables.setdefault("Publish Log", []).append({"name": "PL-live-1", "step": "ads_sync", "ok": 1})
		r = verify.report(self.ex.dir, PREFIX)
		self.assertTrue(r["checks"]["documents match the plan"], r["text"])

	def test_a_lost_rating_fails_the_checksum(self):
		self.run_import()
		self.site.tables["Studio Rating"].pop()
		r = verify.report(self.ex.dir, PREFIX)
		self.assertFalse(r["ok"])
		self.assertFalse(r["checks"]["documents match the plan"])

	def test_orphans_are_counted(self):
		self.run_import()
		self.row("Studio Version", "i2")["piece"] = "PC-gone"
		r = verify.report(self.ex.dir, PREFIX)
		self.assertEqual(r["orphans"]["version without piece"], 1)
		self.assertFalse(r["checks"]["no orphans"])

	def test_stage_counts_are_compared(self):
		self.run_import()
		self.row("Studio Piece", "cx-1")["stage"] = "Read"
		r = verify.report(self.ex.dir, PREFIX)
		self.assertFalse(r["checks"]["pieces per stage equal the plan"])


if __name__ == "__main__":
	unittest.main()
