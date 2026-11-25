"""One home for the shared Studio helpers: common, actor, flags."""

import unittest
from datetime import date, datetime
from types import SimpleNamespace

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

import frappe

from jarz_social.services.studio import actor, common, flags


class TestCommon(unittest.TestCase):
	def test_blank(self):
		for v in (None, "", "  "):
			self.assertTrue(common.blank(v))
		for v in (0, False, "x"):
			self.assertFalse(common.blank(v))

	def test_to_date(self):
		self.assertIsNone(common.to_date(""))
		self.assertEqual(common.to_date("2026-11-25 10:00"), date(2026, 11, 25))
		self.assertEqual(common.to_date(datetime(2026, 11, 25, 9)), date(2026, 11, 25))

	def test_null_helpers(self):
		self.assertIsNone(common.null_if_blank(" "))
		self.assertEqual(common.null_if_blank("a"), "a")
		self.assertEqual(common.blank_to_none(" a "), "a")

	def test_exactly_one(self):
		self.assertTrue(common.exactly_one("a", ""))
		self.assertTrue(common.exactly_one(None, "b"))
		self.assertFalse(common.exactly_one("a", "b"))
		self.assertFalse(common.exactly_one("", None))


class TestActor(unittest.TestCase):
	def test_predicates(self):
		self.assertTrue(actor.is_founder(["Studio Founder"]))
		self.assertTrue(actor.is_founder(["System Manager"]))
		self.assertFalse(actor.is_founder(["Studio Service"]))
		self.assertTrue(actor.is_service(["Studio Service"]))
		self.assertTrue(actor.can_review(["Studio Marketing Lead"]))
		self.assertFalse(actor.can_review(["Studio Creator"]))


class TestFlags(unittest.TestCase):
	def setUp(self):
		self._old = getattr(frappe, "flags", None)
		frappe.flags = SimpleNamespace()
		self.addCleanup(lambda: setattr(frappe, "flags", self._old))

	def test_flags(self):
		self.assertFalse(flags.importing() or flags.in_service() or flags.privileged() or flags.uninstalling())
		setattr(frappe.flags, flags.IMPORT_FLAG, True)
		self.assertTrue(flags.importing() and flags.privileged())
		self.assertFalse(flags.in_service())
		setattr(frappe.flags, flags.SERVICE_FLAG, True)
		self.assertTrue(flags.in_service())
