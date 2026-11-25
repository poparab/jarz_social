"""Studio Import Mark: what the importer left on a row, so a later prune can tell "untouched since the import" from
"edited by a person". Written only by ``migrate/marks.py``; nothing reads it but the importer's prune and verify."""

from __future__ import annotations

from frappe.model.document import Document


class StudioImportMark(Document):
	pass
