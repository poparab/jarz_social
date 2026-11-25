"""Studio Shoot: a shoot day (DATA_MODEL 6.1). Rules live in services.studio.shoot."""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import flags
from jarz_social.services.studio import shoot as rules


def _privileged() -> bool:
	return flags.privileged()


class StudioShoot(Document):
	def validate(self):
		rules.validate_shoot(self.status, self.shoot_date)
		before = self.get_doc_before_save()
		self.share_token = rules.share_token_for_save(
			self.share_token,
			before.share_token if before else None,
			frappe.get_roles(),
			_privileged(),
		)
		if self.status == "Ready" and not self.is_new() and not flags.importing():
			shots = frappe.get_all(
				"Studio Shot",
				filters={"shoot": self.name, "archived": 0},
				fields=["name", "what", "archived", *rules.BRIEF_FIELDS],
			)
			rules.assert_every_shot_has_brief(self.status, shots)
