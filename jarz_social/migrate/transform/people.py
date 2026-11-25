"""Studio Person (DATA_MODEL 3.1). Logins are NOT created: ``user`` stays empty until the founder decides (16.1)."""

from __future__ import annotations

from jarz_social.migrate.common import Problems, cint, text
from jarz_social.migrate.source import Export

ROLE_MAP = {
	"founder": "Founder",
	"marketing": "Marketing Lead",
	"stories": "Story Lead",
	"creator": "Creator",
	"team": "Creator",
}


def build(src: Export, ctx=None) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs = []
	for r in src.rows("people"):
		k = text(r.get("k"))
		if not k:
			P.add("people", None, "person_no_key", "a people row has no key; skipped")
			continue
		role = ROLE_MAP.get(text(r.get("role")))
		if role is None:
			role = "Founder" if cint(r.get("admin")) else "Creator"
			P.add("people", k, "person_role_unknown", f"role {r.get('role')!r} is not one of the five; imported as {role}")
		docs.append(
			{
				"doctype": "Studio Person",
				"legacy_id": k,
				"person_key": k,
				"full_name": text(r.get("n")) or k,
				"studio_role": role,
				"must_rate": 1 if cint(r.get("req"), 1) else 0,
				"sort_order": cint(r.get("ord")),
				"enabled": 1,
			}
		)
	return docs, P.items
