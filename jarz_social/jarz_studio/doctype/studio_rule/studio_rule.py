"""Controller for Studio Rule (section 3.3). Rules live in services/studio/rules.py."""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import flags
from jarz_social.services.studio import actor, rules
from jarz_social.services.studio.common import blank_to_none

ROW_FIELDS = ("name", "valid_from", "value", "note", "archived")


def _rows(doc_rows):
	return [{f: r.get(f) for f in ROW_FIELDS} for r in (doc_rows or ())]


class StudioRule(Document):
	def validate(self):
		self.legacy_id = blank_to_none(self.legacy_id)
		for r in self.get("dated_values") or ():
			r.legacy_id = blank_to_none(r.get("legacy_id"))
		if flags.importing():
			return
		before = self.get_doc_before_save()
		have = set(actor.user_roles())
		is_founder = bool(have & {"Studio Founder", "System Manager"})
		errors = rules.check_rule_rows(
			_rows(self.get("dated_values")), _rows(before.get("dated_values")) if before else [], is_founder
		)
		if errors:
			frappe.throw("<br>".join(dict.fromkeys(errors)), frappe.ValidationError)

	def on_update(self):
		rules.clear_cache()
