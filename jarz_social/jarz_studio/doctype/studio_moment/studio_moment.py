"""Controller for Studio Moment (section 3.5).

Moving a Moment never fails because of consistency warnings; moves go through
services/studio/moments.py::move (another group), which recomputes children and posts.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio.common import blank_to_none
from jarz_social.services.studio.settings_checks import check_moment, effective_date, find_cycle


def _parent_of(name):
	return frappe.db.get_value("Studio Moment", name, "parent_moment") if name else None


class StudioMoment(Document):
	def validate(self):
		self.legacy_id = blank_to_none(self.legacy_id)
		self._check_cycle()
		self._set_effective_date()
		if self.kind == "launch":
			self.launch_stage = self.launch_stage or "teasing"
			self.label = self.label or "old"
		errors = check_moment(
			self.kind,
			self.effective_date,
			self.end_date,
			self.flavour,
			self._other_launches(),
			bool(self.archived),
		)
		if errors:
			frappe.throw("<br>".join(errors), frappe.ValidationError)

	def _check_cycle(self):
		if not self.parent_moment:
			return
		if self.parent_moment == self.name:
			frappe.throw("A moment cannot be pinned to itself.", frappe.ValidationError)
		if self.is_new():
			return  # a new row has no children yet, so it cannot be inside a loop
		loop = find_cycle(self.name, lambda n: self.parent_moment if n == self.name else _parent_of(n))
		if loop:
			frappe.throw("Pinned-to loop: " + " -> ".join(loop), frappe.ValidationError)

	def _set_effective_date(self):
		parent_eff = None
		if self.parent_moment:
			parent_eff = frappe.db.get_value("Studio Moment", self.parent_moment, "effective_date")
		offset = self.offset_days if (self.parent_moment and self.offset_days is not None) else None
		self.effective_date = effective_date(self.date, parent_eff, offset)

	def _other_launches(self):
		if self.kind != "launch" or not self.flavour or self.archived:
			return []
		return frappe.get_all(
			"Studio Moment",
			filters={"kind": "launch", "flavour": self.flavour, "archived": 0, "name": ["!=", self.name]},
			pluck="name",
		)
