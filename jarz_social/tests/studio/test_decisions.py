import unittest
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import decisions as d

FOUNDER = ["Studio Founder"]
SERVICE = ["Studio Service"]
OPTS = [{"label": "Keep what we have"}, {"label": "Change it", "recommended": 1}]


def snap(**kw):
	base = {
		"status": "Open",
		"picked_idx": None,
		"pick_note": None,
		"question": "Q",
		"context": "",
		"dedupe_key": "k",
		"raised_by": "claude",
		"report": None,
		"options": d.options_signature(OPTS),
	}
	base.update(kw)
	return base


class TestOptions(unittest.TestCase):
	def test_count_bounds(self):
		self.assertTrue(d.check_options([{"label": "a"}]))
		self.assertFalse(d.check_options([{"label": "a"}, {"label": "b"}]))
		self.assertFalse(d.check_options([{"label": str(i)} for i in range(4)]))
		self.assertTrue(d.check_options([{"label": str(i)} for i in range(5)]))
		self.assertTrue(d.check_options([]))

	def test_one_recommended_at_most(self):
		two = [{"label": "a", "recommended": 1}, {"label": "b", "recommended": 1}]
		self.assertIn("Only one option can be recommended.", d.check_options(two))

	def test_label_required(self):
		self.assertTrue(d.check_options([{"label": "a"}, {"label": " "}]))

	def test_keep_hint(self):
		self.assertTrue(d.has_keep_option(OPTS))
		self.assertFalse(d.has_keep_option([{"label": "a"}, {"label": "b"}]))


class TestEvaluate(unittest.TestCase):
	def test_service_can_create_open(self):
		self.assertEqual(d.evaluate(None, snap(), SERVICE, 2), [])

	def test_service_cannot_answer(self):
		new = snap(status="Answered", picked_idx=1)
		self.assertTrue(d.evaluate(snap(), new, SERVICE, 2))
		self.assertTrue(d.evaluate(None, new, SERVICE, 2))

	def test_service_cannot_set_pick_while_open(self):
		self.assertTrue(d.evaluate(snap(), snap(picked_idx=1), SERVICE, 2))
		self.assertTrue(d.evaluate(None, snap(pick_note="x"), SERVICE, 2))

	def test_founder_answers(self):
		self.assertEqual(d.evaluate(snap(), snap(status="Answered", picked_idx=2), FOUNDER, 2), [])

	def test_system_manager_answers(self):
		self.assertEqual(
			d.evaluate(snap(), snap(status="Answered", picked_idx=1), ["System Manager"], 2), []
		)

	def test_pick_in_range(self):
		for bad in (0, 3, None):
			self.assertTrue(d.evaluate(snap(), snap(status="Answered", picked_idx=bad), FOUNDER, 2))

	def test_pick_needs_answered(self):
		self.assertTrue(d.evaluate(snap(), snap(picked_idx=1), FOUNDER, 2))

	def test_withdraw_needs_note(self):
		self.assertTrue(d.evaluate(snap(), snap(status="Withdrawn"), SERVICE, 2))
		self.assertEqual(d.evaluate(snap(), snap(status="Withdrawn", pick_note="asked twice"), SERVICE, 2), [])

	def test_supersede_needs_note(self):
		self.assertTrue(d.evaluate(snap(), snap(status="Superseded"), FOUNDER, 2))

	def test_answered_cannot_be_withdrawn_but_can_be_superseded(self):
		old = snap(status="Answered", picked_idx=1)
		self.assertTrue(d.evaluate(old, snap(status="Withdrawn", picked_idx=1, pick_note="x"), SERVICE, 2))
		self.assertEqual(
			d.evaluate(old, snap(status="Superseded", picked_idx=1, pick_note="replaced"), SERVICE, 2), []
		)

	def test_terminal_is_final(self):
		old = snap(status="Withdrawn", pick_note="x")
		self.assertTrue(d.evaluate(old, snap(status="Open", pick_note="x"), FOUNDER, 2))
		self.assertEqual(d.evaluate(old, dict(old), FOUNDER, 2), [])

	def test_repick_only_by_founder(self):
		old = snap(status="Answered", picked_idx=1)
		new = snap(status="Answered", picked_idx=2)
		self.assertEqual(d.evaluate(old, new, FOUNDER, 2), [])
		self.assertTrue(d.evaluate(old, new, SERVICE, 2))

	def test_answered_is_read_only_except_changed_fields(self):
		old = snap(status="Answered", picked_idx=1)
		self.assertTrue(d.evaluate(old, {**old, "question": "other"}, FOUNDER, 2))
		self.assertTrue(d.evaluate(old, {**old, "options": ()}, FOUNDER, 2))
		# changed_* are not in the snapshot, so a save that only sets them passes
		self.assertEqual(d.evaluate(old, dict(old), SERVICE, 2), [])

	def test_snapshot_reads_documents_and_dicts(self):
		doc = {"status": "Open", "options": OPTS, "question": "Q"}
		self.assertEqual(d.snapshot(doc)["options"], d.options_signature(OPTS))


class TestCreateOrGet(unittest.TestCase):
	def test_existing_key_returns_existing(self):
		with patch.object(d, "normalise_key", wraps=d.normalise_key):
			import frappe

			with patch.object(frappe.db, "get_value", return_value="DEC-00001"), patch.object(
				frappe, "get_doc"
			) as gd:
				self.assertEqual(d.create_or_get({"dedupe_key": " a  b "}), ("DEC-00001", False))
				gd.assert_not_called()

	def test_new_key_inserts_once(self):
		import frappe

		with patch.object(frappe.db, "get_value", return_value=None), patch.object(frappe, "get_doc") as gd:
			gd.return_value.name = "DEC-00002"
			self.assertEqual(d.create_or_get({"dedupe_key": "a  b", "question": "Q"}), ("DEC-00002", True))
			self.assertEqual(gd.call_args[0][0]["dedupe_key"], "a b")
			gd.return_value.insert.assert_called_once()

	def test_blank_key_refused(self):
		with self.assertRaises(_frappe_stub.sys.modules["frappe"].ValidationError):
			d.create_or_get({"dedupe_key": "  "})


if __name__ == "__main__":
	unittest.main()
