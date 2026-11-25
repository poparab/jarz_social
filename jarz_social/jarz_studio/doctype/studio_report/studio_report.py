"""Studio Report: the index entry for a page Claude produced (DATA_MODEL 9.2).

Decisions a report raised are found by Studio Decision.report.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import reports


class StudioReport(Document):
	def validate(self):
		errors = reports.evaluate(
			{
				"report_date": self.report_date,
				"report_kind": self.report_kind,
				"url": self.url,
				"data_json": self.data_json,
			}
		)
		if errors:
			frappe.throw("<br>".join(errors), frappe.ValidationError)
		if not self.legacy_id:
			self.legacy_id = None  # a unique index must see NULL, never an empty string
