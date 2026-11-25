"""Controller for Studio Creative Reading (section 4.9): what a finished file shows.

Named ``{version or asset}::read``; a new reading on the same target replaces the row
(``services.studio.readings.save_reading``).
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime

from jarz_social.services.studio import readings
from jarz_social.services.studio.common import blank, null_if_blank, refuse


class StudioCreativeReading(Document):
	def autoname(self):
		refuse(readings.target_errors(self.version, self.asset))
		self.name = readings.reading_name(self.version, self.asset)

	def validate(self):
		self.legacy_id = null_if_blank(self.legacy_id)
		if blank(self.at):
			self.at = now_datetime()
		if blank(self.read_by):
			self.read_by = frappe.session.user
		refuse(readings.reading_errors(self.as_dict()))
