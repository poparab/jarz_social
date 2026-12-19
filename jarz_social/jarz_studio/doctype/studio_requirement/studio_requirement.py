"""Controller for Studio Requirement: which piece data is required from which stage. The rules live in
services/studio/requirements.py. A row is never deleted: archive it. Only the Founder rewrites an existing row."""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import actor, flags, requirements

ROW_FIELDS = ("name", "stage", "format", "use", "field", "mode", "scope", "valid_from", "note", "archived")


def _row(doc):
	return {f: doc.get(f) for f in ROW_FIELDS}


class StudioRequirement(Document):
	def validate(self):
		if flags.importing():
			return
		before = self.get_doc_before_save()
		is_founder = bool(set(actor.user_roles()) & {"Studio Founder", "System Manager"})
		row = _row(self)
		others = frappe.get_all(
			"Studio Requirement",
			filters={"name": ["!=", self.name or ""]},
			fields=list(requirements.ROW_FIELDS),
			limit_page_length=0,
		)
		errors = requirements.row_errors(row, others)
		errors += requirements.edit_errors(_row(before) if before else None, row, is_founder)
		if errors:
			frappe.throw("<br>".join(dict.fromkeys(errors)), frappe.ValidationError)

	def on_update(self):
		requirements.clear_cache()

	def on_trash(self):
		frappe.throw("A requirement is never deleted: archive it instead.", frappe.ValidationError)
