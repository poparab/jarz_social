"""Controller for Studio Rate Defer (restructure C, decision 3): "I did not rate this one", one row per person per version.

Name is ``{version}::{person_key}`` (the same shape as a Studio Rating), so deferring twice is one row. A deferred version
leaves that person's Rate queue; undoing deletes the row. It never changes the version or its ratings.
"""

from __future__ import annotations

from frappe.model.document import Document


class StudioRateDefer(Document):
	def autoname(self):
		self.name = f"{self.version}::{self.person}"
