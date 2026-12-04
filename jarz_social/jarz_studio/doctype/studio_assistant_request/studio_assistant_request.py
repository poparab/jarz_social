"""Studio Assistant Request: one thing a person said, typed or photographed to the Studio assistant, and what became of it.

The assistant never posts anything by itself: an action request is a Draft until the person confirms it, and the confirm
calls the existing Studio endpoint as that person. Rows are read through ``api/studio/assistant`` (own rows only);
the DocType itself is for System Manager. Logic lives in ``services/studio_assistant``.
"""

from __future__ import annotations

from frappe.model.document import Document


class StudioAssistantRequest(Document):
	pass
