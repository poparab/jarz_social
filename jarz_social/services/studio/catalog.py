"""The live catalogue prices, read from ERPNext (never written in code).

* Jar prices: the newest selling ``Item Price`` of each Studio Flavour's Medium and Large item (the item is
  ``<item_code> Medium`` / ``<item_code> Large``, see ``flavours.erp_item_name``), else ``Item.standard_rate``.
* Bundle prices: ``Jarz Bundle.bundle_price`` of every bundle that is not disabled (the DocType the ``jarz_pos`` app
  defines; read by name with ``frappe.get_all``, no ``jarz_pos`` code is imported).

Three queries in all, cached for a few minutes so a calendar read or a write check does not ask ERPNext each time.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import flavours

CACHE_KEY = "studio_catalog_prices"
CACHE_SECONDS = 300
SIZES = ("Medium", "Large")


def _jar_prices() -> list[float]:
	codes = [c for c in frappe.get_all("Studio Flavour", fields=["item_code"], pluck="item_code", limit_page_length=0) if c]
	names = [n for c in dict.fromkeys(codes) for n in (flavours.erp_item_name(c, s) for s in SIZES) if n]
	if not names:
		return []
	newest: dict[str, float] = {}
	for row in frappe.get_all(
		"Item Price",
		filters={"item_code": ["in", names], "selling": 1},
		fields=["item_code", "price_list_rate"],
		order_by="valid_from asc, modified asc",
		limit_page_length=0,
	):
		if row.get("price_list_rate"):
			newest[row["item_code"]] = float(row["price_list_rate"])  # ascending: the last row is the newest
	missing = [n for n in names if n not in newest]
	if missing:
		for row in frappe.get_all("Item", filters={"name": ["in", missing]}, fields=["name", "standard_rate"], limit_page_length=0):
			if row.get("standard_rate"):
				newest[row["name"]] = float(row["standard_rate"])
	return list(newest.values())


def _bundle_prices() -> list[float]:
	rows = frappe.get_all("Jarz Bundle", filters={"disabled": 0}, fields=["bundle_price"], limit_page_length=0)
	return [float(r["bundle_price"]) for r in rows if r.get("bundle_price")]


def live_prices() -> list[float]:
	"""Every price a file may show, sorted and without repeats: jars and live bundles. Empty when ERPNext holds none
	(a check that needs a catalogue then has nothing to compare and flags nothing)."""
	cache = frappe.cache()
	cached = cache.get_value(CACHE_KEY)
	if cached is not None:
		return list(cached)
	prices = sorted({*_jar_prices(), *_bundle_prices()})
	cache.set_value(CACHE_KEY, prices, expires_in_sec=CACHE_SECONDS)
	return list(prices)
