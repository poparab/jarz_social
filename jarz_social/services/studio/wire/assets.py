"""Asset, Consent, Rating, RatingStats and Comment (API_CONTRACT 2.7, 2.3). Pure functions over rows.

The service hands in everything already looked up (media, flavour, people, rating rows, counts); nothing here
touches the database. DB names are mapped to wire names only here (``consent_who`` -> ``consent.who``,
``rating_open``, ``flavour`` -> ``FlavourRef`` and so on).
"""

from __future__ import annotations

from jarz_social.services.studio import actor
from jarz_social.services.studio.ratings import rating_stats
from jarz_social.services.studio.timefmt import iso_date, iso_dt
from jarz_social.services.studio.wire._fmt import lines, text_or_none
from jarz_social.services.studio.wire.actions import register
from jarz_social.services.studio.wire.flavours import flavour_ref
from jarz_social.services.studio.wire.person import person_ref

FIELDS = [
	"name", "title", "kind", "media", "flavour", "category", "tags", "theme", "status", "note", "uploaded_by",
	"used_count", "rating_open", "hidden", "source_ref", "consent_status", "consent_who", "consent_date",
	"consent_scope", "consent_proof", "consent_by", "creation", "modified", "archived",
]  # fmt: skip
CUSTOMER = "Customer content"
PEOPLE_ROLES = {
	actor.FOUNDER, actor.LEAD, actor.CREATOR, actor.STORY_LEAD, actor.SYSTEM_MANAGER,
}  # fmt: skip


@register("Asset")
def _asset_actions(roles, obj):
	if not roles & PEOPLE_ROLES:
		return []
	out = ["rate"] if obj.get("rating_open") else []
	out += ["comment", "edit"]
	if obj.get("kind") == CUSTOMER:
		out.append("set_consent")
	out.append("mark_used")
	return out


def rating_stats_wire(rating_rows, waiting_people) -> dict:
	"""``RatingStats`` from the target's Studio Rating rows; ``waiting_people`` are Studio Person rows."""
	stats = rating_stats(r.get("score") for r in rating_rows)
	return {
		"n": stats["n"],
		"avg": round(stats["avg"], 2),
		"sd": round(stats["sd"], 2),
		"distribution": stats["dist"],
		"with_comment": sum(1 for r in rating_rows if text_or_none(r.get("comment"))),
		"waiting": [person_ref(p) for p in waiting_people],
	}


def rating_wire(row, person) -> dict:
	return {
		"score": int(row.get("score")),
		"comment": text_or_none(row.get("comment")),
		"person": person,
		"rated_at": iso_dt(row.get("rated_at")),
	}


def consent_wire(row, proof, logged_by) -> dict | None:
	"""Customer content only; other kinds have no consent record on the wire."""
	if row.get("kind") != CUSTOMER:
		return None
	status = row.get("consent_status") or "Asked"
	scope = text_or_none(row.get("consent_scope"))
	return {
		"status": status,
		"who": text_or_none(row.get("consent_who")),
		"date": iso_date(row.get("consent_date")),
		"scope": scope,
		"proof": proof,
		"logged_by": logged_by,
		"paid_ok": status == "Given" and scope == "Organic and paid",
	}


def asset(row, roles, *, media, flavour, uploaded_by, ratings, waiting, my_rating, comments_count, proof, logged_by) -> dict:
	"""The ``Asset`` shape. ``media`` and ``proof`` are ``Media`` wires, ``flavour`` a Studio Flavour row,
	``uploaded_by`` / ``logged_by`` ``PersonRef`` wires, ``ratings`` this asset's Studio Rating rows."""
	open_ = bool(row.get("rating_open"))
	return {
		"id": row.get("name"),
		"title": row.get("title") or "",
		"kind": row.get("kind"),
		"media": media,
		"flavour": flavour_ref(flavour),
		"category": text_or_none(row.get("category")),
		"tags": lines(row.get("tags")),
		"theme": text_or_none(row.get("theme")),
		"status": row.get("status") or "New",
		"uploaded_by": uploaded_by,
		"used_count": int(row.get("used_count") or 0),
		"rating": rating_stats_wire(ratings, waiting if open_ else []),
		"my_rating": my_rating,
		"comments_count": int(comments_count or 0),
		"rating_open": open_,
		"hidden": bool(row.get("hidden")),
		"note": text_or_none(row.get("note")),
		"source_ref": text_or_none(row.get("source_ref")),
		"consent": consent_wire(row, proof, logged_by),
		"created": iso_dt(row.get("creation")),
		"modified": iso_dt(row.get("modified")),
		"actions": _asset_actions(set(roles or ()), row),
	}


def comment(row, person, target_type="asset") -> dict:
	"""``Comment`` from a core Comment row (``content`` is the text, ``reference_name`` the target)."""
	return {
		"id": row.get("name"),
		"target_type": target_type,
		"target_id": row.get("reference_name"),
		"frame": None,
		"body": row.get("content") or "",
		"person": person,
		"at": iso_dt(row.get("creation")),
	}
