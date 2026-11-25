"""Reports and decisions from the seed, the export's refnote rows, and the post-import pass (E)."""

import json
import os
import tempfile
import unittest
from unittest import mock

import frappe

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.migrate import import_seed, import_sqlite  # noqa: E402
from jarz_social.migrate.common import Problems, Ref  # noqa: E402
from jarz_social.tests.studio.migrate.test_import_run import Base  # noqa: E402

REPORTS = [
	{"id": "9ecrA2ej", "title": "Creative strategy check", "kind": "Study", "date": "2026-11-25", "summary": "Rules without a strategy.", "url": "https://claude.ai/code/artifact/9ecrA2ej"},
	{"id": "AGmqEJaT", "title": "Spend by hour", "updated": "2026-11-15T09:00:00.000Z", "url": "http://insecure.test/x", "status": "superseded"},
	{"id": "NODATE", "title": "No date"},
	{"title": "No id"},
]
DECISIONS = [
	{"legacy_id": "A1:picks:d1", "question": "Which opener?", "report": "9ecrA2ej", "status": "answered", "picked": "B", "picked_label": "Option two",
	 "options": [{"label": "Option one", "recommended": True, "pros": "p"}, {"label": "Option two", "recommended": True, "view": "both"}, "Keep what we have"],
	 "answered_at": "2026-11-20T10:15:30.250Z", "note": "Do it"},
	{"legacy_id": "A1:picks:d2", "question": "Free text?", "options": None},
	{"legacy_id": "A1:picks:d3", "question": "Open one", "options": [{"label": "Yes"}, {"label": "No"}]},
]
REFNOTES = [
	{"id": "rn-1", "body": json.dumps({"title": "What's working now, week 1", "text": "Reviews win.", "by": "claude", "created": "2026-11-08"})},
	{"id": "rn-2", "body": json.dumps({"title": "Win rates", "winrates": [{"format": 3, "rate": 0.4}], "created": "2026-11-22", "by": "claude"})},
]


def seed_dir(test):
	path = tempfile.mkdtemp(prefix="jarz-seed-")
	test.addCleanup(__import__("shutil").rmtree, path, True)
	for name, rows in (("reports.json", REPORTS), ("decisions.json", DECISIONS)):
		with open(os.path.join(path, name), "w", encoding="utf-8") as fh:
			json.dump(rows, fh)
	return path


class TestPureMapping(unittest.TestCase):
	def test_reports(self):
		P = Problems()
		docs = [d for d in (import_seed.report_doc(r, P) for r in REPORTS) if d]
		self.assertEqual([d["legacy_id"] for d in docs], ["seed:9ecrA2ej", "seed:AGmqEJaT"])
		first, second = docs
		self.assertEqual((first["report_kind"], first["report_date"], first["archived"]), ("Study", "2026-11-25", 0))
		self.assertEqual((second["report_date"], second["archived"], second["url"]), ("2026-11-15", 1, None))
		self.assertEqual(second["report_kind"], "Other")
		codes = sorted(p["code"] for p in P.items)
		self.assertEqual(codes, ["report_date_missing", "report_incomplete", "report_url_not_https"])

	def test_refnote_rows_become_reports_with_the_documented_mapping(self):
		docs = import_seed.refnote_docs(REFNOTES, Problems())
		self.assertEqual([d["legacy_id"] for d in docs], ["refnote:rn-1", "refnote:rn-2"])
		a, b = docs
		self.assertEqual((a["title"], a["summary"], a["created_by"], a["report_date"], a["report_kind"]), ("What's working now, week 1", "Reviews win.", "claude", "2026-11-08", "Weekly working-now"))
		self.assertEqual(json.loads(b["data_json"]), [{"format": 3, "rate": 0.4}])

	def test_decisions(self):
		P = Problems()
		answered, free, opened = (import_seed.decision_doc(r, P) for r in DECISIONS)
		self.assertEqual((answered["status"], answered["picked_idx"], answered["pick_note"]), ("Answered", 2, "Do it"))
		self.assertEqual([o["recommended"] for o in answered["options"]], [1, 0, 0])  # at most one recommended
		self.assertEqual(answered["options"][1]["raised_by_view"], "both")
		self.assertEqual(answered["report"], Ref("Studio Report", "seed:9ecrA2ej"))
		self.assertEqual(answered["answered_at"], "2026-11-20 10:15:30")
		self.assertEqual((free["status"], free["options"]), ("Open", []))
		self.assertEqual((opened["status"], opened["picked_idx"], opened["answered_at"]), ("Open", None, None))
		self.assertIn("decision_without_options", [p["code"] for p in P.items])
		self.assertTrue(all(d["dedupe_key"] == d["legacy_id"] for d in (answered, free, opened)))


class TestRun(Base):
	def run_seed(self, **kw):
		return import_seed.run(self.seed, export_dir=self.ex.dir, **{"dry_run": False, **kw})

	def setUp(self):
		super().setUp()
		self.seed = seed_dir(self)
		for r in REFNOTES:
			self.ex.add("refnote", r)
		self.ex.write()

	def test_the_seed_and_the_refnotes_load_and_a_rerun_changes_nothing(self):
		with mock.patch("jarz_social.services.studio.notify.notify") as tell:
			rep = self.run_seed()
			again = self.run_seed()
		self.assertEqual(rep["per_doctype"]["Studio Report"]["created"], 4)  # 2 from the seed, 2 refnotes
		self.assertEqual(rep["per_doctype"]["Studio Decision"]["created"], 3)
		self.assertEqual((again["per_doctype"]["Studio Report"]["created"], again["per_doctype"]["Studio Decision"]["created"]), (0, 0))
		self.assertEqual(len(self.rows("Studio Decision")), 3)
		tell.assert_not_called()  # an import never notifies
		decision = self.row("Studio Decision", "seed:A1:picks:d1")
		self.assertEqual((decision["status"], decision["picked_idx"]), ("Answered", 2))
		self.assertEqual(decision["report"], self.row("Studio Report", "seed:9ecrA2ej")["name"])
		self.assertIsNone(decision.get("answered_by"))

	def test_a_dry_run_writes_nothing_that_stays(self):
		with mock.patch.object(frappe.db, "rollback") as rb:
			rep = self.run_seed(dry_run=True)
		self.assertTrue(rep["dry_run"])
		rb.assert_called()


class TestPostImportPass(Base):
	def test_the_derived_fields_are_set_and_the_stages_are_only_checked(self):
		with mock.patch.object(frappe, "enqueue", create=True) as enq:
			rep = self.run_import()
		self.assertIn("derived", rep)
		self.assertEqual(rep["stage_check"]["checked"], rep["derived"]["pieces"])
		self.assertGreater(rep["stage_check"]["checked"], 0)
		enq.assert_not_called()  # imported posts never go through scheduling.advance
		self.assertEqual(rep["stage_check"]["disagree_count"], len(rep["stage_check"]["disagree"]))

	def test_a_disagreement_is_reported_and_nothing_is_changed(self):
		from jarz_social.services.studio import lifecycle

		stages = {}
		real = lifecycle.verify_stage

		def spy(piece):
			stages.setdefault(piece, frappe.db.get_value("Studio Piece", piece, "stage"))
			return {"piece": piece, "stage": stages[piece], "derived": "Idea"}

		with mock.patch.object(lifecycle, "verify_stage", spy):
			rep = self.run_import()
		self.assertEqual(rep["stage_check"]["disagree_count"], rep["stage_check"]["checked"])
		for piece, stage in stages.items():
			self.assertEqual(frappe.db.get_value("Studio Piece", piece, "stage"), stage)

	def test_imported_posts_keep_the_status_they_were_imported_with(self):
		self.run_import()
		before = {r["name"]: r["status"] for r in self.rows("Social Post")}
		self.assertTrue(before)
		self.run_import()
		self.assertEqual({r["name"]: r["status"] for r in self.rows("Social Post")}, before)

	def test_verify_stage_is_read_only(self):
		from jarz_social.services.studio import lifecycle

		self.assertIsNone(lifecycle.verify_stage.__defaults__)  # no mode switch: it never writes
		text = open(lifecycle.__file__, encoding="utf-8").read().split("def verify_stage")[1].split("\ndef ")[0]
		self.assertNotIn("_apply_stage", text)
		self.assertNotIn("set_value", text)


if __name__ == "__main__":
	unittest.main()
