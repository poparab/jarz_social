import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.api.studio import session as session_api
from jarz_social.services.studio import settings


class _Doc(dict):
	"""dict with the .get() of a Frappe doc."""


class TestSettings(unittest.TestCase):
	def test_shadow_refuses(self):
		with patch.object(settings.frappe, "get_cached_doc", return_value=_Doc(mode="Shadow")):
			self.assertFalse(settings.is_live())
			with self.assertRaises(settings.frappe.ValidationError):
				settings.assert_live()

	def test_unset_mode_is_shadow(self):
		with patch.object(settings.frappe, "get_cached_doc", return_value=_Doc()):
			self.assertFalse(settings.is_live())

	def test_live_passes(self):
		with patch.object(settings.frappe, "get_cached_doc", return_value=_Doc(mode="Live")):
			self.assertTrue(settings.is_live())
			settings.assert_live()


class TestAssertRole(unittest.TestCase):
	def test_has_role(self):
		with patch.object(settings.frappe, "get_roles", return_value=["Studio Creator"]):
			settings.assert_role("Studio Founder", "Studio Creator")

	def test_missing_role(self):
		with patch.object(settings.frappe, "get_roles", return_value=["Studio Moderator"]):
			with self.assertRaises(settings.frappe.PermissionError):
				settings.assert_role("Studio Founder")

	def test_system_manager_always_passes(self):
		with patch.object(settings.frappe, "get_roles", return_value=["System Manager"]):
			settings.assert_role("Studio Founder")


class TestMe(unittest.TestCase):
	def _run(self, roles, mode="Shadow"):
		f = settings.frappe
		with patch.object(f, "get_roles", return_value=roles), \
			patch.object(f, "get_cached_doc", return_value=_Doc(mode=mode)), \
			patch.object(f.db, "get_value", return_value="Abdel Mamdouh"), \
			patch.object(f, "session", SimpleNamespace(user="a@jarz.test")):
			return session_api.me()

	def test_founder(self):
		out = self._run(["Guest", "Studio Founder", "Studio Creator", "Desk User"], mode="Live")
		self.assertEqual(
			set(out), {"user", "full_name", "roles", "is_founder", "mode", "server_time"}
		)
		self.assertEqual(out["roles"], ["Studio Founder", "Studio Creator"])
		self.assertTrue(out["is_founder"])
		self.assertEqual(out["mode"], "Live")
		self.assertEqual(out["user"], "a@jarz.test")

	def test_no_studio_role(self):
		out = self._run(["Guest", "Desk User"])
		self.assertEqual(out["roles"], [])
		self.assertFalse(out["is_founder"])
		self.assertEqual(out["mode"], "Shadow")


if __name__ == "__main__":
	unittest.main()
