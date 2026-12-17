"""Pure validation rules for the Studio settings group (Person, Flavour, Moment, Claim).

No frappe import: the controllers fetch the facts and call these, so they test without a bench.
Each ``check_*`` returns a list of plain-words refusals (empty = fine).
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

from jarz_social.services.studio.common import to_date

SLUG_RE = re.compile(r"^[a-z0-9-]+$")

# Section 3.1: the Frappe roles each studio_role drives.
ROLE_MAP = {
	"Founder": ("Studio Founder", "Social Approver"),
	"Marketing Lead": ("Studio Marketing Lead", "Social Editor"),
	"Creator": ("Studio Creator",),
	"Story Lead": ("Studio Story Lead",),
	"Moderator": ("Studio Moderator",),
}
FLAVOUR_STATUSES = ("live", "paused", "seasonal", "coming")
MOMENT_KINDS = ("launch", "hero_window", "budget_step")
CLAIM_STATUSES = ("APPROVED", "HOLD", "RETIRED")


# ---- Studio Person ---------------------------------------------------------------------------


def check_person_key(new_key, old_key=None) -> list[str]:
	out = []
	if not new_key or not SLUG_RE.match(str(new_key)):
		out.append("Key must be lower-case letters, digits and dashes only (for example abdelrahman).")
	if old_key and new_key != old_key:
		out.append("Key cannot change after the first save.")
	return out


def _also_lead_role(studio_role, also_lead) -> str | None:
	"""``"Marketing Lead"`` when a person with ``studio_role`` also holds it on top (``also_lead``); else None. A
	Founder or Marketing Lead already has it."""
	return "Marketing Lead" if also_lead and studio_role in ROLE_MAP and studio_role not in ("Founder", "Marketing Lead") else None


def role_changes(studio_role, current_roles, also_lead=False) -> tuple[list[str], list[str]]:
	"""(to_add, to_remove) Frappe roles for a user whose person has ``studio_role``.

	Every ``Studio *`` role the role map does not name is removed; the Social roles are only added. ``also_lead``
	(the person's "Also Marketing Lead" check) keeps the Marketing Lead roles on top of the person's own role.
	"""
	want = set(ROLE_MAP.get(studio_role, ()))
	extra = _also_lead_role(studio_role, also_lead)
	if extra:
		want |= set(ROLE_MAP[extra])
	have = set(current_roles or ())
	studio_have = {r for r in have if r.startswith("Studio ")}
	return sorted(want - have), sorted(studio_have - want)


def studio_profile_name(studio_role) -> str | None:
	"""The Role Profile that carries a Studio role for a login whose roles come from role profiles."""
	return f"Studio {studio_role}" if studio_role in ROLE_MAP else None


STUDIO_PROFILES = frozenset(studio_profile_name(r) for r in ROLE_MAP)


def profile_changes(studio_role, current_profiles, also_lead=False) -> tuple[list[str], list[str]]:
	"""(to_add, to_remove) Role Profiles for a login that has role profiles and whose person has ``studio_role``.

	Frappe rebuilds such a login's roles from its profiles on every save, so a role added straight to it is wiped
	(8 Dec 2026: a login on the "Jarz POS Manager" profile never kept its Studio role). The Studio role rides on one
	``Studio <role>`` profile beside the login's own profiles; every other Studio profile is removed, the others are
	never touched. ``also_lead`` adds the ``Studio Marketing Lead`` profile beside the person's own.
	"""
	wanted = [n for n in (studio_profile_name(studio_role), studio_profile_name(_also_lead_role(studio_role, also_lead))) if n]
	have = set(current_profiles or ())
	add = [w for w in wanted if w not in have]
	remove = sorted((have & STUDIO_PROFILES) - set(wanted))
	return add, remove


def founder_remains(other_enabled_founders: int, this_is_enabled_founder: bool) -> bool:
	return bool(this_is_enabled_founder) or other_enabled_founders > 0


def check_person_json(event_toggles_json) -> list[str]:
	if not event_toggles_json:
		return []
	try:
		data = json.loads(event_toggles_json)
	except (TypeError, ValueError):
		return ["Event toggles must be valid JSON."]
	if not isinstance(data, dict) or any(not isinstance(v, bool) for v in data.values()):
		return ["Event toggles must be an object of event code to true or false."]
	return []


def default_digest_time(digest_enabled, digest_time):
	return digest_time or ("08:00:00" if digest_enabled else digest_time)


# ---- Studio Flavour --------------------------------------------------------------------------


def check_flavour(flavour_id, status, available_from, available_to, today, importing: bool = False) -> list[str]:
	out = []
	if not flavour_id or not SLUG_RE.match(str(flavour_id)):
		out.append("Id must be a slug: lower-case letters, digits and dashes (for example blueberry-cheesecake).")
	if status not in FLAVOUR_STATUSES:
		out.append("Marketing status must be one of: " + ", ".join(FLAVOUR_STATUSES) + ".")
	a, b, t = to_date(available_from), to_date(available_to), to_date(today)
	if a and b and b < a:
		out.append("'Out until' cannot be before 'Out from'.")
	if status == "live" and a and t and a > t and not importing:  # "may only happen now": not for history
		out.append("A flavour with a future 'Out from' date is not live yet: set its status to coming.")
	return out


# ---- Studio Moment ---------------------------------------------------------------------------


def effective_date(own_date, parent_effective, offset_days):
	"""parent effective_date + offset_days when both are set, else the own date (section 3.5)."""
	p = to_date(parent_effective)
	if p is not None and offset_days is not None:
		return p + timedelta(days=int(offset_days))
	return to_date(own_date)


def find_cycle(name, parent_of) -> list[str] | None:
	"""Follow parent_moment from ``name``; return the loop (list of names) or None.

	``parent_of(n)`` returns the parent name of n or None.
	"""
	seen, cur = [name], parent_of(name)
	while cur:
		if cur in seen:
			return seen + [cur]
		seen.append(cur)
		cur = parent_of(cur)
	return None


def check_moment(kind, eff_date, end_date, flavour, other_launches_for_flavour, archived=False) -> list[str]:
	out = []
	if kind not in MOMENT_KINDS:
		out.append("Kind must be launch, hero_window or budget_step.")
	e, end = to_date(eff_date), to_date(end_date)
	if kind == "launch":
		if not flavour:
			out.append("A launch needs a flavour.")
		if not e:
			out.append("A launch needs a date (its own, or one derived from the moment it is pinned to).")
		if flavour and not archived and other_launches_for_flavour:
			out.append(
				"%s already has a launch (%s): there is at most one non-archived launch per flavour."
				% (flavour, ", ".join(other_launches_for_flavour))
			)
	if kind == "hero_window" and e and end and end < e:
		out.append("A Hero window's end date cannot be before its start date.")
	return out


# ---- Studio Claim ----------------------------------------------------------------------------


def check_claim(claim_id, status, keywords_json) -> list[str]:
	out = []
	if not claim_id or not SLUG_RE.match(str(claim_id)):
		out.append("Id must be a slug: lower-case letters, digits and dashes (for example low-sugar).")
	if status not in CLAIM_STATUSES:
		out.append("Status must be APPROVED, HOLD or RETIRED.")
	if keywords_json:
		try:
			data = json.loads(keywords_json)
		except (TypeError, ValueError):
			data = None
		if not isinstance(data, list) or any(not isinstance(k, str) for k in data):
			out.append("Keywords must be a JSON list of strings.")
	return out
