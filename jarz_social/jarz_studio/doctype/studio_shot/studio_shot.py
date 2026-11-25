"""Studio Shot: one shot card on a shoot (DATA_MODEL 6.2).

Ticking ``done`` is plain fields plus validation here. Moving the served pieces on is the
lifecycle package's job, not this controller's.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime

from jarz_social.services.studio import flags
from jarz_social.services.studio import actor
from jarz_social.services.studio import shoot as rules


class StudioShot(Document):
	def validate(self):
		rules.validate_shot_pieces(self.get("pieces"))
		person = actor.person_for_user() if self.done and not self.done_by else None
		self.done_by, self.done_at = rules.tick_fields(
			self.done, self.done_by, self.done_at, person, now_datetime(), flags.importing()
		)
