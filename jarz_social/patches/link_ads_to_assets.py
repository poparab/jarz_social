"""Link the Meta ads that have no Studio piece to their Library file (Studio Asset), from the reviewed evidence map.

``patches/data/ad_asset_map_2026_12.json`` is keyed by Meta ad id: ``{asset, ad_name, evidence, confidence}``. Each entry
sets ``Social Ad.studio_asset``. Idempotent and create-only: an ad that has a ``studio_piece`` or a ``studio_asset``
already is never changed, an ad id that is not in the ``Social Ad`` table and an asset that does not exist are skipped
(and counted), and a second run sets nothing.
"""

from __future__ import annotations

import json
import os

import frappe

MAP_FILE = os.path.join(os.path.dirname(__file__), "data", "ad_asset_map_2026_12.json")
TRUSTED = ("exact", "strong")


def load_map(path: str = MAP_FILE) -> dict:
	with open(path, encoding="utf8") as f:
		return json.load(f)


def apply_map(entries: dict) -> dict:
	"""Apply ``entries``; counts: ``set``, ``kept`` (already linked), ``no_ad``, ``no_asset``, ``skipped``."""
	counts = {"set": 0, "kept": 0, "no_ad": 0, "no_asset": 0, "skipped": 0}
	for ad_id, e in entries.items():
		asset = (e or {}).get("asset")
		if not asset or (e or {}).get("confidence") not in TRUSTED:
			counts["skipped"] += 1
			continue
		if not frappe.db.exists("Social Ad", ad_id):
			counts["no_ad"] += 1
			continue
		have = frappe.db.get_value("Social Ad", ad_id, ["studio_piece", "studio_asset"], as_dict=True) or {}
		if have.get("studio_piece") or have.get("studio_asset"):
			counts["kept"] += 1
		elif not frappe.db.exists("Studio Asset", asset):
			counts["no_asset"] += 1
		else:
			frappe.db.set_value("Social Ad", ad_id, "studio_asset", asset, update_modified=False)
			counts["set"] += 1
	return counts


def execute():
	counts = apply_map(load_map())
	print(f"link_ads_to_assets: {counts}")
