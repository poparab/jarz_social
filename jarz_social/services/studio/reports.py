"""Studio Report rules (DATA_MODEL 9.2): the index entry for a page Claude produced."""

from __future__ import annotations

import json
from urllib.parse import urlparse

KINDS = (
	"Ads read",
	"Plan",
	"Study",
	"Retro",
	"Competitor daily",
	"Reference intake",
	"Weekly working-now",
	"Sunday review",
	"Other",
)


def check_url(url) -> str | None:
	"""Empty is fine; otherwise it must be an https link with a host."""
	url = str(url or "").strip()
	if not url:
		return None
	parts = urlparse(url)
	if parts.scheme != "https" or not parts.netloc:
		return "The report link must be an https address."
	return None


def check_json(text, label: str = "Data") -> str | None:
	"""Empty is fine; otherwise it must parse as JSON."""
	if text is None or not str(text).strip():
		return None
	try:
		json.loads(text if isinstance(text, (str, bytes)) else json.dumps(text))
	except ValueError:
		return f"{label} is not valid JSON."
	return None


def evaluate(values: dict) -> list[str]:
	errors = []
	if not values.get("report_date"):
		errors.append("A report needs a date.")
	if values.get("report_kind") not in KINDS:
		errors.append("Pick a report kind from the list.")
	for err in (check_url(values.get("url")), check_json(values.get("data_json"))):
		if err:
			errors.append(err)
	return errors
