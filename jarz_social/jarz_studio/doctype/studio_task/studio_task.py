"""Studio Task: a one-off ask or one line of a shoot's prep list (DATA_MODEL 6.4)."""

from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime

from jarz_social.services.studio import actor
from jarz_social.services.studio import shoot as rules


class StudioTask(Document):
	def validate(self):
		rules.validate_task(self)
		person = actor.person_for_user() if self.done and not self.done_by else None
		self.done_by, self.done_at = rules.task_tick_fields(
			self.done, self.done_by, self.done_at, person, now_datetime()
		)
