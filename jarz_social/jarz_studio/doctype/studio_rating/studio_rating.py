"""Controller for Studio Rating (section 4.5): one 1 to 5 score per person per target.

Name is ``{version or asset}::{person_key}``; re-rating updates the same row (``services.studio.ratings.rate``).
Nobody deletes a rating (a rated version is immutable). The first rating locks the version.
Notifying the piece assignee is the notifications package's job (hook point: ``on_update``).
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime

from jarz_social.services.studio import flags
from jarz_social.services.studio import ratings, versions
from jarz_social.services.studio.common import blank, null_if_blank, refuse


class StudioRating(Document):
	def autoname(self):
		refuse(ratings.target_errors(self.version, self.asset))
		self.name = ratings.rating_name(self.version, self.asset, self.person)

	def validate(self):
		importing = flags.importing()
		self.legacy_id = null_if_blank(self.legacy_id)
		if blank(self.rated_at):
			self.rated_at = now_datetime()
		errors = ratings.target_errors(self.version, self.asset)
		errors += ratings.score_errors(self.score)
		errors += ratings.owner_errors(self.person, None if importing else ratings.caller_person(), importing)
		if self.is_new():
			field, target = ratings.target_of(self.version, self.asset) or (None, None)
			if field:
				doctype = "Studio Version" if field == "version" else "Studio Asset"
				errors += ratings.open_errors(True, frappe.db.get_value(doctype, target, "rating_open"), importing)
		else:
			before = self.get_doc_before_save()
			if before:
				errors += ratings.identity_change_errors(before.as_dict(), self.as_dict())
		refuse(errors)

	def after_insert(self):
		if self.version:
			versions.lock(self.version)

	def on_update(self):
		field, target = ratings.target_of(self.version, self.asset) or (None, None)
		if field:
			ratings.refresh_stats(field, target)

	def on_trash(self):
		if not flags.uninstalling():
			frappe.throw("A rating cannot be deleted.", frappe.ValidationError)
