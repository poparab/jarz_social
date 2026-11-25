"""Claim (API_CONTRACT 2.13). DB: Studio Claim (``claim_id`` is the wire ``id``)."""

from __future__ import annotations

from jarz_social.services.studio.wire._fmt import iso_dt, text_or_none

# Studio Claim columns the settings.claims endpoint reads.
FIELDS = ["name", "claim_id", "text_en", "text_ar", "status", "registry_ref", "synced_at", "modified"]


def claim(row) -> dict:
	return {
		"id": row.get("claim_id") or row.get("name"),
		"text_en": row.get("text_en") or "",
		"text_ar": text_or_none(row.get("text_ar")),
		"status": row.get("status"),
		"registry_ref": text_or_none(row.get("registry_ref")),
		"synced_at": iso_dt(row.get("synced_at")),
	}
