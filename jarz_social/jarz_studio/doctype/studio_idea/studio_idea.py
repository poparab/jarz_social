"""Controller for Studio Idea (section 4.1): a proposed piece; disposable.

Rules live in ``services.studio.content`` (pure). Keeping an idea (creating the piece) is
``services/studio/ideas.py::keep``, a later package; it sets ``frappe.flags.in_studio_service``.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime

from jarz_social.services.studio import flags
from jarz_social.services.studio import content
from jarz_social.services.studio.common import refuse


class StudioIdea(Document):
	def validate(self):
		before = None if self.is_new() else self.get_doc_before_save()
		in_service = flags.in_service()
		refuse(content.idea_errors(self._snapshot(before) if before else None, self._snapshot(self), in_service))
		if (self.status or "Open") != "Open" and not self.decided_at:
			self.decided_at = now_datetime()

	@staticmethod
	def _snapshot(doc) -> dict:
		keys = (
			"title", "title_ar", "hook", "format", "angle", "source", "source_reference", "raised_by",
			"status", "drop_reason", "kept_piece",
		)
		snap = {k: doc.get(k) for k in keys}
		snap["flavours"] = ",".join(sorted(r.get("flavour") or "" for r in doc.get("flavours") or []))
		return snap
