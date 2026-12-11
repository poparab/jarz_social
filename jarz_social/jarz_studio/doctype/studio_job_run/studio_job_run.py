"""Studio Job Run: the log of one data job's preview or apply (services/studio/data_jobs_api.py writes it).

Read-only in Desk: nobody creates or edits a run by hand, the jobs API writes it.
"""

from __future__ import annotations

from frappe.model.document import Document


class StudioJobRun(Document):
	pass
