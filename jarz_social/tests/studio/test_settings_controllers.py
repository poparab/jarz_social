"""Controllers import under the stub and wire the pure checks (smoke)."""

import unittest
from datetime import date
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.jarz_studio.doctype.studio_claim.studio_claim import StudioClaim  # noqa: E402
from jarz_social.jarz_studio.doctype.studio_flavour.studio_flavour import StudioFlavour  # noqa: E402
from jarz_social.jarz_studio.doctype.studio_moment.studio_moment import StudioMoment  # noqa: E402
from jarz_social.jarz_studio.doctype.studio_rule.studio_rule import StudioRule  # noqa: E402


class TestControllers(unittest.TestCase):
	def test_flavour_refuses_live_with_future_date(self):
		d = StudioFlavour(flavour_id="mango", status="live", available_from="2099-01-01", available_to=None, legacy_id="")
		with self.assertRaises(_frappe_stub.sys.modules["frappe"].ValidationError):
			d.validate()

	def test_flavour_ok_and_legacy_id_null(self):
		d = StudioFlavour(flavour_id="mango", status="live", available_from=None, available_to=None, legacy_id="")
		d.validate()
		self.assertIsNone(d.legacy_id)

	def test_claim_bad_status(self):
		d = StudioClaim(claim_id="x", status="NOPE", keywords_json=None, legacy_id=None)
		with self.assertRaises(_frappe_stub.sys.modules["frappe"].ValidationError):
			d.validate()

	def test_moment_derives_effective_date_from_parent(self):
		d = StudioMoment(
			kind="budget_step", date="2026-01-01", end_date=None, parent_moment="MOM-1", offset_days=2,
			flavour=None, archived=0, name="MOM-2", legacy_id="",
		)
		d.is_new = lambda: True
		with patch("frappe.db.get_value", return_value=date(2026, 12, 1), create=True):
			d.validate()
		self.assertEqual(d.effective_date, date(2026, 12, 3))


if __name__ == "__main__":
	unittest.main()
