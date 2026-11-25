"""Controller for Studio Media (section 4.3): one stored file, never a Frappe File."""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import flags, media
from jarz_social.services.studio.common import null_if_blank, refuse
from jarz_social.services.studio.settings import get_settings


class StudioMedia(Document):
	def validate(self):
		self.s3_key = null_if_blank(self.s3_key)
		self.legacy_id = null_if_blank(self.legacy_id)
		if not self.is_new():
			before = self.get_doc_before_save()
			if before and not flags.importing():  # a re-run sets the planned key; the copy job owns the write-once fields
				refuse(media.change_errors(before.as_dict(), self.as_dict()))
		refuse(media.media_errors(self.as_dict(), get_settings().get("media_cdn_base")))

	def on_trash(self):
		usage = {}
		for doctype, field in media.REFERENCED_BY:
			try:
				if frappe.get_meta(doctype).has_field(field):
					usage[f"{doctype}.{field}"] = frappe.db.count(doctype, {field: self.name})
			except Exception:  # DocType of another group not installed yet
				continue
		refuse(media.in_use_errors(usage))
