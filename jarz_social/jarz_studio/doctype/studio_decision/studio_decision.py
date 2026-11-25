"""Studio Decision: a question for the founder with 2 to 4 options (DATA_MODEL 9.1).

Rules live in services/studio/decisions.py; this controller only gathers the inputs, throws the
refusals and stamps who answered and when. The service role can create and withdraw a decision
but never answer one; the picked fields are permlevel 1 and checked again here.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime

from jarz_social.services.studio import decisions, flags
from jarz_social.services.studio.actor import person_for_user


class StudioDecision(Document):
	def before_naming(self):
		self.dedupe_key = decisions.normalise_key(self.dedupe_key)

	def validate(self):
		self.dedupe_key = decisions.normalise_key(self.dedupe_key)
		self.legacy_id = self.get("legacy_id") or None  # a unique index ignores NULL, never ""
		if flags.importing():
			# an imported decision is kept as the page stored it (some have no options; the answer has no person id)
			if not self.waiting_since:
				self.waiting_since = now_datetime()
			return
		errors = decisions.check_options(self.get("options"))
		before = self.get_doc_before_save()
		old = decisions.snapshot(before) if before else None
		roles = frappe.get_roles()
		errors += decisions.evaluate(old, decisions.snapshot(self), roles, len(self.get("options") or []))
		if errors:
			frappe.throw("<br>".join(dict.fromkeys(errors)), frappe.ValidationError)

		if not decisions.has_keep_option(self.get("options")):
			frappe.msgprint(
				"Hint: one option should be 'keep what we have'.", indicator="orange", alert=True
			)
		if not self.waiting_since:
			self.waiting_since = now_datetime()
		self._stamp_answer(before)

	def _stamp_answer(self, before):
		"""Record who answered and when, on the first answer and on every change of the pick."""
		if self.status != "Answered":
			return
		repick = before is None or before.status != "Answered" or before.picked_idx != self.picked_idx
		if repick:
			self.answered_by = person_for_user(frappe.session.user)
			self.answered_at = now_datetime()
