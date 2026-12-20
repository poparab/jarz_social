"""Controller for Studio Piece (section 4.2): field-level rules only.

The stage machine (``lifecycle.py``), the machine gate and automatic restaging are a later package.
The one hook point is ``content.stage_write_errors`` (called below); it refuses a stage outside the nine
and a stage typed in from the form or REST. Services set ``frappe.flags.in_studio_service`` and the
importer sets ``flags.importing()``.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import campaigns, flags
from jarz_social.services.studio import content, rejected
from jarz_social.services.studio.common import blank, null_if_blank, refuse

PLANNED_POST_STATUSES = ("Draft", "Checked", "Scheduled")


class StudioPiece(Document):
	def validate(self):
		importing = flags.importing()
		in_service = flags.in_service()
		is_new = self.is_new()
		before = None if is_new else self.get_doc_before_save()

		self.legacy_id = null_if_blank(self.legacy_id)
		if blank(self.stage):
			self.stage = "Idea"

		errors = content.stage_write_errors(
			before.stage if before else None, self.stage, is_new, in_service, importing
		)
		errors += rejected.stage_change_errors(
			before.stage if before else None, self.stage, bool(getattr(frappe.flags, rejected.UNREJECT_FLAG, False)), importing
		)
		errors += content.conflicts_of(self.format, self.use, importing)
		errors += content.level_errors(self.level)
		errors += content.duplicate_flavours(r.flavour for r in self.get("flavours") or [])
		errors += content.parked_errors(self.parked, self.parked_by, self.parked_at)
		errors += content.waiver_errors(
			self.stage, self.legacy_gate_waived, bool(before and before.legacy_gate_waived), importing
		)
		if not blank(self.launch):
			kind, parent = frappe.db.get_value("Studio Moment", self.launch, ["kind", "parent_moment"]) or (None, None)
			errors += content.launch_errors(kind, parent)
		refuse(errors)

		if not importing and not is_new and self._flavours_changed(before):
			refuse(content.flavour_date_problems(*self._flavour_date_inputs()))

	def on_update(self):
		"""A change to a piece is activity in its campaign (and in the one it left)."""
		before = self.get_doc_before_save()
		campaigns.touch(self.get("campaign"), before.get("campaign") if before else None)

	def _flavours_changed(self, before) -> bool:
		now = sorted(r.flavour for r in self.get("flavours") or [])
		then = sorted(r.flavour for r in (before.get("flavours") if before else None) or [])
		return now != then

	def _flavour_date_inputs(self):
		"""Flavours of this piece with their dates, and the piece's planned posts (old flavour_date_problem)."""
		if not self.get("flavours") or not frappe.get_meta("Social Post").has_field("studio_piece"):
			return [], []
		flavours = []
		for r in self.flavours:
			fl = frappe.db.get_value(
				"Studio Flavour", r.flavour, ["status", "available_from", "available_to"], as_dict=True
			) or {}
			flavours.append(
				{
					"flavour": r.flavour,
					"status": fl.get("status"),
					"available_from": fl.get("available_from"),
					"available_to": fl.get("available_to"),
					"launch_moments": frappe.get_all(
						"Studio Moment", filters={"kind": "launch", "flavour": r.flavour}, pluck="name"
					),
				}
			)
		posts = [
			{"name": p.name, "date": p.slot_time, "moment": p.moment}
			for p in frappe.get_all(
				"Social Post",
				filters={"studio_piece": self.name, "status": ["in", list(PLANNED_POST_STATUSES)]},
				fields=["name", "slot_time", "moment"],
			)
			if p.slot_time
		]
		return flavours, posts
