"""The checks that stand in front of every post (pure decisions, then one glue function).

Order, see README.md: kill switch, host guard, then ``approval.publishable`` (Studio mode, parked, version,
approval, hash, gate). A refusal is a list of ``{code, message}`` problems.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import gate
from jarz_social.services.studio.publish import config

SETTINGS = "Social Account Settings"

KILL_SWITCH_OFF = "kill_switch_off"
HOST_NOT_CONFIGURED = "host_not_configured"
WRONG_HOST = "wrong_host"
SHADOW_MODE = "shadow_mode"
CHECK_FAILED = "check_failed"

# Refusals that say nothing about the post: it stays as it is and goes out when the site is ready.
ENVIRONMENT_CODES = frozenset({KILL_SWITCH_OFF, HOST_NOT_CONFIGURED, WRONG_HOST, SHADOW_MODE, CHECK_FAILED})


def environment_problems(kill_switch_on, configured_host, site) -> list[dict]:
	"""Kill switch and host guard. Fails closed: no configured host means no posting anywhere."""
	out: list[dict] = []
	if not kill_switch_on:
		out.append(gate.problem(KILL_SWITCH_OFF, "The kill switch is off: nothing is posted."))
	want = config.normalize_host(configured_host)
	if not want:
		out.append(gate.problem(HOST_NOT_CONFIGURED, "This site is not named as the posting site (studio_publish_host)."))
	elif config.normalize_host(site) != want:
		out.append(gate.problem(WRONG_HOST, "This site is not the posting site: nothing is posted from here."))
	return out


def is_environment_only(problems) -> bool:
	"""True when every problem is about the site, not the post."""
	return bool(problems) and all(p.get("code") in ENVIRONMENT_CODES for p in problems)


def codes(problems) -> list[str]:
	return [p.get("code") for p in problems or ()]


def summary(problems) -> str:
	return " ".join(str(p.get("message") or p.get("code")) for p in problems or ())[:900]


def recompute_hash(doc, story_lines=None) -> str:
	"""The content hash of the post as it is now (the stored one may be stale), as the controller computes it."""
	from frappe.utils import get_datetime

	from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic

	get = (lambda k: doc.get(k)) if hasattr(doc, "get") else (lambda k: getattr(doc, k, None))
	values = {name: get(name) for name in logic.HASH_FIELDS}
	if values.get("slot_time"):
		values["slot_time"] = get_datetime(values["slot_time"])
	if get("post_type") == "Story":
		from jarz_social.services.studio.publish import story_bake

		values["story_lines"] = story_bake.lines_digest(get("studio_version")) if story_lines is None else story_lines
	assets = sorted(list(get("assets") or []), key=lambda a: int(getattr(a, "idx", 0) or 0))
	return logic.compute_content_hash(values, [getattr(a, "url", None) for a in assets])


def post_problems(post, facts, kill_switch_on, configured_host, site) -> list[dict]:
	"""Everything that stops this post now: the environment first, then the Studio check."""
	from jarz_social.services.studio import approval

	out = environment_problems(kill_switch_on, configured_host, site)
	# a Studio post: publishable repeats shadow_mode etc.; a non-Studio post is never affected by it
	out += approval.publishable(post, facts)
	seen, unique = set(), []
	for p in out:
		if p["code"] not in seen:
			seen.add(p["code"])
			unique.append(p)
	return unique


def kill_switch_on() -> bool:
	return bool(frappe.utils.cint(frappe.db.get_single_value(SETTINGS, "publishing_enabled")))


def check_post(doc) -> list[dict]:
	"""Glue: read the site and run ``post_problems`` for ``doc``. Any error reading it refuses (fails closed)."""
	try:
		from jarz_social.services.studio import lifecycle_facts

		post, facts = lifecycle_facts.load_post_facts(doc.name)
		post["content_hash"] = recompute_hash(doc)
		return post_problems(post, facts, kill_switch_on(), config.conf_value(config.HOST_KEY), config.site_name())
	except Exception:
		try:
			frappe.log_error(title="Studio publisher: pre-post check failed", message=frappe.get_traceback())
		except Exception:
			pass
		return [gate.problem(CHECK_FAILED, "The pre-post check could not run, so the post was not sent.")]


def tick_problems() -> list[dict]:
	"""Site-wide refusals the scheduler tick looks at before picking anything."""
	return environment_problems(kill_switch_on(), config.conf_value(config.HOST_KEY), config.site_name())


# ---------------------------------------------------------------- comment actions (reply, hide, unhide)


def comment_problems(kill_switch_on, configured_host, site, studio_live) -> list[dict]:
	"""A comment action writes to the real account like a post does: same kill switch and host guard, and Shadow
	mode refuses it too. Fails closed."""
	out = environment_problems(kill_switch_on, configured_host, site)
	if not studio_live:
		from jarz_social.services.studio import words

		out.append(gate.problem(SHADOW_MODE, words.line("pub.shadow_mode")))
	return out


def check_comment_action() -> list[dict]:
	"""Glue: read the site and run ``comment_problems``. Any error reading it refuses (fails closed)."""
	try:
		from jarz_social.services.studio import settings as studio_settings

		return comment_problems(kill_switch_on(), config.conf_value(config.HOST_KEY), config.site_name(), studio_settings.is_live())
	except Exception:
		try:
			frappe.log_error(title="Studio comment guard: check failed", message=frappe.get_traceback())
		except Exception:
			pass
		return [gate.problem(CHECK_FAILED, "The pre-action check could not run, so nothing was sent.")]


def guard_comment_action(action, comment_name, social_post=None) -> None:
	"""Call right before any write to Meta for a comment. Refused: writes the Publish Log row (channel Alert,
	step refused, ok 0, error_code = first code) and raises ``StudioGateError`` (GATE_FAILED, the codes in
	``problems``). Returns nothing when the action may go ahead."""
	problems = check_comment_action()
	if not problems:
		return
	from jarz_social.services.studio import errors
	from jarz_social.services.studio.publish import resume

	payload = {
		"action": action,
		"comment": comment_name,
		"problems": [{"code": p.get("code"), "message": p.get("message")} for p in problems],
	}
	resume.write_log(social_post or None, "Alert", "refused", False, response=payload, error_code=(codes(problems) or [None])[0])
	raise errors.StudioGateError(problems, message=f"The comment {action} was not sent. {summary(problems)}")



# ---------------------------------------------------------------- other channels (TikTok): same locks as a post


def check_publish_action() -> list[dict]:
	"""A write to another channel's real account (TikTok publish) passes the same locks as a comment action: kill switch,
	host guard and Shadow mode. Fails closed."""
	return check_comment_action()


def guard_publish_action(action, social_post=None) -> None:
	"""Call right before any publish to a channel other than Meta. Refused: writes the Publish Log row (channel Alert,
	step refused, ok 0, error_code = first code) and raises ``StudioGateError``. Returns nothing when it may go ahead."""
	problems = check_publish_action()
	if not problems:
		return
	from jarz_social.services.studio import errors
	from jarz_social.services.studio.publish import resume

	payload = {"action": action, "problems": [{"code": p.get("code"), "message": p.get("message")} for p in problems]}
	resume.write_log(social_post or None, "Alert", "refused", False, response=payload, error_code=(codes(problems) or [None])[0])
	raise errors.StudioGateError(problems, message=f"The {action} was not sent. {summary(problems)}")
