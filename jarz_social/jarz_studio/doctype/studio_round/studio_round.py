"""Studio Round: a paid test round (DATA_MODEL 8.1). d4 / d7 are derived in services.studio.paid."""

from __future__ import annotations

from frappe.model.document import Document

from jarz_social.services.studio import paid


class StudioRound(Document):
	def validate(self):
		paid.validate_round(self.round_code, self.launch_date)
