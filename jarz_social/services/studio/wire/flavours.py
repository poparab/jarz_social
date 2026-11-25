"""Flavour, FlavourRef, Prices (API_CONTRACT 2.2, 2.13). DB: Studio Flavour."""

from __future__ import annotations

from jarz_social.services.studio.wire._fmt import iso_date, iso_dt, lines, money, text_or_none
from jarz_social.services.studio.wire.actions import actions_for


def flavour_ref(row) -> dict | None:
	if not row:
		return None
	return {"id": row.get("flavour_id") or row.get("name"), "name": row.get("flavour_name") or row.get("name")}


def prices(item_code, price_for) -> dict | None:
	"""``{medium, large}`` in whole EGP read through ``price_for(item_code, size)``; null without an item code."""
	if not item_code:
		return None
	return {"medium": money(price_for(item_code, "Medium")), "large": money(price_for(item_code, "Large"))}


def flavour(row, price_for, roles=()) -> dict:
	"""``price_for`` is ``services.studio.flavours.price_for`` (or a stand-in)."""
	item_code = text_or_none(row.get("item_code"))
	return {
		"id": row.get("flavour_id") or row.get("name"),
		"name": row.get("flavour_name"),
		"status": row.get("status"),
		"available_from": iso_date(row.get("available_from")),
		"available_to": iso_date(row.get("available_to")),
		"item_code": item_code,
		"note": text_or_none(row.get("note")),
		"keywords": lines(row.get("name_keywords")),
		"prices": prices(item_code, price_for),
		"sort_order": int(row.get("sort_order") or 0),
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Flavour", roles, row),
	}
