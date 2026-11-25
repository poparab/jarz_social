"""Cursor paging and modified_since sync."""

from __future__ import annotations

import unittest
from datetime import datetime

from jarz_social.services.studio import paging
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.tests.studio._stub import FakeSite

T = datetime(2026, 11, 25, 10, 0, 0)


class TestPage(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		# 7 rows; four share one timestamp so the name tie-break is exercised
		for i, ts in enumerate([T, T, T, T, datetime(2026, 11, 25, 11, 0), datetime(2026, 11, 25, 9, 0), datetime(2026, 11, 24, 9, 0)]):
			self.site.add("Thing", name=f"T-{i}", modified=ts, kind="a" if i % 2 else "b")

	def walk(self, limit, filters=None, order=("modified", "desc")):
		seen, after, pages = [], None, 0
		while True:
			res = paging.page("Thing", filters, ["kind"], limit, after, order=order)
			pages += 1
			seen += [r["name"] for r in res["items"]]
			after = res["next"]
			if not after:
				return seen, pages

	def test_default_order_is_modified_desc_then_name_desc(self):
		seen, pages = self.walk(3)
		self.assertEqual(seen, ["T-4", "T-3", "T-2", "T-1", "T-0", "T-5", "T-6"])
		self.assertEqual(pages, 3)

	def test_ascending_and_no_row_repeats_or_skips_for_any_page_size(self):
		for n in (1, 2, 3, 4, 7, 50):
			seen, _ = self.walk(n, order=("modified", "asc"))
			self.assertEqual(seen, ["T-6", "T-5", "T-0", "T-1", "T-2", "T-3", "T-4"], n)
			seen, _ = self.walk(n)
			self.assertEqual(len(seen), 7)
			self.assertEqual(len(set(seen)), 7)

	def test_next_is_null_on_the_last_page(self):
		res = paging.page("Thing", None, ["kind"], 7, None)
		self.assertIsNone(res["next"])
		res = paging.page("Thing", None, ["kind"], 6, None)
		self.assertIsNotNone(res["next"])

	def test_filters_apply(self):
		seen, _ = self.walk(2, filters={"kind": "a"})
		self.assertEqual(seen, ["T-3", "T-1", "T-5"])
		seen, _ = self.walk(2, filters=[["kind", "=", "b"]])
		self.assertEqual(seen, ["T-4", "T-2", "T-0", "T-6"])

	def test_cursor_is_opaque_and_round_trips(self):
		c = paging.encode_cursor(T, "T-1")
		self.assertNotIn("T-1", c)
		self.assertEqual(paging.decode_cursor(c), ("2026-11-25 10:00:00", "T-1"))

	def test_bad_cursor_is_validation_on_after(self):
		with self.assertRaises(StudioValidationError) as cm:
			paging.page("Thing", None, [], 5, "not-a-cursor!!")
		self.assertEqual(cm.exception.field, "after")

	def test_limit_bounds(self):
		self.assertEqual(paging.clamp_limit(None), 50)
		self.assertEqual(paging.clamp_limit("200"), 200)
		for bad in (0, 201, "x"):
			with self.assertRaises(StudioValidationError):
				paging.clamp_limit(bad)

	def test_sort_field_always_in_rows(self):
		res = paging.page("Thing", None, ["kind"], 1, None)
		self.assertIn("modified", res["items"][0])
		self.assertIn("name", res["items"][0])


class TestChangedSince(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.site.add("Thing", name="A", modified=datetime(2026, 11, 25, 9, 0), archived=0)
		self.site.add("Thing", name="B", modified=datetime(2026, 11, 25, 12, 0), archived=0)
		self.site.add("Thing", name="C", modified=datetime(2026, 11, 25, 13, 0), archived=1)
		self.site.add("Deleted Document", name="D1", deleted_doctype="Thing", deleted_name="Z", creation=datetime(2026, 11, 25, 12, 30))
		self.site.add("Deleted Document", name="D2", deleted_doctype="Thing", deleted_name="OLD", creation=datetime(2026, 11, 20))
		self.site.add("Deleted Document", name="D3", deleted_doctype="Other", deleted_name="NOPE", creation=datetime(2026, 11, 25, 12, 30))

	def test_without_since_everything_and_nothing_deleted(self):
		res = paging.changed_since("Thing", None, archived_field="archived")
		self.assertEqual([r["name"] for r in res["items"]], ["A", "B"])
		self.assertEqual(res["deleted"], [])

	def test_since_gives_changed_archived_and_deleted(self):
		res = paging.changed_since("Thing", "2026-11-25T10:00:00+02:00", archived_field="archived")
		self.assertEqual([r["name"] for r in res["items"]], ["B"])
		self.assertEqual(res["deleted"], ["C", "Z"])

	def test_plain_since_without_archived_field(self):
		res = paging.changed_since("Thing", datetime(2026, 11, 25, 11, 0))
		self.assertEqual([r["name"] for r in res["items"]], ["B", "C"])
		self.assertEqual(res["deleted"], ["Z"])


if __name__ == "__main__":
	unittest.main()
