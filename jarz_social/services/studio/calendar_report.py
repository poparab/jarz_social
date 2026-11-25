"""``calendar.checks``: every consistency problem of the calendar (API_CONTRACT 3.7, DATA_MODEL 11)."""

from __future__ import annotations

from jarz_social.services.studio import calendar_facts
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.timefmt import now_iso
from jarz_social.services.studio.wire import post as post_wire

DEFAULT_DAYS, MAX_DAYS = 60, 365


def checks(days=None) -> dict:
	"""``Checks``: the rows of ``calendar_checks.run_checks`` for [today - 3, today + days]."""
	if days in (None, ""):
		n = DEFAULT_DAYS
	else:
		try:
			n = int(days)
		except (TypeError, ValueError):
			raise StudioValidationError("days must be a number from 1 to 365.", field="days") from None
		if not 1 <= n <= MAX_DAYS:
			raise StudioValidationError("days must be a number from 1 to 365.", field="days")
	return post_wire.checks(now_iso(), calendar_facts.run(n))
