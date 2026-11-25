"""Studio Competitor: an account whose ads and posts we learn from (DATA_MODEL 7.1)."""

from __future__ import annotations

from frappe.model.document import Document

from jarz_social.services.studio import flags
from jarz_social.services.studio import references as rules


class StudioCompetitor(Document):
	def validate(self):
		rules.validate_competitor(
			self.competitor_group, self.market, self.competitor_status, self.removed_why, flags.importing()
		)
