"""Studio Campaign: one home per shoot topic (a launch, a tease, a shoot batch, a series season). Rules live in
``services.studio.campaigns``; the title is built by the server."""

from __future__ import annotations

from frappe.model.document import Document

from jarz_social.services.studio import campaigns


class StudioCampaign(Document):
	def validate(self):
		campaigns.validate_doc(self)
