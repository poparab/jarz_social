"""Flavour availability and catalogue prices (section 3.2).

Prices are never stored in a Studio DocType: they are read from ERPNext at runtime.
"""

from __future__ import annotations

from datetime import date

import frappe

from jarz_social.services.studio.common import to_date

SIZES = {"medium": "Medium", "large": "Large"}


def _field(flavour, name):
	if isinstance(flavour, dict):
		return flavour.get(name)
	return getattr(flavour, name, None)


def _load(flavour):
	if isinstance(flavour, str):
		return frappe.db.get_value(
			"Studio Flavour", flavour, ["status", "available_from", "available_to", "archived"], as_dict=True
		)
	return flavour


def is_live(flavour, on_date=None) -> bool:
	"""Is the flavour on sale on ``on_date`` (default today)? ``flavour`` is a name or a doc/dict.

	live: inside its dates (an empty date is open-ended). seasonal: only inside a dated window.
	coming: only once its 'Out from' date has come. paused (and archived): never.
	"""
	f = _load(flavour)
	if not f or _field(f, "archived"):
		return False
	on = to_date(on_date) or date.fromisoformat(str(frappe.utils.nowdate())[:10])
	a, b = to_date(_field(f, "available_from")), to_date(_field(f, "available_to"))
	inside = (a is None or a <= on) and (b is None or on <= b)
	status = _field(f, "status")
	if status == "live":
		return inside
	if status == "seasonal":
		return (a is not None or b is not None) and inside
	if status == "coming":
		return a is not None and inside
	return False


def erp_item_name(item_code: str, size: str) -> str | None:
	"""ERPNext item for a flavour's ``item_code`` and size: 'Blueberry' + 'Large' -> 'Blueberry Large'."""
	label = SIZES.get(str(size or "").strip().lower())
	if not item_code or not label:
		return None
	return f"{item_code.strip()} {label}"


def _lookup_erp_price(item_name: str):
	"""The one place that reads a price from ERPNext (the spec leaves the source open).

	Newest selling Item Price, else Item.standard_rate. frappe.db bypasses user permissions, so Studio
	roles need no right on ERPNext DocTypes.
	"""
	rows = frappe.get_all(
		"Item Price",
		filters={"item_code": item_name, "selling": 1},
		fields=["price_list_rate"],
		order_by="valid_from desc, modified desc",
		limit_page_length=1,
	)
	if rows and rows[0].get("price_list_rate"):
		return rows[0]["price_list_rate"]
	return frappe.db.get_value("Item", item_name, "standard_rate")


def price_for(item_code: str, size: str):
	"""Catalogue price in EGP (float) of ``item_code`` at ``size`` (Medium / Large), or None if unknown."""
	name = erp_item_name(item_code, size)
	if not name:
		return None
	price = _lookup_erp_price(name)
	return float(price) if price else None
