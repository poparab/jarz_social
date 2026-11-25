"""Studio Gate Check record rules (section 4.8). The gate itself (``gate.py``) is a later package."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Mapping

from jarz_social.services.studio.common import blank

ATTEST_KEYS = ("voice_en", "voice_ar", "facts", "type")
KINDS = ("attest", "run")
_HEX12 = re.compile(r"^[0-9a-f]{12}$")


def caption_hash(caption: str | None) -> str:
	"""12 hex chars of sha1 of the whitespace-normalised caption (``cap_hash``)."""
	norm = " ".join((caption or "").split())
	return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]


def gate_check_errors(doc: Mapping[str, Any], importing: bool = False) -> list[str]:
	out: list[str] = []
	kind, key = doc.get("kind"), doc.get("check_key")
	if kind not in KINDS:
		out.append("A gate check is an attestation or a run.")
	if kind == "attest" and key not in ATTEST_KEYS:
		out.append("An attestation is one of voice_en, voice_ar, facts or type.")
	if kind == "run" and key != "all":
		out.append("A run covers all checks: use the check key all.")
	if not doc.get("ok") and blank(doc.get("detail")) and not importing:  # a required note
		out.append("A failing check needs detail.")
	if not blank(doc.get("caption_hash")) and not _HEX12.match(str(doc.get("caption_hash"))):
		out.append("The caption hash is 12 hex characters.")
	return out
