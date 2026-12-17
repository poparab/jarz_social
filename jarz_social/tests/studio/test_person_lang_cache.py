"""Site-less wiring test: saving or deleting a Studio Person drops the remembered language of its login."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.jarz_studio.doctype.studio_person import studio_person as mod  # noqa: E402


class _Doc(dict):
	def __getattr__(self, k):
		return self.get(k)


class PersonLangCacheTest(unittest.TestCase):
	def _person(self, before=None, **fields):
		doc = _Doc(fields)
		doc["get_doc_before_save"] = lambda: before
		doc["_sync_roles"] = lambda user, role, also_lead=False: None
		return doc

	def test_a_saved_person_forgets_the_language_of_its_login_and_of_the_login_it_left(self):
		before = _Doc(user="old@x")
		doc = self._person(before=before, user="new@x", studio_role="Creator")
		with patch.object(mod.words_lang, "forget") as forget:
			mod.StudioPerson.on_update(doc)
		self.assertEqual(sorted(c.args[0] for c in forget.call_args_list), ["new@x", "old@x"])

	def test_a_person_without_a_login_forgets_nothing(self):
		doc = self._person(before=None, user=None, studio_role="Creator")
		with patch.object(mod.words_lang, "forget") as forget:
			mod.StudioPerson.on_update(doc)
		forget.assert_not_called()

	def test_a_deleted_person_forgets_the_language_of_its_login(self):
		doc = self._person(user="gone@x", studio_role="Creator", enabled=1)
		doc["_other_enabled_founders"] = lambda: 1
		with patch.object(mod.words_lang, "forget") as forget:
			mod.StudioPerson.on_trash(doc)
		forget.assert_called_once_with("gone@x")


if __name__ == "__main__":
	unittest.main()
