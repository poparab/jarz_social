"""Old ids and new names. An old id is the new ``legacy_id``; a new object without one answers with its name."""

from __future__ import annotations

import frappe

from jarz_social.services.studio.compat.translate._c import key_of


class Ids:
	"""Per-request lookups. (The parity run uses ``translate._c.IdentityIds`` instead.)"""

	def __init__(self):
		self._old: dict[str, dict] = {}

	def old(self, doctype: str, name):
		name = key_of(name)
		if not name:
			return name
		if doctype not in self._old:
			rows = frappe.get_all(doctype, fields=["name", "legacy_id"], limit_page_length=0)
			self._old[doctype] = {r["name"]: (r.get("legacy_id") or r["name"]) for r in rows}
		return self._old[doctype].get(name, name)

	def new(self, doctype: str, old_id):
		"""The document name for an old id (legacy id first, then the name itself); ``None`` when there is none."""
		old_id = str(old_id or "").strip()
		if not old_id:
			return None
		found = frappe.db.get_value(doctype, {"legacy_id": old_id}, "name")
		if found:
			return found
		return old_id if frappe.db.exists(doctype, old_id) else None
