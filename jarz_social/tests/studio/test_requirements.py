"""Studio Requirement: the pure rules (requirements.py), the title terms, the gate and the piece writes that read them."""

from __future__ import annotations

import json
import unittest
from datetime import date
from types import SimpleNamespace

import frappe

from jarz_social.api.studio import pieces, versions
from jarz_social.services.studio import blocked_terms, gate, requirements
from jarz_social.services.studio import words
from jarz_social.tests.studio._content_world import ROLES, USERS, World

ON = date(2026, 12, 20)
FULL = {
	"stage": "Idea", "format": "reel", "use": "Feed only", "persona": "Household", "situation": "Jars for the house",
	"layer": "Hub", "level": 3, "flavours": ["mango-cheesecake"], "title_ar": "ملعقة", "script_opening": "Hi",
}  # fmt: skip


def row(field, stage="Script", mode="Block", fmt=None, use=None, valid_from=date(2026, 12, 19), archived=0, **kw):
	return {"stage": stage, "format": fmt, "use": use, "field": field, "mode": mode, "valid_from": valid_from, "archived": archived, **kw}


class TestSeed(unittest.TestCase):
	def test_the_seed_is_todays_check_on_entering_script_plus_warnings_from_to_shoot(self):
		rows = requirements.DEFAULT_ROWS
		labels = ["persona", "situation", "layer", "level", "flavours"]
		block = [r for r in rows if r["mode"] == "Block"]
		warn = [r for r in rows if r["mode"] == "Warn"]
		self.assertEqual([r["field"] for r in block], labels)
		self.assertTrue(all(r["stage"] == "Script" and r["scope"] == requirements.SCOPE_ENTER for r in block))
		self.assertEqual([r["field"] for r in warn], labels)
		self.assertTrue(all(r["stage"] == "To shoot" and r["scope"] == requirements.SCOPE_FROM for r in warn))
		self.assertTrue(all(r["valid_from"] == date(2026, 12, 19) for r in rows))
		self.assertEqual(json.loads(requirements.SEED_FILE.read_text("utf-8"))[0]["valid_from"], "2026-12-19")

	def test_the_seed_asks_what_the_old_check_asked(self):
		empty = {"stage": "Idea", "format": "reel", "use": "Feed only", "flavours": []}
		got = [m["field"] for m in requirements.missing(empty, "Script", requirements.DEFAULT_ROWS, ON, entering=True)]
		self.assertEqual(got, ["persona", "situation", "layer", "level", "flavours"])
		self.assertEqual(requirements.missing(FULL, "Script", requirements.DEFAULT_ROWS, ON, entering=True), [])
		self.assertEqual(requirements.missing(empty, "Script", requirements.DEFAULT_ROWS, ON), [])  # not entering: nothing asked
		later = [(m["field"], m["mode"]) for m in requirements.missing(empty, "In review", requirements.DEFAULT_ROWS, ON)]
		self.assertEqual({mode for _, mode in later}, {"Warn"})  # past Script the seed only warns
		self.assertEqual(requirements.blocking(empty, "In review", requirements.DEFAULT_ROWS, ON, entering=True), [])


class TestRequiredFields(unittest.TestCase):
	def test_a_row_applies_to_its_stage_and_every_later_one(self):
		rows = [row("title_ar", stage="To shoot")]
		for stage, want in (("Idea", {}), ("Script", {}), ("To shoot", {"title_ar": "Block"}), ("In review", {"title_ar": "Block"}), ("Read", {"title_ar": "Block"})):
			self.assertEqual(requirements.required_fields(FULL, stage, rows, ON), want, stage)

	def test_format_and_use_filters(self):
		rows = [row("title_ar", fmt="reel"), row("script", use="Paid only")]
		self.assertEqual(requirements.required_fields({**FULL, "format": "static"}, "Script", rows, ON), {})
		self.assertEqual(requirements.required_fields(FULL, "Script", rows, ON), {"title_ar": "Block"})
		self.assertEqual(requirements.required_fields({**FULL, "use": "Paid only"}, "Script", rows, ON), {"title_ar": "Block", "script": "Block"})

	def test_valid_from_and_archived(self):
		rows = [row("title_ar", valid_from=date(2026, 12, 25)), row("layer", archived=1)]
		self.assertEqual(requirements.required_fields(FULL, "Script", rows, ON), {})
		self.assertEqual(requirements.required_fields(FULL, "Script", rows, date(2026, 12, 25)), {"title_ar": "Block"})

	def test_block_wins_over_warn_for_one_field(self):
		rows = [row("title_ar", mode="Warn"), row("title_ar", stage="To shoot", mode="Block")]
		self.assertEqual(requirements.required_fields(FULL, "Script", rows, ON), {"title_ar": "Warn"})
		self.assertEqual(requirements.required_fields(FULL, "To shoot", rows, ON), {"title_ar": "Block"})

	def test_no_flavour_never_needs_flavours_and_exempt_pieces_need_nothing(self):
		rows = [row("flavours")]
		p = {**FULL, "flavours": []}
		self.assertEqual(requirements.required_fields({**p, "no_flavour": 1}, "Script", rows, ON), {})
		for exempt in ({"parked": "waits"}, {"archived": 1}, {"stage": "Rejected"}):
			self.assertEqual(requirements.required_fields({**p, **exempt}, "Script", rows, ON), {}, exempt)

	def test_a_row_with_a_bad_field_or_mode_is_ignored(self):
		self.assertEqual(requirements.required_fields(FULL, "Script", [row("colour"), row("title_ar", mode="Maybe")], ON), {})


class TestScope(unittest.TestCase):
	def test_an_entering_row_counts_only_on_the_move_into_its_stage(self):
		rows = [row("title_ar", "Script", scope=requirements.SCOPE_ENTER)]
		self.assertEqual(requirements.required_fields(FULL, "Script", rows, ON, entering=True), {"title_ar": "Block"})
		self.assertEqual(requirements.required_fields(FULL, "Script", rows, ON), {})  # not a move into it
		self.assertEqual(requirements.required_fields(FULL, "To shoot", rows, ON, entering=True), {})  # nor a later move
		self.assertEqual(requirements.required_fields(FULL, "Idea", rows, ON, entering=True), {})

	def test_an_edit_never_reads_an_entering_row(self):
		rows = [row("title_ar", "Script", scope=requirements.SCOPE_ENTER)]
		self.assertEqual(requirements.made_worse(FULL, {**FULL, "title_ar": ""}, "Script", rows, ON), [])

	def test_scope_is_checked_defaulted_and_not_rewritable(self):
		self.assertTrue(requirements.row_errors({**row("title_ar"), "scope": "Sometimes"}))
		self.assertEqual(requirements.row_errors({**row("title_ar"), "scope": requirements.SCOPE_ENTER}), [])
		self.assertEqual(requirements.wire(row("title_ar"))["scope"], requirements.SCOPE_FROM)
		before = {**row("title_ar"), "name": "REQ-1"}
		self.assertTrue(requirements.edit_errors(before, {**before, "scope": requirements.SCOPE_ENTER}, False))
		self.assertEqual(requirements.edit_errors(before, {**before, "scope": requirements.SCOPE_FROM}, False), [])
		a, b = row("title_ar", name="A"), row("title_ar", name="B", scope=requirements.SCOPE_ENTER)
		self.assertEqual(requirements.row_errors(b, [a]), [])  # another scope is another row


class TestMissing(unittest.TestCase):
	def test_what_each_field_means(self):
		rows = [row(f, mode="Warn") for f in requirements.FIELDS]
		empty = {"stage": "Idea", "format": "reel", "use": "Feed only", "flavours": [], "level": 0, "title_ar": " "}
		got = {m["field"]: m for m in requirements.missing(empty, "Script", rows, ON, posts=[])}
		self.assertEqual(set(got), set(requirements.FIELDS))
		self.assertEqual(got["persona"]["code"], "labels_missing")
		self.assertEqual(got["level"]["code"], "labels_missing")
		self.assertEqual(got["script"]["code"], "requirement_missing")
		self.assertEqual(got["caption"]["mode"], "Warn")
		self.assertEqual(requirements.missing(FULL, "Script", rows, ON, posts=[{"status": "Draft", "slot_time": "2026-12-22 10:00:00", "studio_channel": "Feed reel", "caption": "ملعقة"}]), [])

	def test_a_script_is_an_opening_or_a_line_and_a_caption_needs_known_posts(self):
		rows = [row("script"), row("caption")]
		self.assertEqual([m["field"] for m in requirements.missing({**FULL, "script_opening": None}, "Script", rows, ON)], ["script"])  # posts unknown: not judged
		line = {**FULL, "script_opening": None, "script_lines": [{"lang": "ar", "line": "x"}]}
		self.assertEqual(requirements.missing(line, "Script", [row("script")], ON), [])
		self.assertEqual([m["field"] for m in requirements.missing(FULL, "Script", rows, ON, posts=[])], ["caption"])
		paid = {**FULL, "use": "Paid only", "ad_copy": "Order now"}
		self.assertEqual(requirements.missing(paid, "Script", [row("caption")], ON, posts=[]), [])

	def test_made_worse_only_counts_what_the_edit_emptied(self):
		rows = [row("title_ar"), row("persona")]
		gap = {**FULL, "title_ar": None}
		self.assertEqual(requirements.made_worse(FULL, {**FULL, "title_ar": ""}, "Script", rows, ON), ["title_ar"])
		self.assertEqual(requirements.made_worse(gap, {**gap, "note": "x"}, "Script", rows, ON), [])  # an old gap stays
		self.assertEqual(requirements.made_worse(gap, {**gap, "persona": None}, "Script", rows, ON), ["persona"])
		self.assertEqual(requirements.made_worse(FULL, {**FULL, "title_ar": ""}, "Idea", rows, ON), [])  # not required yet
		self.assertEqual(requirements.made_worse(FULL, {**FULL, "title_ar": ""}, "Script", [row("title_ar", mode="Warn")], ON), [])


class TestRowRules(unittest.TestCase):
	def test_row_errors(self):
		ok = {**row("title_ar"), "name": "REQ-2"}
		self.assertEqual(requirements.row_errors(ok), [])
		for bad in ({"stage": "Nowhere"}, {"field": "colour"}, {"mode": "Maybe"}, {"format": "gif"}, {"use": "Always"}, {"valid_from": None}):
			self.assertTrue(requirements.row_errors({**ok, **bad}), bad)
		other = {**row("title_ar"), "name": "REQ-1"}
		self.assertTrue(requirements.row_errors(ok, [other]))  # a second active row for the same stage/format/use/field
		self.assertEqual(requirements.row_errors(ok, [{**other, "archived": 1}]), [])
		self.assertEqual(requirements.row_errors({**ok, "archived": 1}, [other]), [])

	def test_only_the_founder_rewrites_a_saved_row(self):
		before = {**row("title_ar"), "name": "REQ-1", "note": None}
		self.assertTrue(requirements.edit_errors(before, {**before, "mode": "Warn"}, False))
		self.assertEqual(requirements.edit_errors(before, {**before, "mode": "Warn"}, True), [])
		self.assertEqual(requirements.edit_errors(before, {**before, "archived": 1, "note": "gone"}, False), [])
		self.assertEqual(requirements.edit_errors(None, before, False), [])


class TestGate(unittest.TestCase):
	def problems(self, piece, to_stage, rows=None, **facts):
		f = dict(facts)
		if rows is not None:
			f["requirements"] = rows
		return gate.gate_problems(piece, to_stage, f)

	def codes(self, ps):
		return [p["code"] for p in ps]

	def test_labels_come_as_one_labels_missing_problem_as_before(self):
		ps = self.problems({"stage": "Idea", "format": "reel", "use": "Feed only", "flavours": []}, "Script")
		self.assertEqual(self.codes(ps)[0], "labels_missing")
		self.assertEqual(ps[0]["message"], "Set these first: persona, situation, layer, level, flavours.")

	def test_a_new_block_row_refuses_the_move_with_its_field_named(self):
		rows = list(requirements.DEFAULT_ROWS) + [row("title_ar", stage="Script")]
		ps = self.problems({**FULL, "title_ar": None}, "Script", rows)
		[p] = [p for p in ps if p["code"] == "requirement_missing"]
		self.assertEqual(p["field"], "title_ar")
		self.assertNotIn("labels_missing", self.codes(ps))

	def test_a_warn_row_never_refuses(self):
		ps = self.problems({**FULL, "title_ar": None}, "Script", [row("title_ar", mode="Warn")])
		self.assertNotIn("requirement_missing", self.codes(ps))

	def test_the_table_is_cumulative_and_a_move_back_is_not_gated(self):
		rows = [row("title_ar", stage="Script")]
		to_shoot = self.problems({**FULL, "stage": "Script", "title_ar": None}, "To shoot", rows)
		self.assertIn("requirement_missing", self.codes(to_shoot))
		back = self.problems({**FULL, "stage": "Approved", "title_ar": None, "flavours": []}, "In review", rows)
		self.assertNotIn("requirement_missing", self.codes(back))
		self.assertNotIn("labels_missing", self.codes(back))

	def test_the_seed_does_not_stall_a_piece_already_past_script(self):
		bare = {"stage": "To edit", "format": "reel", "use": "Feed only", "flavours": []}
		facts = {"version": {"name": "V-1", "is_current": 1}}
		for rows in (None, list(requirements.DEFAULT_ROWS)):
			f = dict(facts) if rows is None else {**facts, "requirements": rows}
			for to in ("To shoot", "In review"):
				ps = gate.gate_problems({**bare, "stage": "Script" if to == "To shoot" else "To edit"}, to, f)
				self.assertNotIn("labels_missing", self.codes(ps), (rows is None, to))
		# the system move To edit -> In review on a migrated piece with no labels
		ps = gate.gate_problems(bare, "In review", {"requirements": list(requirements.DEFAULT_ROWS)})
		self.assertNotIn("labels_missing", self.codes(ps))
		self.assertNotIn("requirement_missing", self.codes(ps))

	def test_moving_into_script_still_needs_the_labels_with_the_seed(self):
		bare = {"stage": "Idea", "format": "reel", "use": "Feed only", "flavours": []}
		ps = gate.gate_problems(bare, "Script", {"requirements": list(requirements.DEFAULT_ROWS)})
		self.assertEqual(self.codes(ps)[0], "labels_missing")

	def test_an_emptied_table_asks_for_nothing_but_format_and_use(self):
		ps = self.problems({"stage": "Idea", "format": "reel", "use": "Feed only", "flavours": []}, "Script", [])
		self.assertNotIn("labels_missing", self.codes(ps))
		ps = self.problems({"stage": "Idea", "format": "reel", "flavours": []}, "Script", [])
		self.assertEqual(ps[0]["message"], "Set these first: use.")

	def test_caption_rows_are_judged_from_the_posts_in_the_facts(self):
		rows = [row("caption", stage="Script")]
		self.assertIn("requirement_missing", self.codes(self.problems(FULL, "Script", rows, posts=[])))
		self.assertNotIn("requirement_missing", self.codes(self.problems(FULL, "Script", rows)))  # posts unknown


class TestBlockedTerms(unittest.TestCase):
	def test_live_writes_refuse_lotus_only_and_the_delayed_names_are_advice(self):
		for t in ("Lotus cheesecake", "لوتس"):
			self.assertTrue(blocked_terms.found(t), t)
		for t in ("Carrot Cheesecake", "كاروت", "Apple  Pie crumble", "Hot chocolate cups", "cookie jar", "Mango", None, "", "Speculoos"):
			self.assertIsNone(blocked_terms.found(t), t)
		for t in ("Carrot Cheesecake", "كاروت", "Apple  Pie crumble", "Hot chocolate cups", "cookie jar"):
			self.assertTrue(blocked_terms.delayed(t), t)
		self.assertIsNone(blocked_terms.delayed("Lotus"))
		for t in ("Lotus x", "Carrot x", "cookie jar"):  # the restore job keeps the full list
			self.assertTrue(blocked_terms.RESTORE_BLOCKED.search(t), t)

	def test_the_restore_job_still_reads_the_same_pattern(self):
		from jarz_social.services.studio import restore_job

		self.assertIs(restore_job.BLOCKED_TITLE, blocked_terms.BLOCKED_TITLE)
		self.assertIs(restore_job.BLOCKED_WHY, blocked_terms.BLOCKED_WHY)


class WorldCase(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site
		flags = getattr(frappe, "flags", None)
		frappe.flags = SimpleNamespace()
		self.addCleanup(lambda: setattr(frappe, "flags", flags))
		requirements.clear_cache()
		self.addCleanup(requirements.clear_cache)
		self.site.login(USERS["ali"], ROLES["ali"])

	def require(self, field, stage="Idea", mode="Block", **kw):
		n = len(self.site.rows("Studio Requirement")) + 1
		self.site.add("Studio Requirement", name=f"REQ-{n}", stage=stage, format=None, use=None, field=field, mode=mode,
			valid_from=date(2026, 12, 1), note=None, archived=0, **kw)  # fmt: skip
		requirements.clear_cache()

	def refused(self, fn, **kw):
		self.assertIsNone(self.w.call(fn, **kw))
		return self.site.error["error"]


class TestPieceWrites(WorldCase):
	def update(self, fields, pid="PC-00163"):
		return self.w.call(pieces.update, piece_id=pid, fields=fields)

	def test_an_edit_may_not_empty_a_required_field_but_may_change_it(self):
		self.require("title_ar", stage="Script")
		err = self.refused(pieces.update, piece_id="PC-00163", fields={"title_ar": ""})
		self.assertEqual(err["code"], "VALIDATION")
		self.assertIn("Arabic title", err["message"])
		self.assertEqual(self.site.row("Studio Piece", "PC-00163")["title_ar"], "شكراً لنفسي")
		self.assertIsNotNone(self.update({"title_ar": "عنوان جديد"}))

	def test_never_make_it_worse_an_incomplete_piece_can_still_be_edited(self):
		self.require("title_ar", stage="Idea")
		self.assertIsNone(self.site.row("Studio Piece", "PC-00001").get("title_ar"))
		self.assertIsNotNone(self.update({"note": "still no Arabic title"}, pid="PC-00001"))
		self.assertIsNotNone(self.update({"title_ar": ""}, pid="PC-00001"))  # blank stays blank: not worse

	def test_a_warn_row_does_not_stop_an_edit_and_a_stage_before_the_row_is_free(self):
		self.require("title_ar", stage="Script", mode="Warn")
		self.assertIsNotNone(self.update({"title_ar": ""}))
		self.require("persona", stage="Approved")
		self.assertIsNotNone(self.update({"persona": None}))  # PC-00163 is In review, before Approved

	def test_flavours_may_not_be_emptied_unless_the_piece_needs_none(self):
		self.require("flavours", stage="Idea")
		err = self.refused(pieces.update, piece_id="PC-00163", fields={"flavour_ids": []})
		self.assertIn("Flavours", err["message"])
		self.assertIsNotNone(self.update({"no_flavour": True, "flavour_ids": []}))

	def test_create_starts_at_idea_so_only_idea_block_rows_apply(self):
		args = {"title": "Spoon through Mango", "format": "reel", "use": "Feed only"}
		self.require("title_ar", stage="Script")
		self.assertIsNotNone(self.w.call(pieces.create, request_id="c1", **args))
		self.require("persona", stage="Idea")
		err = self.refused(pieces.create, request_id="c2", **args)
		self.assertIn("Persona", err["message"])
		self.assertIsNotNone(self.w.call(pieces.create, request_id="c3", persona="Household", **args))

	def test_titles_naming_lotus_are_refused_and_delayed_launches_are_not(self):
		args = {"format": "reel", "use": "Feed only"}
		for i, t in enumerate(("Carrot Cheesecake reveal", "Apple Pie Crumble")):
			self.assertIsNotNone(self.w.call(pieces.create, title=t, request_id=f"d{i}", **args), t)
		self.assertIsNotNone(self.update_title("Carrot tease v2"))
		for i, t in enumerate(("Lotus cheesecake spoon", "Speculoos or Lotus")):
			err = self.refused(pieces.create, title=t, request_id=f"t{i}", **args)
			self.assertEqual(err["code"], "VALIDATION")
			self.assertIn("The title shows", err["message"])
		err = self.refused(pieces.create, title="Fine", title_ar="لوتس", request_id="t9", **args)
		self.assertIn("لوتس", err["message"])
		self.assertEqual(err["field"], "title")
		self.assertIsNotNone(self.w.call(pieces.create, title="Speculoos spoon", request_id="ok", **args))

	def update_title(self, title):
		return self.w.call(pieces.update, piece_id="PC-00163", fields={"title": title})

	def test_update_refuses_a_blocked_title_but_leaves_unrelated_edits_of_such_a_piece_alone(self):
		self.refused(pieces.update, piece_id="PC-00163", fields={"title": "Lotus again"})
		self.refused(pieces.update, piece_id="PC-00163", fields={"title_ar": "لوتس"})
		self.site.row("Studio Piece", "PC-00163")["title"] = "Old Lotus title"
		self.assertIsNotNone(self.update({"note": "only a note"}))

	def test_version_add_refuses_a_blocked_title(self):
		err = self.refused(versions.add, piece_id="PC-00004", kind="static", media_ids='["MED-000000100"]', title="Lotus teaser", request_id="v1")
		self.assertEqual(err["code"], "VALIDATION")
		self.assertEqual(err["field"], "title")
		self.assertIn("Lotus", err["message"])

	def test_the_words_exist_in_both_languages(self):
		for lang in ("en", "ar"):
			for key in ("piece.title_blocked", "piece.requirement_blank", "gate.requirement_missing", "sig.completeness_total", "sig.completeness_piece"):
				self.assertTrue(words.core.table(lang)[key])


if __name__ == "__main__":
	unittest.main()
