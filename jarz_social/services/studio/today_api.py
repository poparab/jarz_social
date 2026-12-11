"""Logic behind ``today.get`` (API_CONTRACT 3.2): what waits on the caller, derived from the state of the system.

Two optional looks beyond the caller's own Today (v1.4): ``as_person`` (Founder and Lead only) shows another person's
Today exactly as they see it, but with no action on any line and ``viewing_as`` set; ``day`` other than today shows that
day's posts, tasks and shoot (``today_day``), also with no action on any line.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import actor, hide, inbox_api, library_api, today_day, today_facts, today_rules
from jarz_social.services.studio.errors import StudioNotFoundError, StudioNotPermittedError, StudioValidationError
from jarz_social.services.studio.load import Loader
from jarz_social.services.studio.wire import today as wire

ROLE_NAMES = {
	"Founder": actor.FOUNDER,
	"Marketing Lead": actor.LEAD,
	"Creator": actor.CREATOR,
	"Story Lead": actor.STORY_LEAD,
}


def person_of(loader: Loader) -> dict:
	role = today_facts.role_of(loader.roles)
	if role is None:
		raise StudioNotPermittedError(
			"Today is for the founder, the marketing lead, creators and the story lead."
		)
	ref = loader.people.key(loader.me) if loader.me else None
	return {
		"key": loader.me,
		"role": role,
		"roles": loader.roles,
		"name": (ref or {}).get("full_name") or loader.user,
	}


def _as_loader(caller: Loader, key) -> tuple[Loader, dict]:
	"""A loader that is the person ``key`` (their roles, their login, their person), and that person for the rules."""
	if not actor.can_review(caller.roles):
		raise StudioNotPermittedError("Only the founder and the marketing lead can see another person's Today.")
	row = frappe.db.get_value(
		"Studio Person", str(key).strip(), ["person_key", "full_name", "user", "studio_role", "enabled"], as_dict=True
	)
	if not row:
		raise StudioNotFoundError()
	role = ROLE_NAMES.get(row.get("studio_role"))
	if role is None:
		raise StudioValidationError("This person has no Today.", field="as")
	loader = Loader(roles=[role], user=row.get("user") or caller.user)
	loader.user = row.get("user") or ""  # no login: no unread notifications, never the caller's
	loader.me = row["person_key"]
	loader.actor = {"user": loader.user, "roles": loader.roles, "person": loader.me}
	person = {
		"key": row["person_key"],
		"role": today_facts.role_of([role]),
		"roles": [role],
		"name": row.get("full_name") or row["person_key"],
	}
	return loader, person


def _no_actions(blocks: list[dict]) -> list[dict]:
	for b in blocks:
		for l in b["lines"]:
			l["actions"] = []
	return blocks


def get(day=None, as_person=None, exclude_format=None) -> dict:
	hidden = hide.parse(exclude_format)
	caller = Loader()
	now = caller.now
	viewing = None
	if as_person not in (None, ""):
		loader, person = _as_loader(caller, as_person)
		viewing = {"key": person["key"], "full_name": person["name"]}
	else:
		loader, person = caller, person_of(caller)
	if day is not None and day != now.date():
		found = today_day.lines(person, day)
		cap = int(today_rules.rule_value(today_facts.rules_table(now.date()), "today_line_cap"))
		return wire.today(
			day, person["role"], now, dict(today_day.ZERO_COUNTS), _no_actions(today_day.blocks(found, cap)), viewing
		)
	facts = today_facts.load(loader, person, now)
	lines = today_rules.today_lines(person, facts, now)
	if hidden:  # the Hide stories switch: the lines and the numbers on them leave the hidden formats out
		lines, lost = hide.filter_lines(lines, hidden)
		n = facts["counts"]
		n["to_approve"] = max(0, n["to_approve"] - lost.get("to_approve", 0))
		rate = inbox_api.rate_counts(loader, hidden)
		n["to_rate"], n["rate_open"] = rate["all"], rate["open"]
		n["total"] = n["to_approve"] + n["decisions"] + n["ideas"]
		if loader.roles and actor.is_founder(loader.roles):
			n["waiting_for_me"] = n["total"]
	cap = int(today_rules.rule_value(facts["rules"], "today_line_cap"))
	blocks = today_rules.blocks(person, lines, facts["counts"], cap)
	if viewing:
		blocks = _no_actions(blocks)
	return wire.today(
		now.date(), person["role"], now, facts["counts"], blocks, viewing,
		library_api.snapshot(Loader(memo=True)), library_api.pipeline_counts(hidden),
	)
