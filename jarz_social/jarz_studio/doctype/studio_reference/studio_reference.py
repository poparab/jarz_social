"""Studio Reference: an ad or post to learn from or remake (DATA_MODEL 7.2)."""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import flags
from jarz_social.services.studio import references as rules


class StudioReference(Document):
	def validate(self):
		rules.validate_ranges(self)
		rules.validate_metrics(self.metrics_json)
		rules.validate_made_rows(self.get("made"))
		before = self.get_doc_before_save()
		privileged = flags.privileged()
		self.status = rules.resolve_status(
			self.status,
			len(self.get("made") or []),
			len(self.get("notes") or []),
			before.status if before else None,
			frappe.get_roles(),
			privileged,
			flags.importing(),
		)
		group = None
		if self.competitor:
			group = frappe.db.get_value("Studio Competitor", self.competitor, "competitor_group")
		self.remake = rules.remake_rule(group, self.market, bool(self.competitor), self.remake)
