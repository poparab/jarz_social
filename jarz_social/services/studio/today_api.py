"""Logic behind ``today.get`` (API_CONTRACT 3.2): what waits on the caller, derived from the state of the system."""

from __future__ import annotations

from jarz_social.services.studio import today_facts, today_rules
from jarz_social.services.studio.errors import StudioNotPermittedError, StudioValidationError
from jarz_social.services.studio.load import Loader
from jarz_social.services.studio.wire import today as wire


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


def get(day=None) -> dict:
	loader = Loader()
	now = loader.now
	if day is not None and day != now.date():
		raise StudioValidationError("Today can only be shown for today.", field="date")
	person = person_of(loader)
	facts = today_facts.load(loader, person, now)
	lines = today_rules.today_lines(person, facts, now)
	cap = int(today_rules.rule_value(facts["rules"], "today_line_cap"))
	return wire.today(
		now.date(),
		person["role"],
		now,
		facts["counts"],
		today_rules.blocks(person, lines, facts["counts"], cap),
	)
