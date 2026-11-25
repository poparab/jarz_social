"""The pure translators and the table: no site needed."""

from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from jarz_social.services.studio.compat import auth, table
from jarz_social.services.studio.compat.translate import misc, piece, post, reference, task
from jarz_social.services.studio.compat.translate._c import Ctx, cairo_iso, utc, utc_z
from jarz_social.services.studio.compat.writes import owner_args, piece_fields


class TestTimes(unittest.TestCase):
	def test_cairo_wall_time_to_utc_and_back_to_offset_form(self):
		self.assertEqual(utc(datetime(2026, 11, 8, 18, 3, 24)), "2026-11-08T16:03:24+00:00")
		self.assertEqual(utc_z("2026-11-24 03:13:59"), "2026-11-24T01:13:59Z")
		self.assertEqual(cairo_iso("2026-11-10 19:32:29"), "2026-11-10T19:32:29+02:00")
		self.assertEqual(utc(None), "")


class TestRows(unittest.TestCase):
	def test_post_without_a_caption_is_missing_only_while_the_slot_is_ahead(self):
		doc = {
			"name": "SP-1",
			"slot_time": "2026-11-16 12:00:00",
			"studio_channel": "Feed reel",
			"status": "Draft",
			"caption": None,
		}
		self.assertTrue(post.post_row(doc, Ctx())["caption_missing"])
		self.assertFalse(post.post_row(doc, Ctx(today="2026-11-25"))["caption_missing"])

	def test_post_status_words(self):
		for new, old in (
			("Draft", "planned"),
			("Scheduled", "planned"),
			("Published", "posted"),
			("Cancelled", "skipped"),
		):
			self.assertEqual(
				post.post_row({"name": "x", "status": new, "slot_time": "2026-11-16 12:00:00"}, Ctx())[
					"status"
				],
				old,
			)

	def test_task_ids_stay_numbers_when_the_legacy_id_is(self):
		self.assertEqual(task.task_row({"name": "T-1", "legacy_id": "70"}, Ctx())["id"], 70)
		self.assertEqual(task.task_row({"name": "T-1"}, Ctx())["id"], "T-1")

	def test_piece_flavours_and_script_lines_in_row_order(self):
		doc = {"name": "P1", "legacy_id": "cx-1", "format": "reel", "flavours": [{"flavour": "a"}, {"flavour": "b"}],
		       "script_lines": [{"lang": "en", "t": "", "line": "two", "idx": 2}, {"lang": "ar", "t": "0-3", "line": "one", "idx": 1}]}  # fmt: skip
		self.assertEqual(piece.piece_row(doc, Ctx())["flavours"], ["a", "b"])
		self.assertEqual([x["line"] for x in piece.script_lines(doc)], ["one", "two"])

	def test_owner_of_a_team_and_of_a_person(self):
		ctx = Ctx(people={"ali": "Ali"})
		self.assertEqual(ctx.owner(None, "creators"), ("creators", "Creators", "creators"))
		self.assertEqual(ctx.owner("ali", None), ("ali", "Ali", ""))
		self.assertEqual(owner_args("claude"), (None, "claude"))
		self.assertEqual(owner_args("ali"), ("ali", None))

	def test_reference_in_keeps_what_the_intake_owns_and_names_the_rest(self):
		item, left = reference.ref_in(
			{
				"id": "a",
				"title": "t",
				"media": "reel",
				"format": 3,
				"comp": "c",
				"status": "new",
				"hist": [],
				"img": {"a": "https://x/y.jpg"},
			}
		)
		self.assertEqual(
			item,
			{
				"id": "a",
				"title": "t",
				"media_type": "reel",
				"format_no": 3,
				"competitor_key": "c",
				"image_url": "https://x/y.jpg",
			},
		)
		self.assertEqual(sorted(left), ["hist", "status"])

	def test_competitor_in_drops_empty_stats(self):
		item, _ = reference.comp_in(
			{"k": "c", "name": "C", "group": "oom", "stats": {"followers": 4, "live_ads": None}, "ig": "c"}
		)
		self.assertEqual(
			item,
			{"key": "c", "name": "C", "competitor_group": "oom", "stats": {"followers": 4}, "ig_handle": "c"},
		)

	def test_shows_row_names_the_file_by_its_old_id(self):
		ctx = Ctx(piece_of_version={"v1": "cx-1"})
		row = misc.shows_row(
			{
				"version": "v1",
				"text_en": "Hi",
				"prices_json": "[160]",
				"flavours_named": [{"flavour": "mango"}],
				"tease": 1,
			},
			ctx,
		)
		self.assertEqual(
			(row["piece_id"], row["media_id"], row["prices"], row["flavours_named"], row["tease"]),
			("cx-1", "v1", [160], ["mango"], True),
		)

	def test_rule_rows_are_the_dated_values_oldest_first(self):
		doc = {
			"name": "r",
			"rule_key": "r",
			"dated_values": [
				{"valid_from": "2026-11-17", "value": 2},
				{"valid_from": "2026-11-13", "value": 1, "legacy_id": "46"},
			],
		}
		rows = misc.rule_rows(doc, Ctx())
		self.assertEqual(
			[(r["valid_from"], r["value"]) for r in rows], [("2026-11-13", 1), ("2026-11-17", 2)]
		)
		self.assertEqual(rows[0]["id"], 46)


class TestPieceFields(unittest.TestCase):
	def test_script_fields_become_a_script_object(self):
		fields, _w = piece_fields(
			{
				"script_opening": "Hi",
				"script_holds": "a\nb",
				"level": "3",
				"owner": "creators",
				"flavours": ["x"],
			}
		)
		self.assertEqual(fields["script"], {"opening": "Hi", "holds": ["a", "b"]})
		self.assertEqual(
			(fields["level"], fields["assignee_team"], fields["flavour_ids"]), (3, "creators", ["x"])
		)

	def test_unknown_field_is_a_400_not_a_silent_drop(self):
		from jarz_social.services.studio.compat.errors import CompatError

		with self.assertRaises(CompatError) as cx:
			piece_fields({"nonsense": 1})
		self.assertEqual(cx.exception.status, 400)


class TestTable(unittest.TestCase):
	def test_every_route_is_a_get_or_a_post_with_a_group(self):
		self.assertEqual(len(table.ROUTES), 64)
		for (method, path), route in table.ROUTES.items():
			self.assertIn(method, ("GET", "POST"))
			self.assertEqual(route.write, method == "POST", path)
			self.assertIn(route.group, ("read", "write", "admin"))

	def test_refusals_are_posts(self):
		for fn in table.REFUSALS:
			self.assertTrue(any(r.fn is fn and r.write for r in table.ROUTES.values()), fn.__name__)


class TestTokenCompare(unittest.TestCase):
	def test_the_comparison_is_constant_time(self):
		with mock.patch.object(auth, "_expected", return_value="ab" * 32), mock.patch.object(auth.hmac, "compare_digest", return_value=False) as cmp, \
			mock.patch.object(auth.frappe, "cache", create=True) as cache:  # fmt: skip
			cache.return_value.get_value.return_value = 0
			with self.assertRaises(Exception):
				auth.check_token("x", "1.1.1.1")
		cmp.assert_called_once()

	def test_the_compat_package_never_imports_the_api_layer(self):
		root = Path(__file__).resolve().parents[3] / "services" / "studio" / "compat"
		for f in root.rglob("*.py"):
			text = f.read_text(encoding="utf8")
			self.assertNotIn("from jarz_social.api", text, f.name)
			self.assertNotIn("import jarz_social.api", text, f.name)
