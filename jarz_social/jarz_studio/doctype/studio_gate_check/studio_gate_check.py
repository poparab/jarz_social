"""Controller for Studio Gate Check (section 4.8): a recorded check. No edit, no delete.

``gate.py`` (the machine gate, later) creates these through ``attest`` and ``run``.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime

from jarz_social.services.studio import flags, lifecycle, rejected
from jarz_social.services.studio import gate_checks
from jarz_social.services.studio.common import blank, null_if_blank, refuse


class StudioGateCheck(Document):
	def validate(self):
		importing = flags.importing()
		if not self.is_new() and not importing:
			frappe.throw("A gate check cannot be edited. Record a new one.", frappe.ValidationError)
		rejected.refuse_if_rejected(self.get("piece"))
		self.legacy_id = null_if_blank(self.legacy_id)
		if blank(self.at):
			self.at = now_datetime()
		if blank(self.checked_by):
			self.checked_by = frappe.session.user
		refuse(gate_checks.gate_check_errors(self.as_dict(), importing))

	def after_insert(self):
		lifecycle.fire(lifecycle.on_gate_check_added, self)

	def on_trash(self):
		if not flags.uninstalling():
			frappe.throw("A gate check cannot be deleted.", frappe.ValidationError)
