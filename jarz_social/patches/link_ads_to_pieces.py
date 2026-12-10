"""Link the Meta ads that spent in Nov-Dec 2026 to the Studio piece each one was, from the reviewed evidence map.

``patches/data/ad_piece_map_2026_12.json`` is keyed by Meta ad id: ``{piece, ad_name, evidence, confidence}`` (only
``exact`` and ``strong`` entries carry a piece). Each entry sets ``Social Ad.studio_piece`` and ``piece_match`` = ``Map``.

Idempotent and create-only: an ad that already has a ``studio_piece`` is never changed, an ad id that is not in the
``Social Ad`` table yet and a piece that does not exist are skipped (and counted), and a second run sets nothing.
"""

from __future__ import annotations

import json
import os

import frappe

MAP_FILE = os.path.join(os.path.dirname(__file__), "data", "ad_piece_map_2026_12.json")
TRUSTED = ("exact", "strong")


def load_map(path: str = MAP_FILE) -> dict:
	with open(path, encoding="utf8") as f:
		return json.load(f)


def apply_map(entries: dict) -> dict:
	"""Apply ``entries`` and return the counts: ``set``, ``kept`` (already linked), ``no_ad``, ``no_piece``, ``skipped``."""
	counts = {"set": 0, "kept": 0, "no_ad": 0, "no_piece": 0, "skipped": 0}
	for ad_id, e in entries.items():
		piece = (e or {}).get("piece")
		if not piece or (e or {}).get("confidence") not in TRUSTED:
			counts["skipped"] += 1
			continue
		current = frappe.db.get_value("Social Ad", ad_id, "studio_piece", as_dict=False) if frappe.db.exists("Social Ad", ad_id) else False
		if current is False:
			counts["no_ad"] += 1
		elif current:
			counts["kept"] += 1
		elif not frappe.db.exists("Studio Piece", piece):
			counts["no_piece"] += 1
		else:
			frappe.db.set_value("Social Ad", ad_id, {"studio_piece": piece, "piece_match": "Map"}, update_modified=False)
			counts["set"] += 1
	return counts


def execute():
	counts = apply_map(load_map())
	print(f"link_ads_to_pieces: {counts}")
