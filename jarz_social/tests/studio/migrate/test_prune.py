"""Prune: rows an earlier import run made that the current plan no longer holds. Made-up data, on the in-memory site.

The stub has no delete: ``fake_delete_doc`` stands in for ``frappe.delete_doc`` (it removes the row and its child rows,
records the call and the import flag it saw, and can be told to refuse a row the way Frappe's link check or an ``on_trash`` would).
"""

import copy
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.migrate import import_sqlite, marks, prune, transform, verify
from jarz_social.tests.studio.migrate._export import PREFIX
from jarz_social.tests.studio.migrate.test_import_run import Base

SITE = "studio-staging.example.test"
OLD = "2026-11-01 09:00:00"


class PruneBase(Base):
	def setUp(self):
		super().setUp()
		frappe.local.site = SITE
		self.calls = []  # (doctype, name, import flag seen, force)
		self.refuse = {}  # (doctype, name) -> message
		for target, value in (
			("delete_doc", self.fake_delete_doc),
			("enqueue", mock.MagicMock()),
			("sendmail", mock.MagicMock()),
			("publish_realtime", mock.MagicMock()),
		):
			p = mock.patch.object(frappe, target, value, create=True)
			p.start()
			self.addCleanup(p.stop)

	def fake_delete_doc(self, doctype, name=None, force=0, ignore_permissions=False, **kw):
		if doctype != marks.MARK:  # the importer's own bookkeeping row goes with its document; not what is being judged
			self.calls.append((doctype, name, bool(getattr(frappe.flags, "in_import_studio", False)), force))
		if (doctype, name) in self.refuse:
			raise frappe.ValidationError(self.refuse[(doctype, name)])
		self.site.tables[doctype] = [r for r in self.rows(doctype) if r.get("name") != name]
		for rows in self.site.tables.values():
			rows[:] = [r for r in rows if not (r.get("parent") == name and r.get("parenttype") == doctype)]

	def enable_rollback(self):
		"""``frappe.db.rollback()`` puts the tables back as they were when this was called (a savepoint rollback is ignored)."""
		snap = copy.deepcopy(self.site.tables)

		def back(*a, **kw):
			if not kw.get("save_point"):
				self.site.tables.clear()
				self.site.tables.update(copy.deepcopy(snap))

		p = mock.patch.object(frappe.db, "rollback", side_effect=back)
		p.start()
		self.addCleanup(p.stop)

	def stale(self, doctype, legacy_id, mark=True, **fields):
		"""A row an earlier run made (it carries a legacy key the plan does not have), with its import mark."""
		row = self.site.add(doctype, legacy_id=legacy_id, **fields)
		if mark:
			marks.write(doctype, row["name"])
		return row

	def prune(self, **kw):
		kw.setdefault("dry_run", False)
		if not kw["dry_run"]:
			kw.setdefault("confirm_site", SITE)
		return prune.run(self.ex.dir, PREFIX, **kw)

	def hist_pair(self, n=1):
		post = self.stale("Social Post", f"hist:gone-{n}", status="Published", title="Old history")
		log = self.stale("Publish Log", f"hist:hist:gone-{n}", social_post=post["name"], step="legacy_posted", ok=1)
		return post, log

	def names(self, dt):
		return {r["name"] for r in self.rows(dt)}


class TestWhatIsDeleted(PruneBase):
	def setUp(self):
		super().setUp()
		self.run_import()

	def test_a_stale_historic_post_and_its_log_rows_go_children_first(self):
		post, log = self.hist_pair()
		rep = self.prune()
		self.assertNotIn(post["name"], self.names("Social Post"))
		self.assertNotIn(log["name"], self.names("Publish Log"))
		self.assertEqual([c[0] for c in self.calls if c[0] in ("Publish Log", "Social Post")], ["Publish Log", "Social Post"])
		self.assertEqual((rep["per_doctype"]["Social Post"]["deleted"], rep["per_doctype"]["Publish Log"]["deleted"]), (1, 1))
		self.assertEqual(rep["per_doctype"]["Social Post"]["deleted_ids"], ["hist:gone-1"])
		self.assertEqual(rep["totals"], {"stale": 2, "deleted": 2, "kept": 0})

	def test_rows_the_plan_holds_are_never_touched(self):
		before = {dt: len(rows) for dt, rows in self.site.tables.items()}
		rep = self.prune()
		self.assertEqual(rep["totals"], {"stale": 0, "deleted": 0, "kept": 0})
		self.assertEqual({dt: len(rows) for dt, rows in self.site.tables.items()}, before)
		self.assertEqual(self.calls, [])

	def test_a_row_with_no_legacy_key_is_never_stale(self):
		mine = self.site.add("Social Post", status="Draft", title="Made by a person in the new app")
		mine_log = self.site.add("Publish Log", social_post=mine["name"], step="x", ok=1)
		self.hist_pair()
		self.prune()
		self.assertIn(mine["name"], self.names("Social Post"))
		self.assertIn(mine_log["name"], self.names("Publish Log"))

	def test_a_log_made_by_the_app_for_a_stale_post_keeps_the_post(self):
		post, log = self.hist_pair()
		app_log = self.site.add("Publish Log", social_post=post["name"], step="published", ok=1)  # no legacy key: the app made it
		rep = self.prune()
		self.assertIn(post["name"], self.names("Social Post"))
		self.assertIn(app_log["name"], self.names("Publish Log"))
		self.assertNotIn(log["name"], self.names("Publish Log"))  # the importer's own log row still goes
		self.assertEqual(rep["per_doctype"]["Social Post"]["kept_by_reason"], {"linked_from_live_documents": 1})
		self.assertEqual(rep["per_doctype"]["Social Post"]["linked_from"], {"Publish Log": 1})

	def test_a_stale_version_with_a_rating_is_kept_and_reported(self):
		piece = self.stale("Studio Piece", "cx-gone")
		ver = self.stale("Studio Version", "gone-v1", piece=piece["name"])
		self.site.add("Studio Rating", version=ver["name"], score=4, legacy_id="gone-v1::reem")  # not in the plan: stale, never deleted
		rep = self.prune()
		self.assertIn(ver["name"], self.names("Studio Version"))
		self.assertIn(piece["name"], self.names("Studio Piece"))  # the chain stops: the kept version still links to it
		self.assertEqual(rep["per_doctype"]["Studio Version"]["kept_by_reason"], {"owns_ratings": 1})
		self.assertEqual(rep["per_doctype"]["Studio Version"]["linked_from"], {"Studio Rating": 1})
		self.assertEqual(rep["per_doctype"]["Studio Piece"]["kept_by_reason"], {"linked_from_live_documents": 1})
		self.assertEqual(rep["per_doctype"]["Studio Rating"]["kept_by_reason"], {"never_deleted": 1})
		self.assertFalse([c for c in self.calls if c[0] == "Studio Rating"])

	def test_a_rating_is_never_deleted_even_when_nothing_else_is_stale(self):
		self.site.add("Studio Rating", version="x", score=3, legacy_id="gone::ali")
		rep = self.prune()
		self.assertEqual(rep["per_doctype"]["Studio Rating"]["deleted"], 0)
		self.assertEqual(self.calls, [])

	def test_a_stale_row_linked_from_a_live_row_is_kept_and_the_chain_is_reported(self):
		piece = self.stale("Studio Piece", "cx-gone")
		ver = self.stale("Studio Version", "gone-v1", piece=piece["name"])
		live = self.row("Social Post", "ev-10")
		live["studio_version"] = ver["name"]  # a live post points at the stale version
		rep = self.prune()
		self.assertIn(ver["name"], self.names("Studio Version"))
		self.assertIn(piece["name"], self.names("Studio Piece"))
		self.assertEqual(rep["per_doctype"]["Studio Version"]["linked_from"], {"Social Post": 1})
		self.assertEqual(rep["per_doctype"]["Studio Version"]["kept_by_reason"], {"linked_from_live_documents": 1})
		self.assertEqual(rep["totals"]["deleted"], 0)
		self.assertEqual(self.calls, [])  # nothing in the chain is deleted

	def test_a_stale_row_linked_only_from_other_stale_rows_goes_with_them(self):
		piece = self.stale("Studio Piece", "cx-gone")
		ver = self.stale("Studio Version", "gone-v1", piece=piece["name"])
		self.prune()
		self.assertEqual([c[0] for c in self.calls], ["Studio Version", "Studio Piece"])
		self.assertNotIn(ver["name"], self.names("Studio Version"))

	def test_a_child_row_of_a_live_document_counts_as_its_parent(self):
		media = self.stale("Studio Media", "gone-media", storage="s3")
		live = self.row("Studio Version", "i2")
		self.site.tables.setdefault("Studio Version Media", []).append(
			{"name": "vm-x", "parent": live["name"], "parenttype": "Studio Version", "media": media["name"]}
		)
		rep = self.prune()
		self.assertIn(media["name"], self.names("Studio Media"))
		self.assertEqual(rep["per_doctype"]["Studio Media"]["linked_from"], {"Studio Version": 1})

	def test_a_dynamic_link_counts(self):
		report = self.stale("Studio Report", "refnote:gone")
		self.site.add("Studio Decision", legacy_id=None, changed_doctype="Studio Report", changed_name=report["name"], status="Open")
		rep = self.prune()
		self.assertIn(report["name"], self.names("Studio Report"))
		self.assertEqual(rep["per_doctype"]["Studio Report"]["linked_from"], {"Studio Decision": 1})

	def test_excluded_doctypes_are_never_looked_at(self):
		self.site.add("Studio Rule", legacy_id="gone-rule", rule_key="gone_rule")
		self.site.add("Studio Person", legacy_id="gone-person", person_key="gone")
		self.site.add("Comment", reference_doctype="Studio Version", reference_name="x", content="c")
		rep = self.prune()
		self.assertEqual(rep["totals"]["stale"], 0)
		self.assertEqual(self.calls, [])
		for dt in ("Comment", "Studio Rule", "Studio Person"):
			self.assertIn(dt, rep["excluded"])


class TestWhatStays(PruneBase):
	def setUp(self):
		super().setUp()
		self.run_import()

	def test_a_stale_row_saved_in_the_new_system_is_kept(self):
		post, log = self.hist_pair()
		self.site.set_value("Social Post", post["name"], "title", "Edited by Ali")  # bumps modified, as a save does
		rep = self.prune()
		self.assertIn(post["name"], self.names("Social Post"))
		self.assertEqual(rep["per_doctype"]["Social Post"]["kept_by_reason"], {"changed_since_import": 1})
		self.assertNotIn(log["name"], self.names("Publish Log"))

	def test_a_stale_row_the_importer_only_adopted_is_kept(self):
		row = self.site.add("Studio Flavour", legacy_id="gone-flavour", flavour_id="gone")
		marks.write("Studio Flavour", row["name"], adopted=True)
		rep = self.prune()
		self.assertIn(row["name"], self.names("Studio Flavour"))
		self.assertEqual(rep["per_doctype"]["Studio Flavour"]["kept_by_reason"], {"adopted": 1})

	def test_a_row_with_no_mark_is_kept_unless_the_operator_gives_the_time_of_the_last_import(self):
		post = self.stale("Social Post", "hist:gone-1", mark=False)
		rep = self.prune(dry_run=True)
		self.assertEqual(rep["per_doctype"]["Social Post"]["kept_by_reason"], {"no_import_mark": 1})
		post["modified"] = __import__("datetime").datetime(2026, 11, 20, 10, 0, 0)
		rep = self.prune(unmarked_untouched_since="2026-11-21 00:00:00")
		self.assertEqual(rep["per_doctype"]["Social Post"]["deleted"], 1)

	def test_a_row_with_no_mark_saved_after_the_stated_time_is_kept(self):
		post = self.stale("Social Post", "hist:gone-1", mark=False)
		post["modified"] = __import__("datetime").datetime(2026, 11, 22, 10, 0, 0)
		rep = self.prune(unmarked_untouched_since="2026-11-21 00:00:00")
		self.assertEqual(rep["per_doctype"]["Social Post"]["kept_by_reason"], {"changed_since_import": 1})

	def test_a_refusal_by_frappe_keeps_the_row_and_what_it_still_links_to(self):
		piece = self.stale("Studio Piece", "cx-gone")
		ver = self.stale("Studio Version", "gone-v1", piece=piece["name"])
		self.refuse[("Studio Version", ver["name"])] = "A locked version cannot be deleted."
		rep = self.prune()
		self.assertIn(ver["name"], self.names("Studio Version"))
		self.assertIn(piece["name"], self.names("Studio Piece"))
		self.assertEqual(rep["per_doctype"]["Studio Version"]["kept_by_reason"], {"refused_by_frappe": 1})
		self.assertEqual(rep["per_doctype"]["Studio Piece"]["kept_by_reason"], {"linked_from_live_documents": 1})
		self.assertEqual([c[0] for c in self.calls], ["Studio Version"])  # the piece was never even tried


class TestGuards(PruneBase):
	def setUp(self):
		super().setUp()
		self.run_import()
		self.post, self.log = self.hist_pair()

	def assertNothingChanged(self):
		self.assertIn(self.post["name"], self.names("Social Post"))
		self.assertEqual(self.calls, [])

	def test_refuses_in_live_mode_dry_or_real(self):
		self.site.login("importer@example.test", [], mode="Live")
		for kw in ({"dry_run": True}, {"dry_run": False}):
			with self.assertRaises(prune.PruneRefused) as cm:
				self.prune(**kw)
			self.assertIn("Shadow", str(cm.exception))
		self.assertNothingChanged()

	def test_refuses_a_real_run_with_a_wrong_or_missing_site_name(self):
		for wrong in (None, "", "other-site.example.test"):
			with self.assertRaises(prune.PruneRefused):
				prune.run(self.ex.dir, PREFIX, dry_run=False, confirm_site=wrong)
		self.assertNothingChanged()

	def test_a_real_run_needs_a_site_to_compare_with(self):
		frappe.local.site = None
		with self.assertRaises(prune.PruneRefused):
			prune.run(self.ex.dir, PREFIX, dry_run=False, confirm_site=SITE)
		self.assertNothingChanged()

	def test_a_dry_run_needs_no_site_name_and_deletes_nothing(self):
		self.enable_rollback()
		before = copy.deepcopy(self.site.tables)
		rep = prune.run(self.ex.dir, PREFIX)  # dry_run defaults to True
		self.assertTrue(rep["dry_run"])
		self.assertEqual(self.site.tables, before)

	def test_the_dry_run_predicts_exactly_what_the_real_run_deletes(self):
		self.hist_pair(2)
		piece = self.stale("Studio Piece", "cx-gone")
		self.stale("Studio Version", "gone-v1", piece=piece["name"])
		kept_post = self.stale("Social Post", "hist:gone-9")
		self.site.set_value("Social Post", kept_post["name"], "title", "Edited")
		self.enable_rollback()
		dry = self.prune(dry_run=True)
		self.assertGreater(dry["totals"]["deleted"], 3)
		dry_calls, self.calls[:] = list(self.calls), []
		real = self.prune()
		self.assertEqual({k: v for k, v in real.items() if k != "dry_run"}, {k: v for k, v in dry.items() if k != "dry_run"})
		self.assertEqual(self.calls, dry_calls)

	def test_the_import_flag_is_set_for_every_delete_and_restored_after(self):
		before = getattr(frappe.flags, "in_import_studio", None)
		self.prune()
		self.assertTrue(self.calls)
		self.assertTrue(all(c[2] for c in self.calls))
		self.assertEqual(getattr(frappe.flags, "in_import_studio", None), before)

	def test_deletes_are_not_forced_and_send_nothing(self):
		self.prune()
		self.assertTrue(all(not c[3] for c in self.calls))
		frappe.enqueue.assert_not_called()
		frappe.sendmail.assert_not_called()
		frappe.publish_realtime.assert_not_called()

	def test_apply_plan_refuses_without_the_import_flag(self):
		with self.assertRaises(prune.PruneRefused):
			prune.apply_plan([], dry_run=True)

	def test_a_real_run_commits_and_a_dry_run_does_not(self):
		with mock.patch.object(frappe.db, "commit") as cm:
			self.prune(dry_run=True)
			cm.assert_not_called()
			self.prune()
			cm.assert_called_once()

	def test_seed_rows_are_only_judged_when_a_seed_dir_was_given(self):
		seed = self.stale("Studio Decision", "seed:old-decision")
		refnote = self.stale("Studio Report", "refnote:old-note")
		rep = self.prune()
		self.assertIn(seed["name"], self.names("Studio Decision"))
		self.assertNotIn(refnote["name"], self.names("Studio Report"))  # a refnote row comes from the export itself
		self.assertNotIn("Studio Decision", rep["per_doctype"])


class TestImportWithPrune(PruneBase):
	def test_the_default_import_deletes_nothing(self):
		self.run_import()
		post, _log = self.hist_pair()
		rep = self.run_import()
		self.assertIn(post["name"], self.names("Social Post"))
		self.assertNotIn("prune", rep)
		self.assertEqual(self.calls, [])

	def test_an_import_with_prune_reports_its_numbers(self):
		self.run_import()
		self.hist_pair()
		rep = self.run_import(prune=True, confirm_site=SITE)
		self.assertEqual(rep["prune"]["totals"], {"stale": 2, "deleted": 2, "kept": 0})
		self.assertEqual(self.totals(rep, "created") + self.totals(rep, "updated"), 0)

	def test_an_import_dry_run_with_prune_deletes_nothing_and_rolls_back(self):
		self.run_import()
		self.hist_pair()
		self.enable_rollback()
		before = copy.deepcopy(self.site.tables)
		rep = self.run_import(prune=True, dry_run=True)
		self.assertEqual(rep["prune"]["totals"]["deleted"], 2)
		self.assertEqual(self.site.tables, before)

	def test_a_real_import_with_prune_needs_the_site_name_before_it_writes_anything(self):
		self.hist_pair()
		with self.assertRaises(prune.PruneRefused):
			self.run_import(prune=True)
		self.assertEqual(self.rows("Studio Piece"), [])  # not even the upserts ran

	def test_an_import_with_prune_refuses_in_live_mode_even_when_forced(self):
		self.site.login("importer@example.test", [], mode="Live")
		with self.assertRaises(prune.PruneRefused):
			self.run_import(prune=True, force_live=True, confirm_site=SITE)

	def test_prune_cannot_be_combined_with_only(self):
		with self.assertRaises(import_sqlite.ImportRefused):
			self.run_import(prune=True, only=["pieces"], confirm_site=SITE)


class TestMarks(PruneBase):
	def test_the_importer_marks_what_it_writes_with_the_modified_time_it_ended_on(self):
		self.run_import()
		posts = self.rows("Social Post")
		self.assertTrue(posts)
		held = marks.load()
		for r in posts:
			self.assertEqual(str(held[("Social Post", r["name"])]["stamped_modified"]), str(r["modified"]))
			self.assertEqual(held[("Social Post", r["name"])]["adopted"], 0)

	def test_a_row_the_importer_adopts_is_marked_adopted(self):
		self.run_import()
		flav = self.row("Studio Flavour", "tiramisu")
		flav["legacy_id"] = None  # as if the app had made it before the import
		self.site.tables["Studio Import Mark"] = [m for m in self.rows("Studio Import Mark") if m["ref_name"] != flav["name"]]
		self.run_import()
		self.assertEqual(marks.load()[("Studio Flavour", flav["name"])]["adopted"], 1)

	def test_a_second_run_writes_no_mark(self):
		self.run_import()
		held = copy.deepcopy(self.rows("Studio Import Mark"))
		self.run_import()
		self.assertEqual(self.rows("Studio Import Mark"), held)


class TestPure(unittest.TestCase):
	def test_the_plan_is_never_stale_against_itself(self):
		plan = [{"doctype": "Social Post", "legacy_id": "ev-1"}, {"doctype": "Studio Asset", "legacy_id": "i4#1"}, {"doctype": "Studio Piece", "legacy_id": 7}]
		site = [{"doctype": d["doctype"], "name": f"N{i}", "legacy_id": str(d["legacy_id"])} for i, d in enumerate(plan)]
		self.assertEqual(prune.stale(plan, site), [])

	def test_stale_ignores_blank_keys_and_excluded_doctypes(self):
		site = [
			{"doctype": "Social Post", "name": "a", "legacy_id": ""},
			{"doctype": "Social Post", "name": "b", "legacy_id": None},
			{"doctype": "Studio Rule", "name": "c", "legacy_id": "x"},
			{"doctype": "Social Post", "name": "d", "legacy_id": "hist:1"},
		]
		self.assertEqual([r["name"] for r in prune.stale([], site)], ["d"])

	def test_order_puts_linkers_first_and_cuts_a_cycle(self):
		a, b, c = ("Studio Version", "a"), ("Studio Piece", "b"), ("Studio Moment", "c")
		self.assertEqual(prune.order({a, b}, {b: [a]}), [a, b])
		self.assertEqual(set(prune.order({a, b, c}, {a: [b], b: [a]})), {a, b, c})

	def test_every_doctype_the_importer_writes_is_covered_or_left_out_with_a_reason(self):
		import json
		import os

		for dt in transform.DOCTYPE_ORDER:
			self.assertTrue(dt in prune.COVERED or dt in prune.EXCLUDED, dt)
			if dt in prune.COVERED:
				slug = dt.lower().replace(" ", "_")
				for mod in ("jarz_studio", "jarz_social"):
					path = os.path.join(prune._PKG, mod, "doctype", slug, f"{slug}.json")
					if os.path.exists(path):
						with open(path, encoding="utf-8") as fh:
							fields = {f["fieldname"] for f in json.load(fh)["fields"]}
						self.assertIn("legacy_id", fields, dt)
		self.assertTrue(set(prune.NEVER_DELETED) <= set(prune.COVERED))

	def test_the_link_graph_knows_the_links_the_prune_relies_on(self):
		edges = {(e["doctype"], e["field"]) for e in prune.link_edges(prune.COVERED)}
		for want in (("Social Post", "studio_version"), ("Studio Rating", "version"), ("Publish Log", "social_post"), ("Studio Version Media", "media")):
			self.assertIn(want, edges)
		self.assertTrue(any(e["type_field"] for e in prune.link_edges(prune.COVERED)))  # the decision's dynamic link


class TestVerifyLine(PruneBase):
	def test_verify_counts_stale_rows_and_explains_the_surplus(self):
		self.run_import()
		self.hist_pair()
		r = verify.report(self.ex.dir, PREFIX, second_run=False)
		self.assertEqual(r["stale_imported_rows"]["n"], 2)
		self.assertIn("stale imported rows: 2 (run prune)", r["text"])
		self.assertIn("1 stale imported rows (run prune)", r["text"])
		self.assertFalse(r["checks"]["no stale imported rows"])
		docs = {d["doctype"]: d for d in r["documents"]}
		self.assertTrue(docs["Social Post"]["explained"] and docs["Publish Log"]["explained"])  # the surplus is exactly the stale rows
		self.assertIn("no stale imported rows", r["verdict"])

	def test_a_surplus_that_is_not_the_stale_rows_still_fails_the_count(self):
		self.run_import()
		self.hist_pair()
		self.site.add("Social Post", status="Draft", title="Made in the app")  # no legacy key: not stale, but a surplus
		r = verify.report(self.ex.dir, PREFIX, second_run=False)
		docs = {d["doctype"]: d for d in r["documents"]}
		self.assertFalse(docs["Social Post"]["explained"])  # 2 more than the plan, only 1 of them stale
		line = next(l for l in r["text"].splitlines() if l.strip().startswith("Social Post "))
		self.assertNotIn("stale imported rows", line)

	def test_after_prune_verify_is_clean(self):
		self.run_import()
		self.hist_pair()
		self.prune()
		r = verify.report(self.ex.dir, PREFIX, second_run=False)
		self.assertEqual(r["stale_imported_rows"]["n"], 0)
		self.assertTrue(r["checks"]["no stale imported rows"])
		self.assertIn("stale imported rows: 0", r["text"])


if __name__ == "__main__":
	unittest.main()
