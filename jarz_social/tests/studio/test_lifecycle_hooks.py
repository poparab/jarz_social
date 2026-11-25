"""The lifecycle hooks have ONE home: the DocType controllers (A of the final merge).

Each controller calls ``lifecycle.fire(hook, doc)`` after a save; ``fire`` skips under the import flag and logs (never
raises) when a hook fails. No API or service code calls an ``on_*`` hook, so a document made by any path moves the
piece exactly once.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest import mock

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.jarz_social.doctype.post_results import post_results as pr_mod  # noqa: E402
from jarz_social.jarz_social.doctype.social_post import social_post as sp_mod  # noqa: E402
from jarz_social.jarz_studio.doctype.studio_gate_check import studio_gate_check as gc_mod  # noqa: E402
from jarz_social.jarz_studio.doctype.studio_verdict import studio_verdict as vd_mod  # noqa: E402
from jarz_social.jarz_studio.doctype.studio_version import studio_version as ver_mod  # noqa: E402
from jarz_social.services.studio import flags, lifecycle  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


class _Doc(dict):
	flags = mock.MagicMock()

	def __getattr__(self, k):
		return self.get(k)

	def get_doc_before_save(self):
		return None


class TestControllersTellTheLifecycle(unittest.TestCase):
	def fired(self, fn, doc):
		with mock.patch.object(lifecycle, "fire") as fire:
			fn(doc)
		return [c.args for c in fire.call_args_list]

	def test_a_verdict_after_insert(self):
		doc = _Doc(piece="PC-1")
		self.assertEqual(self.fired(vd_mod.StudioVerdict.after_insert, doc), [(lifecycle.on_verdict_added, doc)])

	def test_a_gate_check_after_insert(self):
		doc = _Doc(piece="PC-1")
		self.assertEqual(self.fired(gc_mod.StudioGateCheck.after_insert, doc), [(lifecycle.on_gate_check_added, doc)])

	def test_a_72h_read_after_insert_and_no_other_bucket(self):
		doc = _Doc(age_bucket="72h", social_post="SP-1")
		self.assertEqual(self.fired(pr_mod.PostResults.after_insert, doc), [(lifecycle.on_read_filed, "SP-1")])
		self.assertEqual(self.fired(pr_mod.PostResults.after_insert, _Doc(age_bucket="manual", social_post="SP-1")), [])

	def test_a_version_after_insert(self):
		doc = _Doc(piece="PC-1")
		with mock.patch.object(ver_mod.versions, "refresh_current"):
			self.assertEqual(self.fired(ver_mod.StudioVersion.after_insert, doc), [(lifecycle.on_version_added, doc)])

	def test_a_post_on_update_tells_the_lifecycle_and_the_piece_it_left(self):
		before = _Doc(studio_piece="PC-OLD")
		doc = _Doc(studio_piece="PC-NEW")
		doc.get_doc_before_save = lambda: before
		doc.flags = mock.MagicMock(get=lambda k, d=None: None)
		calls = self.fired(sp_mod.SocialPost.on_update, doc)
		self.assertEqual(calls[0], (lifecycle.on_post_changed, doc))
		self.assertEqual(calls[1][0], lifecycle.on_post_changed)
		self.assertEqual(calls[1][1]["studio_piece"], "PC-OLD")


class TestFire(unittest.TestCase):
	def setUp(self):
		patcher = mock.patch.object(flags, "importing", return_value=False)
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_it_calls_the_hook_once(self):
		hook = mock.Mock(return_value="Script")
		self.assertEqual(lifecycle.fire(hook, "doc"), "Script")
		hook.assert_called_once_with("doc")

	def test_the_import_flag_skips_it(self):
		hook = mock.Mock()
		with mock.patch.object(flags, "importing", return_value=True):
			self.assertIsNone(lifecycle.fire(hook, "doc"))
		hook.assert_not_called()

	def test_a_failing_hook_is_logged_and_never_breaks_the_save(self):
		hook = mock.Mock(side_effect=RuntimeError("boom"))
		with mock.patch.object(lifecycle.frappe, "log_error") as log:
			self.assertIsNone(lifecycle.fire(hook, "doc"))
		log.assert_called_once()


class TestNobodyElseCallsTheHooks(unittest.TestCase):
	HOOKS = ("on_verdict_added", "on_gate_check_added", "on_post_changed", "on_read_filed", "on_version_added")

	def test_no_api_or_service_code_calls_a_controller_hook(self):
		pattern = re.compile(r"lifecycle\.(%s)\(" % "|".join(self.HOOKS))
		offenders = []
		for folder in ("api", "services"):
			for path in (ROOT / folder).rglob("*.py"):
				if path.name == "lifecycle.py":
					continue
				for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
					if pattern.search(line) and not line.lstrip().startswith(("#", '"', "`")):
						offenders.append(f"{path.relative_to(ROOT)}:{n}")
		self.assertEqual(offenders, [], "only the DocType controllers call these hooks, through lifecycle.fire")


class TestThroughTheStub(unittest.TestCase):
	"""A document inserted through the (stub) controller path moves the piece exactly once."""

	def test_a_verdict_a_gate_check_and_a_post_each_restage_once(self):
		from jarz_social.tests.studio._stub import FakeSite

		patcher = mock.patch.object(flags, "importing", return_value=False)
		patcher.start()
		self.addCleanup(patcher.stop)
		site = FakeSite(self)
		site.add("Studio Piece", name="PC-1", title="x", stage="Script")
		with mock.patch.object(lifecycle, "restage") as restage:
			for dt, row in (
				("Studio Verdict", {"piece": "PC-1"}),
				("Studio Gate Check", {"piece": "PC-1"}),
				("Studio Version", {"piece": "PC-1"}),
			):
				restage.reset_mock()
				import frappe

				frappe.get_doc({"doctype": dt, **row}).insert()
				restage.assert_called_once_with("PC-1")


if __name__ == "__main__":
	unittest.main()
