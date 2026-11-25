"""The seed loader after its first run on a real site: decisions with no options, long texts, the pre-flight and the
dry-run prediction, the partial-then-full re-run, the controller rules, and verify with and without the seed folder.
Synthetic rows only."""

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.jarz_studio.doctype.studio_decision.studio_decision import StudioDecision  # noqa: E402
from jarz_social.migrate import import_seed, verify  # noqa: E402
from jarz_social.migrate.common import Problems, Ref  # noqa: E402
from jarz_social.services.studio import decisions  # noqa: E402
from jarz_social.tests.studio.migrate import test_doctype_fields as fields  # noqa: E402
from jarz_social.tests.studio.migrate._export import PREFIX  # noqa: E402
from jarz_social.tests.studio.migrate.test_import_run import Base  # noqa: E402

LONG = "L" * 300


def opt(key, label="Option", **kw):
	return {"key": key, "label": label, "pros": "p", "cons": "c", "risk": "r", "when_right": "w", **kw}


REPORTS = [
	{"legacy_id": "P1", "title": "Page one", "kind": "Plan", "date": "2026-11-20", "topic": "What the page is about", "url": "https://x.test/p1", "status": "live"},
	{"legacy_id": "P2", "title": "Page two", "kind": "Study", "date": "2026-11-21", "topic": "Two", "url": "https://x.test/p2", "status": "live"},
]


def decision(n_options, name, **kw):
	row = {
		"legacy_id": f"P1:d:{name}", "report_legacy_id": "P1", "question": f"Question {name}?", "context": "why", "status": "open",
		"options": [opt(chr(65 + i), f"Option {i}") for i in range(n_options)] if n_options else None,
		"recommended": None, "picked": None, "picked_label": None, "picked_at": None, "note": None,
	}
	row.update(kw)
	return row


DECISIONS = [
	decision(0, "free", status="answered", picked="Do it", picked_at="2026-11-20T10:15:30.123Z"),  # answered, no options
	decision(0, "open_free"),  # open, no options
	decision(1, "one", status="answered", picked="A", picked_at="2026-11-20T10:00:00.000Z"),
	decision(2, "two"),
	decision(5, "five", status="answered", picked="C", recommended="B", picked_at="2026-11-20T11:00:00.000Z"),
	decision(3, "long", options=[opt("A", LONG), opt("B", "ok"), opt("C", "ok2")]),  # an option label over 140
	decision(0, "nq", question=None, context="Only a description", status="answered", picked="G1", picked_at="2026-11-20T09:00:00.000Z"),
]
BAD = decision(2, "bad", question=None, context=None)  # nothing to use as a question: left out, with the reason


def write_seed(test, decisions_rows=DECISIONS, reports=REPORTS):
	path = tempfile.mkdtemp(prefix="jarz-seed-fix-")
	test.addCleanup(__import__("shutil").rmtree, path, True)
	for name, rows in (("reports.json", reports), ("decisions.json", decisions_rows)):
		with open(os.path.join(path, name), "w", encoding="utf-8") as fh:
			json.dump(rows, fh)
	return path


def docs_of(rows, P=None):
	P = P or Problems()
	return [d for d in (import_seed.decision_doc(r, P) for r in rows) if d]


class TestMapping(unittest.TestCase):
	def test_the_real_seed_keys_are_read(self):
		d = {x["legacy_id"].split(":")[-1]: x for x in docs_of(DECISIONS)}
		self.assertEqual(d["five"]["report"], Ref("Studio Report", "seed:P1"))  # report_legacy_id
		self.assertEqual(d["five"]["answered_at"], "2026-11-20 11:00:00")  # picked_at
		self.assertEqual((d["five"]["picked_idx"], [o["recommended"] for o in d["five"]["options"]]), (3, [0, 1, 0, 0, 0]))  # by option key; recommended by key
		self.assertNotIn("_key", d["five"]["options"][0])
		self.assertEqual(import_seed.report_doc(REPORTS[0], Problems())["summary"], "What the page is about")  # topic

	def test_no_options_keeps_the_answer_as_text_not_as_options(self):
		d = {x["legacy_id"].split(":")[-1]: x for x in docs_of(DECISIONS)}
		self.assertEqual((d["free"]["status"], d["free"]["options"], d["free"]["picked_idx"], d["free"]["answer_text"]), ("Answered", [], None, "Do it"))
		self.assertEqual((d["free"]["answer_kind"], d["open_free"]["answer_kind"]), ("Text", "Text"))
		self.assertEqual((d["open_free"]["status"], d["open_free"]["answer_text"]), ("Open", None))
		self.assertEqual((d["one"]["picked_idx"], d["one"]["answer_kind"]), (1, "Option"))  # one option: an Option question as stored
		self.assertEqual((d["five"]["answer_kind"], d["two"]["answer_kind"]), ("Option", "Option"))
		self.assertIsNone(d["one"]["answer_text"])

	def test_a_page_without_a_question_uses_its_description_and_says_so(self):
		P = Problems()
		d = docs_of(DECISIONS, P)[-1]
		self.assertEqual((d["question"], d["context"]), ("Only a description", None))
		self.assertIn("question_from_context", [p["code"] for p in P.items])
		P2 = Problems()
		self.assertIsNone(import_seed.decision_doc(BAD, P2))
		self.assertEqual([p["code"] for p in P2.items], ["decision_incomplete"])

	def test_transform_keys_are_decision_and_report_fields(self):
		fields.CHILD_DT.setdefault("Studio Decision", {"options": "Studio Decision Option"})
		docs = import_seed.seed_docs(self.seed(), [], Problems())
		self.assertEqual(fields.unknown_keys(docs), {})
		self.assertIn("answer_text", fields.fields_of("Studio Decision"))
		self.assertIn("answer_kind", fields.fields_of("Studio Decision"))
		self.assertNotIn("legacy_answer", fields.fields_of("Studio Decision"))

	def seed(self):
		path = write_seed(self)
		return path

	def test_the_prose_fields_are_not_140_character_data(self):
		for dt, names in (
			("Studio Decision", ("question", "context", "pick_note", "answer_text")),
			("Studio Decision Option", ("label", "pros", "cons", "main_risk", "when_right")),
			("Studio Report", ("summary",)),
		):
			meta = {f["fieldname"]: f for f in fields.doctype_json(dt)["fields"]}
			for n in names:
				self.assertIn(meta[n]["fieldtype"], ("Small Text", "Text"), f"{dt}.{n}")
		reqd = {f["fieldname"]: f.get("reqd") for f in fields.doctype_json("Studio Decision")["fields"]}
		self.assertFalse(reqd["options"])  # the controller asks for 2 to 4 on a new Option decision; a Text question has none


class TestPreflightAndPlan(unittest.TestCase):
	def seed_docs(self):
		path = write_seed(self, DECISIONS + [BAD])
		P = Problems()
		return import_seed.seed_docs(path, [], P), P

	def test_every_decision_with_0_1_2_or_5_options_and_long_text_is_kept(self):
		docs, _ = self.seed_docs()
		pl = import_seed.plan(docs)
		self.assertEqual(pl["refused"], [])
		self.assertEqual(pl["per_doctype"]["Studio Decision"], {"create": 7, "update": 0, "refuse": 0})  # BAD never becomes a document
		self.assertEqual(pl["per_doctype"]["Studio Report"]["create"], 2)
		self.assertEqual(
			pl["notes"],
			{"decisions_without_options": 3, "decisions_with_one_option": 1, "decisions_over_4_options": 1, "open_text_questions": 1},
		)

	def test_the_loader_never_needs_an_exception_to_find_bad_data(self):
		docs, _ = self.seed_docs()
		docs.append({"doctype": "Studio Report", "legacy_id": "seed:LONGTITLE", "title": "T" * 141, "report_kind": "Plan", "report_date": "2026-11-20", "url": None, "created_by": "claude", "archived": 0})
		docs.append({"doctype": "Studio Decision", "legacy_id": "seed:NOPICK", "dedupe_key": "seed:NOPICK", "question": "q", "status": "Answered", "options": [{"label": "a"}], "picked_idx": 3, "raised_by": "claude"})
		docs.append({"doctype": "Studio Decision", "legacy_id": "seed:EMPTYQ", "dedupe_key": "seed:EMPTYQ", "question": None, "status": "Open", "options": [], "raised_by": "claude"})
		docs.append({"doctype": "Studio Decision", "legacy_id": "seed:BADLABEL", "dedupe_key": "seed:BADLABEL", "question": "q", "status": "Open", "options": [{"label": None}], "raised_by": "claude"})
		pl = import_seed.plan(docs)
		codes = {r["legacy_id"]: r["code"] for r in pl["refused"]}
		self.assertEqual(codes, {"seed:LONGTITLE": "data_too_long", "seed:NOPICK": "pick_outside_options", "seed:EMPTYQ": "required_empty", "seed:BADLABEL": "required_empty"})
		self.assertEqual(pl["per_doctype"]["Studio Report"]["refuse"], 1)

	def test_existing_rows_are_updates_and_the_rest_creates(self):
		docs, _ = self.seed_docs()
		have = {"Studio Decision": {d["legacy_id"] for d in docs if d["doctype"] == "Studio Decision" and d["options"]}, "Studio Report": {"seed:P1"}}
		pl = import_seed.plan(docs, have)
		self.assertEqual(pl["per_doctype"]["Studio Decision"], {"create": 3, "update": 4, "refuse": 0})
		self.assertEqual(pl["per_doctype"]["Studio Report"], {"create": 1, "update": 1, "refuse": 0})


class TestRun(Base):
	def run_seed(self, path, **kw):
		return import_seed.run(path, **{"dry_run": False, **kw})

	def test_a_partial_run_then_the_full_run_gives_the_full_state_without_duplicates(self):
		partial = write_seed(self, [r for r in DECISIONS if r.get("options")], [REPORTS[0]])
		full = write_seed(self)
		with mock.patch("jarz_social.services.studio.notify.notify") as tell:
			first = self.run_seed(partial)
			self.assertEqual((first["per_doctype"]["Studio Decision"]["created"], len(self.rows("Studio Decision"))), (4, 4))
			# the first run left the link to the report empty on one row: the full run fills it (updated, not duplicated)
			self.rows("Studio Decision")[0]["report"] = None
			second = self.run_seed(full, dry_run=True)  # on a real site this rolls back; the stub keeps the rows
			pred = second
			third = self.run_seed(full)
		tell.assert_not_called()
		self.assertEqual(len(self.rows("Studio Decision")), 7)
		self.assertEqual(len({r["legacy_id"] for r in self.rows("Studio Decision")}), 7)
		self.assertEqual(len(self.rows("Studio Report")), 2)
		self.assertEqual(second["per_doctype"]["Studio Decision"]["created"], 3)
		self.assertGreaterEqual(second["per_doctype"]["Studio Decision"]["updated"], 1)
		self.assertEqual((third["per_doctype"]["Studio Decision"]["created"], third["per_doctype"]["Studio Decision"]["updated"]), (0, 0))
		# the prediction said exactly what the run did
		p = pred["predicted"]["per_doctype"]["Studio Decision"]
		self.assertEqual((p["create"], p["update"]), (second["per_doctype"]["Studio Decision"]["created"], second["per_doctype"]["Studio Decision"]["updated"] + second["per_doctype"]["Studio Decision"]["skipped"]))
		self.assertEqual(pred["predicted"]["per_doctype"]["Studio Report"], {"create": 1, "update": 1, "refuse": 0})
		self.assertEqual(pred["refused"], [])

	def test_the_prediction_agrees_with_what_the_run_did_on_the_first_and_the_second_run(self):
		self.site.emulate_frappe_saves()
		path = write_seed(self)
		for expect_create in (True, False):
			rep = self.run_seed(path)
			for dt, row in rep["predicted"]["against_executed"].items():
				self.assertTrue(row["agree"], (dt, row))
				self.assertEqual(row["executed"]["failed"], 0)
				if not expect_create:  # second run: everything exists and nothing is rewritten
					self.assertEqual((row["executed"]["create"], row["executed"]["rewritten"]), (0, 0), dt)
					self.assertEqual(row["predicted"]["create"], 0, dt)

	def test_old_decisions_hold_what_the_page_stored(self):
		self.run_seed(write_seed(self))
		free = self.row("Studio Decision", "seed:P1:d:free")
		self.assertEqual((free["status"], free["answer_kind"], free["answer_text"], free.get("picked_idx")), ("Answered", "Text", "Do it", None))
		self.assertEqual(self.rows("Studio Decision")[0]["report"], self.row("Studio Report", "seed:P1")["name"])
		long_row = self.row("Studio Decision", "seed:P1:d:long")
		self.assertEqual(long_row["options"][0]["label"], LONG)

	def test_the_dry_run_report_lists_what_it_refuses(self):
		rows = DECISIONS + [dict(decision(2, "x"), report_legacy_id="NOSUCHPAGE")]
		rep = self.run_seed(write_seed(self, rows), dry_run=True)
		self.assertEqual(rep["refused"], [])  # a missing report is a warning (the link stays empty), not a refusal
		self.assertEqual(rep["failed"], [])


class FakeDecision(StudioDecision):
	"""The real controller on plain attributes (the stub Document does not store fields)."""

	def get(self, key, default=None):
		return getattr(self, key, default)

	def get_doc_before_save(self):
		return self._before


class TestController(unittest.TestCase):
	def setUp(self):
		p = mock.patch.object(frappe, "flags", SimpleNamespace(), create=True)
		p.start()
		self.addCleanup(p.stop)
		for target, val in (("get_roles", lambda *a: ["Studio Founder"]), ("msgprint", lambda *a, **k: None)):
			q = mock.patch.object(frappe, target, val, create=True)
			q.start()
			self.addCleanup(q.stop)
		q = mock.patch("jarz_social.jarz_studio.doctype.studio_decision.studio_decision.person_for_user", lambda u: "abdelrahman")
		q.start()
		self.addCleanup(q.stop)

	def make(self, n=2, before=None, **kw):
		base = dict(question="q", status="Open", dedupe_key="k", legacy_id=None, picked_idx=None, pick_note=None, waiting_since=None)
		base.update(kw)
		d = FakeDecision(options=[{"label": f"o{i}", "recommended": 0} for i in range(n)], **base)
		d._before = before
		return d

	def test_a_new_decision_by_a_person_needs_2_to_4_options(self):
		for n in (0, 1, 5):
			with self.assertRaises(frappe.ValidationError, msg=n):
				self.make(n).validate()
		self.make(2).validate()
		self.make(4).validate()

	def test_a_person_cannot_pass_as_an_imported_decision(self):
		d = self.make(0, legacy_id="seed:x")  # a new Option row without options that claims a legacy id: still refused
		with self.assertRaises(frappe.ValidationError):
			d.validate()

	def test_under_the_import_flag_any_option_count_is_kept(self):
		frappe.flags.in_import_studio = True
		for n in (0, 1, 2, 5):
			d = self.make(n)
			d.validate()
			self.assertTrue(d.waiting_since)

	def test_an_imported_text_question_can_be_answered_or_closed_and_an_answered_one_saves_untouched(self):
		before = self.make(0, legacy_id="seed:x", answer_kind="Text")
		self.make(0, before=before, legacy_id="seed:x", answer_kind="Text", status="Answered", answer_text="Do it").validate()
		self.make(0, before=before, legacy_id="seed:x", answer_kind="Text", status="Withdrawn", pick_note="asked again").validate()
		answered = self.make(0, legacy_id="seed:x", answer_kind="Text", status="Answered", answer_text="Do it")
		self.make(0, before=answered, legacy_id="seed:x", answer_kind="Text", status="Answered", answer_text="Do it").validate()
		with self.assertRaises(frappe.ValidationError):
			self.make(0, before=before, legacy_id="seed:x", answer_kind="Text", status="Answered", picked_idx=1).validate()
		with self.assertRaises(frappe.ValidationError):
			self.make(0, before=before, legacy_id="seed:x", answer_kind="Text", status="Withdrawn", pick_note="").validate()

	def test_the_pure_rules(self):
		founder = ["Studio Founder"]
		text = {"answer_kind": "Text", "status": "Answered", "answer_text": "Do it"}
		self.assertEqual(decisions.evaluate({**text, "status": "Open", "answer_text": None}, text, founder, 0), [])
		self.assertTrue(decisions.evaluate(None, {**text, "answer_text": "  "}, founder, 0))
		self.assertTrue(decisions.evaluate(None, {**text, "picked_idx": 1}, founder, 0))
		self.assertTrue(decisions.evaluate(None, text, founder, 2))  # options on a text question
		self.assertTrue(decisions.evaluate(None, text, ["Studio Service"], 0))
		self.assertTrue(decisions.evaluate(None, {"status": "Answered", "picked_idx": 1, "answer_text": "x"}, founder, 2))  # words on an option question


class TestVerifySeed(Base):
	def setUp(self):
		super().setUp()
		self.seed = write_seed(self)

	def seed_rules_then_import(self):
		from jarz_social.services.studio import rules as rule_seed

		rule_seed.seed_rules()
		self.run_import()

	def test_without_seed_dir_reports_and_decisions_are_skipped_with_a_note(self):
		self.seed_rules_then_import()
		r = verify.report(self.ex.dir, PREFIX)
		self.assertIn("not compared", r["text"])
		self.assertEqual(r["verdict"], "PASS", r["text"])
		self.assertEqual(r["text"].splitlines()[-1], "PASS")

	def test_with_seed_dir_the_counts_come_from_the_seed_files(self):
		self.seed_rules_then_import()
		r = verify.report(self.ex.dir, PREFIX, seed_dir=self.seed)
		self.assertEqual(r["verdict"], "FAIL: documents match the plan, a second run would change nothing", r["text"])  # nothing seeded yet
		import_seed.run(self.seed, export_dir=self.ex.dir, dry_run=False)
		r = verify.report(self.ex.dir, PREFIX, seed_dir=self.seed)
		self.assertEqual(r["verdict"], "PASS", r["text"])
		rows = {x["doctype"]: x for x in r["documents"]}
		self.assertEqual((rows["Studio Decision"]["expected"], rows["Studio Decision"]["on_site"]), (7, 7))
		self.assertEqual((rows["Studio Report"]["expected"], rows["Studio Report"]["on_site"]), (2, 2))
		self.assertIsNone(r["seed_note"])

	def test_a_failing_check_is_named_on_the_last_line(self):
		self.seed_rules_then_import()
		import_seed.run(self.seed, export_dir=self.ex.dir, dry_run=False)
		self.site.tables["Studio Decision"].pop()
		self.row("Studio Piece", "cx-1")["stage"] = "Read"
		r = verify.report(self.ex.dir, PREFIX, seed_dir=self.seed)
		last = r["text"].splitlines()[-1]
		self.assertTrue(last.startswith("FAIL: "), last)
		self.assertIn("documents match the plan", last)
		self.assertIn("pieces per stage equal the plan", last)

	def test_the_rules_are_the_app_seed_plus_the_old_data(self):
		self.seed_rules_then_import()
		r = verify.report(self.ex.dir, PREFIX)
		ru = r["rules"]
		self.assertEqual(ru["expected"], ru["seed"] + ru["only_in_old"])
		self.assertEqual(ru["on_site"], ru["expected"])
		self.assertRegex(r["text"], r"posted history: \d+ of \d+ carried")
		self.site.tables["Studio Rule"].pop()
		self.assertIn("rule keys are the app seed plus the old data", verify.report(self.ex.dir, PREFIX)["verdict"])


if __name__ == "__main__":
	unittest.main()
