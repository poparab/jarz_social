"""Import marks: one ``Studio Import Mark`` row per document the importer created, updated or adopted.

The importer puts the old ``modified`` time back on a row (``_stamp``), so the row itself cannot tell "left as imported" from
"saved by a person afterwards" once the old time is far in the past. The mark keeps the ``modified`` value the row held when
the run ended. Any later save by anyone (a person, the bot, a job) gives the row a new ``modified``, so
``changed_since_import`` is a plain comparison and needs no guess from dates.

``adopted`` marks a row that was already on the site (found by its natural key, or by the name the app would give it) and was
only taken over: the importer did not create it, so prune never deletes it.

A row with no mark was imported before marks existed (or never touched by a run that changed it). Prune treats it as "unknown"
and keeps it unless the operator states the time of the last import run (``prune.run(..., unmarked_untouched_since=...)``).
"""

from __future__ import annotations

import hashlib
from typing import Any

import frappe

MARK = "Studio Import Mark"


def mark_key(doctype: str, name: str) -> str:
	return hashlib.sha1(f"{doctype}\x1f{name}".encode("utf-8")).hexdigest()


def write(doctype: str, name: str, adopted: bool = False) -> None:
	"""Record the row's current ``modified`` (call after the importer's last write to it). ``adopted`` is sticky."""
	modified = frappe.db.get_value(doctype, name, "modified")
	key = mark_key(doctype, name)
	held = frappe.db.get_value(MARK, key, ["stamped_modified", "adopted"], as_dict=True) if frappe.db.exists(MARK, key) else None
	if held is None:
		doc = frappe.get_doc(
			{"doctype": MARK, "name": key, "mark_key": key, "ref_doctype": doctype, "ref_name": name,
			 "stamped_modified": modified, "adopted": 1 if adopted else 0}
		)  # fmt: skip
		doc.flags.ignore_permissions = True
		doc.insert()
		return
	vals: dict[str, Any] = {}
	if str(held.get("stamped_modified")) != str(modified):
		vals["stamped_modified"] = modified
	if adopted and not held.get("adopted"):
		vals["adopted"] = 1
	if vals:
		frappe.db.set_value(MARK, key, vals, update_modified=False)


def load() -> dict[tuple[str, str], dict]:
	"""Every mark on the site: ``{(doctype, name): {"stamped_modified", "adopted"}}``."""
	rows = frappe.get_all(MARK, fields=["ref_doctype", "ref_name", "stamped_modified", "adopted"], limit_page_length=0)
	return {(r["ref_doctype"], r["ref_name"]): {"stamped_modified": r["stamped_modified"], "adopted": int(r.get("adopted") or 0)} for r in rows}


def forget(doctype: str, name: str) -> None:
	key = mark_key(doctype, name)
	if frappe.db.exists(MARK, key):
		frappe.delete_doc(MARK, key, force=True, ignore_permissions=True, delete_permanently=True)
