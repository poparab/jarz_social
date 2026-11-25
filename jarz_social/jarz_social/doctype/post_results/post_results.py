"""Controller for Post Results."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, nowdate

from jarz_social.services.studio import flags, lifecycle
from jarz_social.services.studio import results_rules


class PostResults(Document):
	def validate(self):
		if not self.get("legacy_id"):
			self.legacy_id = None  # a unique index ignores NULL, never ""
		self._validate_72h()

	def after_insert(self):
		if self.get("age_bucket") == "72h":
			lifecycle.fire(lifecycle.on_read_filed, self.social_post)

	def _validate_72h(self):
		"""DATA_MODEL 5.3. Only a 72h read is checked; the 24h / 3d / 7d / manual rows the insights
		job writes are never touched. Migrated (legacy) rows and the importer skip the date rules."""
		if self.get("age_bucket") != "72h":
			return
		if self.get("source") == "legacy" or flags.importing():
			return
		post = frappe.db.get_value("Social Post", self.social_post, ["status", "slot_time"], as_dict=True) or {}
		others = frappe.db.count(
			"Post Results", {"social_post": self.social_post, "age_bucket": "72h", "name": ["!=", self.name or ""]}
		)
		errors = results_rules.results_72h_errors(
			age_bucket="72h",
			post_status=post.get("status"),
			hold3_pct=self.get("hold3_pct"),
			slot_date=getdate(post["slot_time"]) if post.get("slot_time") else None,
			today=getdate(nowdate()),
			other_72h_rows=others,
		)
		if errors:
			frappe.throw("<br>".join(_(e) for e in errors), title=_("Cannot file this read"))
