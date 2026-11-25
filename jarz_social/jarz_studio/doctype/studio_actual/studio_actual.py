"""Controller for Studio Actual: what really went out on Instagram, Facebook or TikTok (DATA_MODEL 5.7).

Named ``{platform}:{ext_id}``. Matching to a planned post is done by ``services/studio/drift.py``
(a later package); the rules it relies on are pure functions in ``services/studio/actual_rules.py``.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document

from jarz_social.services.studio import flags
from jarz_social.services.studio import actual_rules


class StudioActual(Document):
	def autoname(self):
		self.name = actual_rules.actual_name(self.platform, self.ext_id)

	def validate(self):
		if not (self.match or "") and self.post:
			# a post linked by hand in the desk, with no match type chosen
			self.match = "hand"
		errors = actual_rules.match_errors(self.match or "", self.post)
		if errors:
			frappe.throw("<br>".join(_(e) for e in errors), title=_("Cannot link this post"))

	def on_update(self):
		"""Linking an actual marks a still-planned post Published (posted_how = matched)."""
		if not self.post or self.match not in ("auto", "hand") or flags.importing():
			return
		post = frappe.db.get_value(
			"Social Post", self.post, ["status", "studio_channel", "post_to_tiktok"], as_dict=True
		)
		if not post:
			return
		channel = post.get("studio_channel") or ("TikTok" if post.get("post_to_tiktok") else None)
		effect = actual_rules.link_effect(post.get("status"), channel, self.platform)
		if effect == "warn":
			frappe.msgprint(
				_("This TikTok video is linked to a post that is not on the TikTok channel."),
				alert=True,
				indicator="orange",
			)
		elif effect == "publish":
			# Same write style as services.publisher: both status fields, no controller run.
			frappe.db.set_value(
				"Social Post",
				self.post,
				{
					"status": "Published",
					"workflow_state": "Published",
					"published_at": self.posted_at,
					"posted_by": self.platform,
					"posted_how": "matched",
				},
				update_modified=True,
			)
