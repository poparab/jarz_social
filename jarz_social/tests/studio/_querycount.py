"""Count the database reads of one call on the stub (``FakeSite``): ``frappe.get_all`` / ``get_list`` /
``get_doc`` / ``db.get_value`` / ``db.count`` / ``db.exists``. The ``today.get`` test counted the same way, plus
documents, so a per-row ``get_doc`` cannot hide.

    with QueryCounter() as q:
        api.get()
    q.n            # total
    q.sites()      # Counter of "file:line function" of the services call site, for profiling
"""

from __future__ import annotations

import traceback
from collections import Counter
from contextlib import ExitStack
from unittest import mock

import frappe


class QueryCounter:
	def __init__(self, record_sites: bool = False):
		self.n = 0
		self.by_doctype: Counter = Counter()
		self.record_sites = record_sites
		self._sites: Counter = Counter()
		self._stack = ExitStack()

	def __enter__(self):
		def wrap(obj, name, kind):
			real = getattr(obj, name)

			def inner(*a, **k):
				self.n += 1
				doctype = a[0] if a and isinstance(a[0], str) else k.get("doctype")
				self.by_doctype[f"{kind} {doctype}"] += 1
				if self.record_sites:
					frames = [f for f in traceback.extract_stack()[:-1] if "services" in f.filename.replace("\\", "/") or "/api/studio/" in f.filename.replace("\\", "/")]
					f = frames[-1] if frames else None
					self._sites[f"{kind} {doctype} @ {f.filename.split('studio')[-1]}:{f.lineno} {f.name}" if f else kind] += 1
				return real(*a, **k)

			self._stack.enter_context(mock.patch.object(obj, name, inner))

		wrap(frappe, "get_all", "get_all")
		wrap(frappe, "get_list", "get_all")
		wrap(frappe, "get_doc", "get_doc")
		wrap(frappe.db, "get_value", "get_value")
		wrap(frappe.db, "count", "count")
		wrap(frappe.db, "exists", "exists")
		return self

	def __exit__(self, *exc):
		self._stack.close()

	def sites(self) -> Counter:
		return self._sites
