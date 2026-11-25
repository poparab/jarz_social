"""Site-less: a Studio service's status change skips Frappe's Desk workflow check; any other save keeps it."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.jarz_social.doctype.social_post import social_post as sp_mod  # noqa: E402


class _Base:
	calls = 0


def _base_validate(self):
	_Base.calls += 1


class WorkflowGuardTest(unittest.TestCase):
	def setUp(self):
		_Base.calls = 0

	def _post(self, ignore):
		post = object.__new__(sp_mod.SocialPost)
		post.flags = SimpleNamespace(ignore_workflow=ignore)
		return post

	def test_a_studio_service_change_skips_the_desk_workflow_check(self):
		with patch.object(sp_mod.SocialPost.__mro__[1], "validate_workflow", _base_validate, create=True):
			sp_mod.SocialPost.validate_workflow(self._post(True))
		self.assertEqual(_Base.calls, 0)

	def test_any_other_save_keeps_the_desk_workflow_check(self):
		with patch.object(sp_mod.SocialPost.__mro__[1], "validate_workflow", _base_validate, create=True):
			sp_mod.SocialPost.validate_workflow(self._post(False))
			sp_mod.SocialPost.validate_workflow(self._post(None))
		self.assertEqual(_Base.calls, 2)


if __name__ == "__main__":
	unittest.main()
