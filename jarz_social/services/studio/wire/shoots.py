"""Shoot, ShootSummary, Shot, ShotRef, Task, ShareLink and PublicPrep (API_CONTRACT 2.6).

DB: Studio Shoot, Studio Shot (+ child ``pieces``), Studio Ref Link, Studio Reference, Studio Task.
Every DB-name -> wire-name mapping for these shapes lives here. The functions are pure: the caller looks up
people, pieces, references and media and passes them in.
"""

from __future__ import annotations

from jarz_social.services.studio import actor
from jarz_social.services.studio.shoot import BRIEF_FIELDS
from jarz_social.services.studio.wire._fmt import hhmm, iso_date, iso_dt, text_or_none
from jarz_social.services.studio.wire.actions import actions_for, register
from jarz_social.services.studio.wire.media import media as media_wire

PLAN_ROLES = (actor.FOUNDER, actor.LEAD)
SET_ROLES = (actor.FOUNDER, actor.LEAD, actor.CREATOR)
DONE_SHOOT_STATUSES = ("Done", "Skipped")


def _has(roles, *wanted) -> bool:
	have = set(roles or ())
	return actor.SYSTEM_MANAGER in have or bool(have.intersection(wanted))


# ---- actions ---------------------------------------------------------------------------------


@register("Shoot")
def _shoot_actions(roles, obj):
	out = []
	if _has(roles, *PLAN_ROLES):
		out += ["edit", "share"]
	if _has(roles, *SET_ROLES):
		out.append("tick_shot")
	if _has(roles, *PLAN_ROLES):
		out.append("add_shot")
	return out


@register("Shot")
def _shot_actions(roles, obj):
	out = []
	if _has(roles, *SET_ROLES):
		out += ["tick", "note"]
	if _has(roles, *PLAN_ROLES):
		out.append("edit")
	return out


def can_tick_task(roles, row, me) -> bool:
	"""The Founder and Lead tick any task; a Creator ticks their own and the ``creators`` ones; a Story Lead their own."""
	if _has(roles, *PLAN_ROLES):
		return True
	if me and row.get("assignee") == me and _has(roles, actor.CREATOR, actor.STORY_LEAD):
		return True
	return row.get("assignee_team") == "creators" and _has(roles, actor.CREATOR)


@register("Task")
def _task_actions(roles, obj):
	out = []
	if can_tick_task(roles, obj, obj.get("_me")):
		out += ["tick", "skip"]
	if _has(roles, *PLAN_ROLES):
		out.append("edit")
	return out


# ---- shot ------------------------------------------------------------------------------------


def brief(row) -> dict:
	return {f[len("brief_") :]: text_or_none(row.get(f)) for f in BRIEF_FIELDS}


def piece_ref(row) -> dict:
	return {
		"id": row.get("name"),
		"title": row.get("title") or "",
		"format": row.get("format"),
		"stage": row.get("stage"),
	}


def reference_brief(ref, image=None) -> dict:
	"""``ReferenceBrief`` from a Studio Reference row (``name`` = reference_id) and its Studio Media row."""
	return {
		"id": ref.get("name"),
		"title": ref.get("title") or "",
		"brand": text_or_none(ref.get("brand")),
		"status": ref.get("status"),
		"media_type": text_or_none(ref.get("media_type")),
		"src_type": text_or_none(ref.get("src_type")),
		"image": media_wire(image) if image else None,
		"url": text_or_none(ref.get("url")),
		"remake": text_or_none(ref.get("remake")),
	}


def shot_ref(link, reference, image=None) -> dict:
	return {
		"link_id": link.get("name"),
		"reference": reference_brief(reference, image),
		"grade": text_or_none(link.get("grade")),
		"real": bool(link.get("real")),
	}


def ref_ok(links) -> bool:
	"""A real, graded reference is linked."""
	return any(bool(ln.get("real")) and text_or_none(ln.get("grade")) for ln in links or ())


def shot(row, pieces, refs, links, done_by, roles=()) -> dict:
	"""``pieces``: Studio Piece rows; ``refs``: built ShotRef dicts; ``links``: the raw Ref Link rows (for ``ref_ok``)."""
	return {
		"id": row.get("name"),
		"shoot_id": row.get("shoot"),
		"setup": text_or_none(row.get("setup")),
		"sort_order": float(row.get("sort_order") or 0),
		"what": row.get("what") or "",
		"len_s": float(row["len_s"]) if row.get("len_s") else None,
		"note": text_or_none(row.get("note")),
		"ar": text_or_none(row.get("ar")),
		"en": text_or_none(row.get("en")),
		"brief": brief(row),
		"done": bool(row.get("done")),
		"done_by": done_by,
		"done_at": iso_dt(row.get("done_at")),
		"pieces": [piece_ref(p) for p in pieces],
		"refs": refs,
		"ref_ok": ref_ok(links),
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Shot", roles, row),
	}


# ---- task ------------------------------------------------------------------------------------


def task(row, assignee, done_by, roles=(), me=None) -> dict:
	return {
		"id": row.get("name"),
		"kind": row.get("kind"),
		"text": row.get("text") or "",
		"assignee": assignee,
		"assignee_team": text_or_none(row.get("assignee_team")),
		"due": iso_date(row.get("due")),
		"due_time": hhmm(row.get("due_time")),
		"done": bool(row.get("done")),
		"skipped": bool(row.get("skipped")),
		"done_by": done_by,
		"done_at": iso_dt(row.get("done_at")),
		"shoot_id": text_or_none(row.get("shoot")),
		"piece_id": text_or_none(row.get("piece")),
		"post_id": text_or_none(row.get("post")),
		"note": text_or_none(row.get("note")),
		"sort_order": float(row.get("sort_order") or 0),
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Task", roles, {**dict(row), "_me": me}),
	}


# ---- shoot -----------------------------------------------------------------------------------


def needs(row, n_shots, n_missing_brief, n_no_ref) -> list[str]:
	"""Plain gaps still open on a shoot that has not been filmed."""
	if row.get("status") in ("Shot", *DONE_SHOOT_STATUSES):
		return []
	out = []
	if not row.get("shoot_date"):
		out.append("A shoot date")
	if not n_shots:
		out.append("At least one shot card")
	if n_missing_brief:
		out.append("A brief on every shot card")
	if n_no_ref:
		out.append("A real reference on every shot card")
	return out


def shoot_summary(row, stats, assignee, roles=()) -> dict:
	"""``stats``: n_shots, n_done, n_no_ref, n_pieces, n_missing_brief, prep_total, prep_done."""
	return {
		"id": row.get("name"),
		"legacy_id": text_or_none(row.get("legacy_id")),
		"title": row.get("title") or "",
		"shoot_date": iso_date(row.get("shoot_date")),
		"shoot_time": hhmm(row.get("shoot_time")),
		"status": row.get("status"),
		"place": text_or_none(row.get("place")),
		"assignee": assignee,
		"assignee_team": text_or_none(row.get("assignee_team")),
		"n_shots": stats["n_shots"],
		"n_done": stats["n_done"],
		"n_no_ref": stats["n_no_ref"],
		"n_pieces": stats["n_pieces"],
		"needs": needs(row, stats["n_shots"], stats["n_missing_brief"], stats["n_no_ref"]),
		"prep_total": stats["prep_total"],
		"prep_done": stats["prep_done"],
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Shoot", roles, row),
	}


def shoot(row, stats, assignee, shots, prep, pieces, roles=()) -> dict:
	"""``shots``: built Shot dicts; ``prep``: built Task dicts; ``pieces``: PieceRef dicts."""
	return {
		**shoot_summary(row, stats, assignee, roles),
		"people": text_or_none(row.get("people")),
		"kit": text_or_none(row.get("kit")),
		"notes": text_or_none(row.get("notes")),
		"footage": text_or_none(row.get("footage")),
		"share_enabled": bool(text_or_none(row.get("share_token"))),
		"shots": shots,
		"prep": prep,
		"pieces": pieces,
	}


def tick_item(shot_id, ok, error=None) -> dict:
	return {"shot_id": shot_id, "ok": bool(ok), "error": error}


def share_link(url, token, message, whatsapp_url, regenerated) -> dict:
	return {
		"url": url,
		"token": token,
		"message": message,
		"whatsapp_url": whatsapp_url,
		"regenerated": bool(regenerated),
	}


def public_prep(row, items) -> dict:
	"""Only what the public page may show: no names, no ids, no media."""
	return {
		"title": row.get("title") or "",
		"shoot_date": iso_date(row.get("shoot_date")),
		"shoot_time": hhmm(row.get("shoot_time")),
		"place": text_or_none(row.get("place")),
		"kit": text_or_none(row.get("kit")),
		"items": [{"text": i.get("text") or "", "done": bool(i.get("done"))} for i in items],
	}
