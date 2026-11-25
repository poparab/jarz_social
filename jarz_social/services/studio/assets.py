"""Studio Asset rules (section 4.10): the consent record of customer content and where it may be placed.

``mark_used`` (status Used, used_count) is a later package.
"""

from __future__ import annotations

from typing import Any, Mapping

from jarz_social.services.studio.common import blank

CUSTOMER = "Customer content"
CONSENT_STATUSES = ("Not needed", "Asked", "Given", "Refused")
CONSENT_SCOPES = ("Organic only", "Organic and paid")
CONSENT_FIELDS = (
	"consent_status", "consent_who", "consent_date", "consent_scope", "consent_proof", "consent_by",
)
# Only these kinds can sit in a Studio Version Frame (4.10 validations).
FRAME_KINDS = ("Story frame", "Story photo", "Clip", "Photo", "Kitchen shot")


def consent_errors(doc: Mapping[str, Any]) -> list[str]:
	"""Customer content needs a consent status; Given needs who, date, scope and proof."""
	out: list[str] = []
	status = doc.get("consent_status")
	if (status or "") not in ("",) + CONSENT_STATUSES:
		out.append(f"{status} is not a consent status.")
	if doc.get("kind") == CUSTOMER and blank(status):
		out.append("Customer content needs a consent status (Not needed, Asked, Given or Refused).")
	if status == "Given":
		missing = [
			label
			for field, label in (
				("consent_who", "who gave consent"),
				("consent_date", "the consent date"),
				("consent_scope", "what it was given for"),
				("consent_proof", "the proof"),
			)
			if blank(doc.get(field))
		]
		if missing:
			out.append("Consent is Given, so it needs " + ", ".join(missing) + ".")
	if not blank(doc.get("consent_scope")) and doc.get("consent_scope") not in CONSENT_SCOPES:
		out.append("Consent is for Organic only or Organic and paid.")
	return out


def consent_change_errors(before: Mapping[str, Any], after: Mapping[str, Any], can_write_consent: bool) -> list[str]:
	"""[L1]: the Studio Service role cannot write consent fields. Frappe's permlevel already blocks the
	REST route; this is the same check in the controller for code paths that skip it."""
	if can_write_consent:
		return []
	for f in CONSENT_FIELDS:
		b, a = before.get(f), after.get(f)
		if (None if blank(b) else b) != (None if blank(a) else a):
			return ["Only people on the team (not the bot) can record consent."]
	return []


def placement_errors(
	asset: Mapping[str, Any], *, in_frame: bool, piece_use: str | None, importing: bool = False
) -> list[str]:
	"""Whether this asset may sit in a Version's files or in a Version Frame.

	- Customer content: refused unless consent is Given; refused in a version whose piece ``use`` contains
	  paid unless the scope is Organic and paid.
	- A frame takes only the kinds in FRAME_KINDS.
	"""
	out: list[str] = []
	title = asset.get("title") or asset.get("name") or "This asset"
	if in_frame and asset.get("kind") not in FRAME_KINDS and not importing:  # where a file may go: not asked of history
		out.append(
			f"{title} is a {asset.get('kind')}: only " + ", ".join(FRAME_KINDS) + " can sit in a story frame."
		)
	if asset.get("kind") == CUSTOMER:
		if asset.get("consent_status") != "Given":
			out.append(f"{title} is customer content without given consent, so it cannot be used.")
		elif "paid" in (piece_use or "").lower() and asset.get("consent_scope") != "Organic and paid":
			out.append(f"{title} has consent for organic use only, so it cannot go in a piece used for paid.")
	return out
