"""Studio Signal: a warning or stop sign written by a server job (DATA_MODEL 9.6).

The name is {signal_date}:{section}:{src}:{signal_key}; services.studio.signals.upsert updates a row
with the same name instead of inserting a duplicate.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import reports, signals


class StudioSignal(Document):
	def before_naming(self):
		# The name is built from these four, so normalise them before the naming rule runs.
		for k in ("section", "src", "signal_key"):
			self.set(k, signals.clean(self.get(k)))

	def validate(self):
		errors = signals.evaluate(self.as_dict())
		err = reports.check_json(self.ids_json, "Related ids")
		if err:
			errors.append(err)
		if errors:
			frappe.throw("<br>".join(errors), frappe.ValidationError)
