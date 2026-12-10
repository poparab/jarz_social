"""Studio Ad: the plan side of an ad (DATA_MODEL 8.2). Numbers are never stored here."""

from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime, nowdate

from jarz_social.services.studio import flags
from jarz_social.services.studio import paid, rejected
from jarz_social.services.studio.common import refuse


class StudioAd(Document):
	def validate(self):
		before = self.get_doc_before_save()
		if self.piece and (before is None or before.state != self.state) and self.state != "Off":
			rejected.refuse_if_rejected(self.piece)  # no ad queue entry for a rejected piece (it may still be switched Off)
		if self.version and self.piece:
			paid.validate_version_belongs(self.piece, frappe.db.get_value("Studio Version", self.version, "piece"))
		self._one_ad_per_social_ad()
		refuse(paid.queue_errors(self.state, self.version, self.round))
		refuse(paid.one_active_ad_errors(self.state, self.version, self._other_states()))
		launch = frappe.db.get_value("Studio Round", self.round, "launch_date") if self.round else None
		updates = paid.state_change(
			before.state if before else None,
			self.state,
			self.round,
			launch,
			self.cbo_on,
			nowdate(),
			now_datetime(),
			self.queue_rank,
			flags.importing(),
		)
		for k, v in updates.items():
			self.set(k, v)

	def _other_states(self):
		if not self.version:
			return []
		rows = frappe.get_all(
			"Studio Ad", filters={"version": self.version, "name": ["!=", self.name or ""]}, pluck="state"
		)
		return rows or []

	def _one_ad_per_social_ad(self):
		if not self.social_ad:
			return
		other = frappe.db.exists("Studio Ad", {"social_ad": self.social_ad, "name": ["!=", self.name]})
		if other:
			frappe.throw(f"Synced ad {self.social_ad} is already linked to {other}.")
