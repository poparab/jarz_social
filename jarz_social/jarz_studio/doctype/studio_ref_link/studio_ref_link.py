"""Studio Ref Link: a reference attached to a shot or a piece (DATA_MODEL 6.3)."""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import flags
from jarz_social.services.studio import shoot as rules


class StudioRefLink(Document):
	def validate(self):
		self.real = rules.validate_ref_link(self, flags.importing())["real"]
		key = rules.ref_link_key(self)
		# (reference, shot, piece) is unique: compare in Python so blank shot/piece match exactly.
		for row in frappe.get_all(
			"Studio Ref Link",
			filters={"reference": self.reference, "name": ["!=", self.name]},
			fields=["name", "reference", "shot", "piece"],
		):
			if rules.ref_link_key(row) == key:
				frappe.throw(f"This reference is already linked there ({row['name']}).")
