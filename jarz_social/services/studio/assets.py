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


# The logins Claude works through: the studio-bot API user (role Studio Service) and the marketing login
# (marketing-claude, role Studio Creator). A login counts by its name (the part before any @) or by the Service role.
BOT_LOGINS = ("studio-bot", "marketing-claude")
BOT_ROLES = ("Studio Service",)
# Kinds a finished static or carousel used to be filed under. A bot may file them only as raw material (tag raw).
FINISHED_KINDS = ("Photo", "Template", "Old creative")
RAW_TAG = "raw"
FINISHED_MESSAGE = (
	"A finished static or carousel goes in as a piece version (pieces.add then versions.add), not as a Library file. "
	"For a raw photo, add the tag raw."
)


def is_bot(user: str | None, roles=()) -> bool:
	"""True for the Claude/bot logins (by name, or by the Studio Service role); people using the app are not."""
	name = str(user or "").strip().lower()
	if name == "administrator":
		# Administrator holds every role, Studio Service included; it is the admin and importer account, not a bot.
		return False
	if name.split("@")[0] in BOT_LOGINS or name in BOT_LOGINS:
		return True
	return bool(set(roles or ()).intersection(BOT_ROLES))


def has_raw_tag(tags) -> bool:
	"""``tags`` is the stored text (one tag per line) or a list."""
	parts = tags if isinstance(tags, (list, tuple)) else str(tags or "").replace(",", chr(10)).splitlines()
	return any(str(t).strip().lower() == RAW_TAG for t in parts)


# Kinds that are a finished creative for every login (API_CONTRACT 1.13): a Photo not tagged raw, and an Old creative.
# The Library holds raw material (Clip, Kitchen shot, Customer content, Story photo, Story frame) and story Templates only.
PERSON_FINISHED_KINDS = ("Photo", "Old creative")
ALWAYS_FINISHED = ("Old creative",)  # the raw tag never excuses it


def is_finished(kind, tags=None) -> bool:
	"""True for a finished creative: an Old creative, or a Photo that is not tagged raw."""
	return kind in ALWAYS_FINISHED or (kind == "Photo" and not has_raw_tag(tags))


def can_file_finished(user: str | None, roles=()) -> bool:
	"""Only the founder files a finished creative straight into the Library (a bot never does, whatever roles it holds)."""
	return not is_bot(user, roles) and bool(set(roles or ()).intersection(("Studio Founder", "System Manager")))


def finished_errors(doc: Mapping[str, Any], user: str | None, roles=(), via_version: bool = False) -> list[str]:
	"""A finished creative (a Photo not tagged raw, an Old creative) is created only through ``versions.add`` (as a
	version's media) or by the founder: every other login, the bot included, is refused. The bot's older rule stays:
	it may not file a Template either unless the asset is tagged raw. Checked when the asset is created."""
	if via_version or can_file_finished(user, roles):
		return []
	kind = doc.get("kind")
	if is_finished(kind, doc.get("tags")):
		return [FINISHED_MESSAGE]
	if kind in FINISHED_KINDS and is_bot(user, roles) and not has_raw_tag(doc.get("tags")):
		return [FINISHED_MESSAGE]
	return []


def bot_finished_errors(doc: Mapping[str, Any], user: str | None, roles=()) -> list[str]:
	"""Kept for older callers: the same rule as ``finished_errors`` (it now applies to every login but the founder)."""
	return finished_errors(doc, user, roles)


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
