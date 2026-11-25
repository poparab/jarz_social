"""Controller for Publish Log. Written by code only; tokens are redacted before insert."""

from __future__ import annotations

import re

from frappe.model.document import Document

_TOKEN_JSON = re.compile(
	r'("(?:access_token|token|client_secret|refresh_token|fb_exchange_token)"\s*:\s*")[^"]*(")', re.I
)
_TOKEN_QS = re.compile(r"((?:access_token|client_secret|refresh_token|fb_exchange_token)=)[^&\s]+", re.I)


def redact_tokens(text):
	"""Mask access tokens in a JSON or query-string payload. Safe on None / non-strings."""
	if not text:
		return text
	text = str(text)
	text = _TOKEN_JSON.sub(r"\1[REDACTED]\2", text)
	return _TOKEN_QS.sub(r"\1[REDACTED]", text)


class PublishLog(Document):
	def validate(self):
		if not self.get("legacy_id"):
			self.legacy_id = None  # a unique index ignores NULL, never ""

	def before_insert(self):
		self.request_payload = redact_tokens(self.request_payload)
		self.request_path = redact_tokens(self.request_path)
		self.response = redact_tokens(self.response)
