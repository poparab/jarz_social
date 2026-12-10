"""Controller for Studio Verdict (section 4.7): insert-only. Only ``stale`` ever changes (0 to 1)."""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import flags, lifecycle, rejected
from jarz_social.services.studio import verdicts
from jarz_social.services.studio.common import null_if_blank, refuse


class StudioVerdict(Document):
	def validate(self):
		importing = flags.importing()
		self.legacy_id = null_if_blank(self.legacy_id)
		if self.is_new():
			rejected.refuse_if_rejected(self.piece)
			piece_of_version = (
				frappe.db.get_value("Studio Version", self.version, "piece") if self.version else None
			)
			refuse(verdicts.verdict_errors(self._flat(self), piece_of_version, importing))
		elif not importing:
			before = self.get_doc_before_save()
			if before:
				refuse(verdicts.change_errors(self._flat(before), self._flat(self)))

	@staticmethod
	def _flat(doc) -> dict:
		d = {k: v for k, v in doc.as_dict().items() if not isinstance(v, (list, tuple))}
		d["fixes"] = tuple((r.get("fix") or "") for r in doc.get("fixes") or [])
		return d

	def on_update(self):
		self._refresh_piece()

	def after_insert(self):
		lifecycle.fire(lifecycle.on_verdict_added, self)

	def _refresh_piece(self):
		"""Studio Piece.verdict_* = the newest verdict (judged_on desc, then creation).
		``derive.py`` (later) may take this over."""
		rows = frappe.get_all(
			"Studio Verdict",
			filters={"piece": self.piece},
			fields=["name", "verdict", "phase", "stale", "judged_on", "creation"],
		)
		top = verdicts.latest(rows)
		if top:
			frappe.db.set_value(
				"Studio Piece",
				self.piece,
				{
					"verdict_label": top.get("verdict") or "",
					"verdict_phase": top.get("phase") or "",
					"verdict_stale": 1 if top.get("stale") else 0,
				},
				update_modified=False,
			)

	def on_trash(self):
		if not flags.uninstalling():
			frappe.throw("A verdict is never deleted.", frappe.ValidationError)
