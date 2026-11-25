"""On a real site a child row is a Document: it has ``as_dict`` and attributes, and it is NOT iterable.

The stub hands the importer plain dicts, so this test stands in for the real shape: an update that replaces the
rows of a child table (a decision's options) must work when the stored rows are objects.
"""

import unittest

from jarz_social.migrate import import_sqlite


class Row:
	"""A stored child row the way Frappe gives it: attributes and ``as_dict``, no iteration, no ``get``."""

	def __init__(self, **values):
		self.__dict__.update(values)

	def as_dict(self):
		return dict(self.__dict__)


class Doc:
	def __init__(self, **values):
		self.values = values

	def get(self, key, default=None):
		return self.values.get(key, default)

	def set(self, key, value):
		self.values[key] = value


class TestChildRowsAsObjects(unittest.TestCase):
	def test_a_child_row_object_is_read_as_a_dict(self):
		doc = Doc(options=[Row(label="Keep", recommended=1, name="abc")])
		self.assertEqual(import_sqlite._held(doc, "options"), [{"label": "Keep", "recommended": 1, "name": "abc"}])

	def test_replacing_the_rows_of_a_stored_document_works(self):
		doc = Doc(question="Q", options=[Row(label="Keep", recommended=0)])
		was = import_sqlite._apply(doc, "Studio Decision", {"question": "Q", "options": [{"label": "Keep", "recommended": 1}]})
		self.assertEqual(list(was), ["options"])
		self.assertEqual(was["options"], [{"label": "Keep", "recommended": 0}])
		self.assertEqual(doc.get("options"), [{"label": "Keep", "recommended": 1}])

	def test_equal_rows_are_left_alone(self):
		doc = Doc(options=[Row(label="Keep", recommended=1)])
		self.assertEqual(import_sqlite._apply(doc, "Studio Decision", {"options": [{"label": "Keep", "recommended": 1}]}), {})

	def test_a_save_that_changes_the_rows_counts_as_changed(self):
		doc = Doc(options=[{"label": "Keep", "recommended": 1}])
		self.assertTrue(import_sqlite._really_changed(doc, {"options": [{"label": "Keep", "recommended": 0}]}))
		self.assertFalse(import_sqlite._really_changed(doc, {"options": [{"label": "Keep", "recommended": 1}]}))


if __name__ == "__main__":
	unittest.main()
