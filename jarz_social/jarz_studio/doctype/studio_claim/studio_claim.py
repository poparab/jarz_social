"""Controller for Studio Claim (section 3.4): a read-only copy of the facts registry.

Only services/studio/claims.py::sync (as Administrator) writes it; every field is read-only on the form.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio.common import blank_to_none
from jarz_social.services.studio.settings_checks import check_claim


class StudioClaim(Document):
	def validate(self):
		self.legacy_id = blank_to_none(self.legacy_id)
		errors = check_claim(self.claim_id, self.status, self.keywords_json)
		if errors:
			frappe.throw("<br>".join(errors), frappe.ValidationError)
