"""The ``base_modified`` check shared by the write endpoints (API_CONTRACT 1.4)."""

from __future__ import annotations

from jarz_social.services.studio.errors import StudioStaleError
from jarz_social.services.studio.timefmt import parse_dt


def check_stale(row_modified, base_modified, fresh) -> None:
	"""``StudioStaleError`` (carrying ``fresh()``, the current wire object) when the stored copy is newer than the one edited."""
	if base_modified is None or row_modified is None:
		return
	if parse_dt(row_modified).replace(microsecond=0) > parse_dt(base_modified).replace(microsecond=0):
		raise StudioStaleError(fresh())
