"""Controller for Studio Asset (section 4.10): raw material, with the consent record of customer content."""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import flags
from jarz_social.services.studio import assets

from jarz_social.services.studio.actor import CREATOR, FOUNDER, LEAD, STORY_LEAD, SYSTEM_MANAGER
from jarz_social.services.studio.common import null_if_blank, refuse

CONSENT_WRITERS = {FOUNDER, LEAD, CREATOR, STORY_LEAD, SYSTEM_MANAGER}


class StudioAsset(Document):
	def validate(self):
		importing = flags.importing()
		self.legacy_id = null_if_blank(self.legacy_id)
		errors = assets.consent_errors(self.as_dict())
		if not importing:
			if self.is_new():
				errors += assets.finished_errors(self.as_dict(), frappe.session.user, frappe.get_roles(), flags.in_version_add())
			before = None if self.is_new() else self.get_doc_before_save()
			can_write = bool(CONSENT_WRITERS & set(frappe.get_roles()))
			errors += assets.consent_change_errors(before.as_dict() if before else {}, self.as_dict(), can_write)
		refuse(errors)
