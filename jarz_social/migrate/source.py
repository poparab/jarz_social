"""Reads the SQLite export (one ``<table>.jsonl`` per table plus the posting ledgers) into plain dicts.

Pure (no frappe). The export is private data: this module only reads it, never copies rows anywhere.
A JSON-body column (``items.body``, ``ref.body`` ...) stays text in the row; transforms parse it with
``common.jload`` so a damaged body is a problem entry, not an exception.
"""

from __future__ import annotations

import json
import os
from typing import Any

LEDGER_FILES = ("posted.json", "feed_posted.json", "story_posted.json", "tt_posted.json")


class Export:
	def __init__(self, export_dir: str):
		self.dir = export_dir
		self._cache: dict[str, list[dict]] = {}
		self._ledgers: dict[str, dict] | None = None
		self.errors: list[str] = []  # unreadable lines / files (never fatal)

	def rows(self, table: str) -> list[dict]:
		"""All rows of a table (empty when the file is missing)."""
		if table not in self._cache:
			path = os.path.join(self.dir, table + ".jsonl")
			out: list[dict] = []
			if os.path.exists(path):
				with open(path, encoding="utf-8") as fh:
					for n, line in enumerate(fh, 1):
						line = line.strip()
						if not line:
							continue
						try:
							out.append(json.loads(line))
						except ValueError:
							self.errors.append(f"{table}.jsonl line {n}: not JSON")
			self._cache[table] = out
		return self._cache[table]

	def ledgers(self) -> dict[str, dict]:
		"""``{file name: {post id: entry}}`` for the four posting ledgers present in ``ledgers/``."""
		if self._ledgers is None:
			self._ledgers = {}
			for name in LEDGER_FILES:
				path = os.path.join(self.dir, "ledgers", name)
				if not os.path.exists(path):
					continue
				try:
					with open(path, encoding="utf-8") as fh:
						data = json.load(fh)
				except ValueError:
					self.errors.append(f"ledgers/{name}: not JSON")
					continue
				self._ledgers[name] = data if isinstance(data, dict) else {}
		return self._ledgers

	def table_names(self) -> list[str]:
		return sorted(f[:-6] for f in os.listdir(self.dir) if f.endswith(".jsonl"))


def source_counts(src: Export) -> dict[str, int]:
	return {t: len(src.rows(t)) for t in src.table_names()}


def as_rows(v: Any) -> list[dict]:
	return [r for r in v if isinstance(r, dict)] if isinstance(v, list) else []
