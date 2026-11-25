"""Site-less: the controller's own cap check uses the one cap rule (an old post over 20 files saves while it gets no more)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.jarz_social.doctype.social_post import social_post as sp_mod  # noqa: E402
from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic  # noqa: E402


class _Doc(dict):
	def __getattr__(self, k):
		return self.get(k)

	def __setattr__(self, k, v):
		self[k] = v


def _post(n, before_n):
	doc = _Doc(post_type="Story", assets=[SimpleNamespace(media_type="IMAGE")] * n)
	before = _Doc(assets=[SimpleNamespace(media_type="IMAGE")] * before_n) if before_n is not None else None
	doc["get_doc_before_save"] = lambda: before
	return doc


class ControllerCapTest(unittest.TestCase):
	def _run(self, n, before_n):
		with patch.object(sp_mod.flags, "importing", return_value=False), patch.object(sp_mod.frappe, "throw", side_effect=ValueError) as throw:
			try:
				sp_mod.SocialPost._normalise_options(_post(n, before_n))
			except ValueError:
				return throw.call_args.args[0]
		return None

	def test_an_old_story_over_the_cap_saves_with_the_same_or_fewer_files(self):
		self.assertIsNone(self._run(53, 53))
		self.assertIsNone(self._run(40, 53))

	def test_more_files_past_the_cap_or_a_new_post_over_it_is_refused(self):
		self.assertIn("at most 20", self._run(54, 53))
		self.assertIn("at most 20", self._run(21, 20))
		self.assertIn("at most 20", self._run(21, None))
		self.assertIsNone(self._run(20, None))

	def test_one_rule(self):
		self.assertTrue(logic.over_cap_kept(53, 53))
		self.assertFalse(logic.over_cap_kept(21, 20))
		self.assertIsNone(logic.cap_error(99, None, importing=True))


if __name__ == "__main__":
	unittest.main()
