import unittest
from datetime import date
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import flavours  # noqa: E402

ON = date(2026, 11, 25)


def fl(status, a=None, b=None, archived=0):
	return {"status": status, "available_from": a, "available_to": b, "archived": archived}


class TestIsLive(unittest.TestCase):
	def test_live_open_ended(self):
		self.assertTrue(flavours.is_live(fl("live"), ON))

	def test_live_inside_and_outside_window(self):
		self.assertTrue(flavours.is_live(fl("live", "2026-11-01", "2026-12-31"), ON))
		self.assertFalse(flavours.is_live(fl("live", "2026-11-01", "2026-11-20"), ON))
		self.assertFalse(flavours.is_live(fl("live", "2026-12-01"), ON))

	def test_paused_never(self):
		self.assertFalse(flavours.is_live(fl("paused"), ON))
		self.assertFalse(flavours.is_live(fl("paused", "2026-01-01"), ON))

	def test_seasonal_needs_window(self):
		self.assertFalse(flavours.is_live(fl("seasonal"), ON))
		self.assertTrue(flavours.is_live(fl("seasonal", "2026-11-20", "2026-12-01"), ON))
		self.assertFalse(flavours.is_live(fl("seasonal", "2027-02-01", "2027-03-30"), ON))

	def test_coming(self):
		self.assertFalse(flavours.is_live(fl("coming"), ON))
		self.assertFalse(flavours.is_live(fl("coming", "2026-12-05"), ON))
		self.assertTrue(flavours.is_live(fl("coming", "2026-11-25"), ON))

	def test_archived_never(self):
		self.assertFalse(flavours.is_live(fl("live", archived=1), ON))

	def test_by_name_loads_row(self):
		with patch.object(flavours.frappe.db, "get_value", return_value=fl("live")) as gv:
			self.assertTrue(flavours.is_live("blueberry-cheesecake", ON))
		self.assertEqual(gv.call_args[0][:2], ("Studio Flavour", "blueberry-cheesecake"))

	def test_unknown_name(self):
		with patch.object(flavours.frappe.db, "get_value", return_value=None):
			self.assertFalse(flavours.is_live("nope", ON))

	def test_date_string_input(self):
		self.assertFalse(flavours.is_live(fl("live", "2026-12-01"), "2026-11-25"))


class TestPrice(unittest.TestCase):
	def test_item_name(self):
		self.assertEqual(flavours.erp_item_name("Blueberry", "large"), "Blueberry Large")
		self.assertEqual(flavours.erp_item_name("Redvelvet", "Medium"), "Redvelvet Medium")
		self.assertIsNone(flavours.erp_item_name("Blueberry", "huge"))
		self.assertIsNone(flavours.erp_item_name("", "Large"))

	def test_price_for(self):
		with patch.object(flavours, "_lookup_erp_price", return_value=160) as lk:
			self.assertEqual(flavours.price_for("Blueberry", "Large"), 160.0)
		lk.assert_called_once_with("Blueberry Large")

	def test_unknown_price_is_none(self):
		with patch.object(flavours, "_lookup_erp_price", return_value=None):
			self.assertIsNone(flavours.price_for("Blueberry", "Large"))
		self.assertIsNone(flavours.price_for("Blueberry", "huge"))


if __name__ == "__main__":
	unittest.main()
