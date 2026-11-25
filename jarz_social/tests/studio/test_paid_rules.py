import json
import os
import unittest
from datetime import date, datetime

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

import frappe

from jarz_social.services.studio import paid as p

VE = frappe.ValidationError
NOW = datetime(2026, 11, 25, 9)
TODAY = "2026-11-25"
HERE = os.path.dirname(__file__)


class TestRound(unittest.TestCase):
	def test_needs_code_and_date(self):
		p.validate_round("R1", "2026-11-21")
		with self.assertRaises(VE):
			p.validate_round("R1", None)
		with self.assertRaises(VE):
			p.validate_round("", "2026-11-21")

	def test_read_dates(self):
		d = p.read_dates("2026-11-21", 3, 7)
		self.assertEqual(d["d4"], date(2026, 11, 24))
		self.assertEqual(d["d7"], date(2026, 11, 28))
		self.assertEqual(p.read_dates("2026-11-21", 2, 5)["d7"], date(2026, 11, 26))


class TestAdState(unittest.TestCase):
	def test_values(self):
		for s in p.AD_STATES:
			p.validate_state_value(s)
		with self.assertRaises(VE):
			p.validate_state_value("Paused")

	def test_state_needs_round_with_date(self):
		with self.assertRaises(VE):
			p.state_change("", "Testing", None, None, None, TODAY, NOW)
		with self.assertRaises(VE):
			p.state_change("", "Testing", "R1", None, None, TODAY, NOW)
		self.assertIn("state_set_at", p.state_change("", "Testing", "R1", "2026-11-21", None, TODAY, NOW))

	def test_blank_state_without_round_ok(self):
		self.assertEqual(p.state_change("", "", None, None, None, TODAY, NOW), {})

	def test_winner_stamps_cbo_once(self):
		out = p.state_change("Testing", "Winner", "R1", "2026-11-21", None, TODAY, NOW)
		self.assertEqual(out["cbo_on"], TODAY)
		out = p.state_change("Winner", "In scale", "R1", "2026-11-21", "2026-11-22", TODAY, NOW)
		self.assertNotIn("cbo_on", out)
		out = p.state_change("Testing", "Winner", "R1", "2026-11-21", "2026-11-01", TODAY, NOW)
		self.assertNotIn("cbo_on", out)

	def test_unchanged_state_stamps_nothing(self):
		self.assertEqual(p.state_change("Off", "Off", "R1", "2026-11-21", None, TODAY, NOW), {})

	def test_version_belongs(self):
		p.validate_version_belongs("PC-1", "PC-1")
		p.validate_version_belongs("PC-1", None)
		p.validate_version_belongs(None, "PC-2")
		with self.assertRaises(VE):
			p.validate_version_belongs("PC-1", "PC-2")


class TestQueue(unittest.TestCase):
	def test_state_values_include_queued_first(self):
		self.assertEqual(p.AD_STATES[:3], ("", "Queued", "Testing"))
		p.validate_state_value("Queued")

	def test_queued_needs_version_and_no_round(self):
		self.assertEqual(p.queue_errors("Queued", "PC-1-v1", None), [])
		self.assertTrue(p.queue_errors("Queued", "", None))
		self.assertTrue(p.queue_errors("Queued", "PC-1-v1", "R3"))
		self.assertEqual(p.queue_errors("Testing", "", "R3"), [])

	def test_queued_needs_no_round_for_state_change(self):
		out = p.state_change("", "Queued", None, None, None, TODAY, NOW)
		self.assertIn("state_set_at", out)
		self.assertNotIn("cbo_on", out)

	def test_leaving_queue_needs_round_and_clears_rank(self):
		with self.assertRaises(frappe.ValidationError):
			p.state_change("Queued", "Testing", None, None, None, TODAY, NOW, 3)
		out = p.state_change("Queued", "Testing", "R3", "2026-11-28", None, TODAY, NOW, 3)
		self.assertIsNone(out["queue_rank"])
		self.assertIsNone(p.state_change("Queued", "", None, None, None, TODAY, NOW, 2)["queue_rank"])

	def test_rank_kept_while_queued(self):
		self.assertNotIn("queue_rank", p.state_change("Queued", "Queued", None, None, None, TODAY, NOW, 2))

	def test_one_queued_or_live_ad_per_version(self):
		self.assertTrue(p.one_active_ad_errors("Queued", "V", ["Testing"]))
		self.assertTrue(p.one_active_ad_errors("Testing", "V", ["Queued"]))
		self.assertTrue(p.one_active_ad_errors("In scale", "V", ["Winner"]))
		self.assertEqual(p.one_active_ad_errors("Queued", "V", ["Off", "", None]), [])
		self.assertEqual(p.one_active_ad_errors("Off", "V", ["Testing"]), [])
		self.assertEqual(p.one_active_ad_errors("Queued", "", ["Testing"]), [])

	def test_json_fields(self):
		import json
		from pathlib import Path
		d = json.loads((Path(p.__file__).parents[2] / "jarz_studio/doctype/studio_ad/studio_ad.json").read_text(encoding="utf-8"))
		f = {x["fieldname"]: x for x in d["fields"]}
		self.assertEqual(f["queue_rank"]["fieldtype"], "Int")
		self.assertEqual(f["queue_note"]["fieldtype"], "Small Text")
		self.assertTrue(f["state"]["options"].split(chr(10))[1] == "Queued")


class TestNoNumbersOnAd(unittest.TestCase):
	def test_json_has_no_metric_fields(self):
		path = os.path.join(HERE, "..", "..", "jarz_studio", "doctype", "studio_ad", "studio_ad.json")
		with open(path, encoding="utf-8") as fh:
			names = [f["fieldname"] for f in json.load(fh)["fields"]]
		self.assertEqual(p.forbidden_number_fields(names), [])
		self.assertEqual(p.forbidden_number_fields(["spend", "note"]), ["spend"])


if __name__ == "__main__":
	unittest.main()
