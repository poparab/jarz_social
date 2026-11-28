"""Site config keys and rule values the publisher reads. Nothing here posts anything."""

from __future__ import annotations

import frappe

HOST_KEY = "studio_publish_host"  # the one site allowed to post (compared with the site's public host, config ``host_name``)
GRAPH_BASE_KEY = "studio_publish_graph_base"  # optional: Graph API root, so staging can point the publisher at a stub

def conf_value(key: str):
	"""A site config value, or None. Never raises."""
	try:
		conf = getattr(frappe, "conf", None)
		return conf.get(key) if conf is not None else None
	except Exception:
		return None


def site_name() -> str | None:
	"""The PUBLIC host of this site (site config ``host_name``, e.g. erp.orderjarz.com), normalised.

	Not ``frappe.local.site``: that is ``frontend`` on production AND staging. ``host_name`` is plain site config, so it
	reads the same in a web request, the scheduler and a background job. Unset gives None (the guard then refuses)."""
	host = normalize_host(conf_value("host_name"))
	return host or None


def normalize_host(value) -> str:
	"""Lower case host name without scheme, path or port."""
	text = str(value or "").strip().lower()
	if "://" in text:
		text = text.split("://", 1)[1]
	text = text.split("/", 1)[0]
	return text.split(":", 1)[0].strip()


def rule_number(key: str):
	"""``get_rule(key)`` as a number. A missing rule fails loudly: the rule table is the one home of every number
	(``jarz_studio/seed/rules.json``; ``rules.seed_rules`` adds the missing ones on migrate)."""
	from jarz_social.services.studio.rules import get_rule

	value = get_rule(key)
	if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
		raise ValueError(f"The rule {key} must be a number above zero, not {value!r}.")
	return float(value)


def grace_hours() -> float:
	return float(rule_number("trial_grace_h"))
