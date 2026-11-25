"""Controller for Social Banned Word (child of Social Account Settings).

Note: Frappe does not call a child row's ``validate`` when the parent saves, so the pattern checks
below also exist as ``results_rules.banned_word_errors`` for the code that reads this table.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document

from jarz_social.services.studio import results_rules


class SocialBannedWord(Document):
	def validate(self):
		errors = results_rules.banned_word_errors(
			self.kind, self.word, self.get("exempt_pattern"), self.get("needs_pattern")
		)
		if errors:
			frappe.throw("<br>".join(_(e) for e in errors), title=_("Banned word row"))
