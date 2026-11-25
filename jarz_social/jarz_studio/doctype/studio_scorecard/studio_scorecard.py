"""Studio Scorecard: the weekly numbers and the Sunday review notes (DATA_MODEL 9.3).

One per week, named SC-{week_start}. The system fills the numbers; a person adds lines and
fills the review. Rules live in services/studio/scorecard.py.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime

from jarz_social.services.studio import scorecard
from jarz_social.services.studio.actor import person_for_user


class StudioScorecard(Document):
	def validate(self):
		err = scorecard.check_week(self.week_start)
		if err:
			frappe.throw(err, frappe.ValidationError)
		self.week_end = scorecard.week_end_for(self.week_start)

		roles = frappe.get_roles()
		before = self.get_doc_before_save()
		errors = self._person_edit_errors(before, roles)
		errors += scorecard.check_review({"status": self.status, "reviewed_by": self.reviewed_by})
		actor_err = scorecard.check_review_actor(before.status if before else None, self.status, roles)
		if actor_err:
			errors.append(actor_err)
		if errors:
			frappe.throw("<br>".join(dict.fromkeys(errors)), frappe.ValidationError)

		self._stamp_lines()
		if self.status == "Reviewed" and not self.reviewed_at:
			self.reviewed_at = now_datetime()

	def _person_edit_errors(self, before, roles) -> list[str]:
		if before is None:
			changed = {
				f for f in scorecard.SYSTEM_FIELDS if f != "week_end" and self.get(f) not in (None, "", 0)
			}
		else:
			changed = {
				f
				for f in scorecard.SYSTEM_FIELDS + scorecard.PERSON_FIELDS
				if f not in ("week_end", "lines") and self.has_value_changed(f)
			}
			if self._lines_changed(before):
				changed.add("lines")
		bad = scorecard.disallowed_changes(changed, roles)
		errors = []
		if bad:
			system = [f for f in bad if f in scorecard.SYSTEM_FIELDS]
			if system:
				errors.append(
					"These numbers are filled by the system; add a line instead: " + ", ".join(system)
				)
			rest = [f for f in bad if f not in scorecard.SYSTEM_FIELDS]
			if rest:
				errors.append("Not permitted to edit: " + ", ".join(rest))
		errors += scorecard.line_violations(
			[r.as_dict() for r in (before.get("lines") if before else []) or []],
			[r.as_dict() for r in self.get("lines") or []],
			roles,
		)
		return errors

	def _lines_changed(self, before) -> bool:
		def sig(rows):
			return [(r.label, r.value, r.source, r.added_by) for r in rows or []]

		return sig(before.get("lines")) != sig(self.get("lines"))

	def _stamp_lines(self):
		"""A line added by hand is stamped with who and when; a blank source means person."""
		me = None
		for row in self.get("lines") or []:
			if not row.source:
				row.source = "person"
			if row.source == "person" and not row.at:
				me = me or person_for_user(frappe.session.user)
				row.added_by = row.added_by or me
				row.at = now_datetime()
