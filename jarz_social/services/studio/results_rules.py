"""Pure rules for Post Results 72h reads and Social Banned Word patterns (DATA_MODEL 5.3, 5.5)."""

from __future__ import annotations

import re
from datetime import date, timedelta

READ_72H_DEFAULT_OFFSET_DAYS = 3
BANNED_KINDS = ("Banned", "HOLD claim", "Offer pattern")


def read_opens_on(slot_date: date, offset_days: int = READ_72H_DEFAULT_OFFSET_DAYS) -> date:
	"""The 72h read opens at the slot date + the rule read_72h_offset (3 days)."""
	return slot_date + timedelta(days=int(offset_days))


def results_72h_errors(
	*,
	age_bucket,
	post_status,
	hold3_pct,
	slot_date,
	today,
	other_72h_rows: int,
	offset_days=READ_72H_DEFAULT_OFFSET_DAYS,
) -> list[str]:
	"""Rules for a ``72h`` read; any other bucket is never checked."""
	if age_bucket != "72h":
		return []
	errors = []
	if post_status != "Published":
		errors.append("A 72-hour read can only be filed for a published post.")
	if hold3_pct in (None, ""):
		errors.append("The 3-second hold is required for a 72-hour read.")
	else:
		try:
			if not 0 <= float(hold3_pct) <= 100:
				errors.append("The 3-second hold must be between 0 and 100.")
		except (TypeError, ValueError):
			errors.append("The 3-second hold must be a number.")
	if slot_date and today and today < read_opens_on(slot_date, offset_days):
		errors.append(f"The 72-hour read opens on {read_opens_on(slot_date, offset_days).isoformat()}.")
	if other_72h_rows:
		errors.append("This post already has a 72-hour read.")
	return errors


def regex_error(pattern) -> str | None:
	"""None when the pattern is empty or compiles."""
	if not (pattern or "").strip():
		return None
	try:
		re.compile(pattern, re.I)
	except re.error as exc:
		return f"Not a valid pattern ({exc})."
	return None


def banned_word_errors(kind, word, exempt_pattern=None, needs_pattern=None) -> list[str]:
	"""Row checks for Social Banned Word. An Offer pattern holds a regex in ``word``."""
	errors = []
	if kind == "Offer pattern":
		err = regex_error(word)
		if err:
			errors.append(f"Word: {err}")
	for label, value in (("Exempt pattern", exempt_pattern), ("Needs pattern", needs_pattern)):
		err = regex_error(value)
		if err:
			errors.append(f"{label}: {err}")
	return errors
