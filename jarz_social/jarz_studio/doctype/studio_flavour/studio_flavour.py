"""Controller for Studio Flavour (section 3.2)."""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import flags
from jarz_social.services.studio.rules import today_cairo
from jarz_social.services.studio.common import blank_to_none
from jarz_social.services.studio.settings_checks import check_flavour


class StudioFlavour(Document):
	def validate(self):
		self.legacy_id = blank_to_none(self.legacy_id)
		errors = check_flavour(
			self.flavour_id, self.status, self.available_from, self.available_to, today_cairo(), flags.importing()
		)
		if errors:
			frappe.throw("<br>".join(errors), frappe.ValidationError)
		# Changing status or a date also runs the consistency checks (section 11); they only warn and
		# never refuse. That runner (services/studio/checks.py) belongs to another group and is called
		# by the move/edit endpoints, not from here.
