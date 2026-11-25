"""Shoot group rules (DATA_MODEL 6.1, 6.2, 6.3, 6.4): pure functions called by the controllers.

Nothing here moves a piece to ``To edit``: ticking a shot is plain fields plus validation.
That belongs to the later lifecycle package.
"""

from __future__ import annotations

import hmac
import re
import secrets

import frappe

from jarz_social.services.studio.common import blank, exactly_one
from jarz_social.services.studio.actor import person_for_user

SHOOT_STATUSES = ("Idea", "Prep", "Ready", "Shot", "Done", "Skipped")
BRIEF_FIELDS = (
	"brief_why",
	"brief_frame",
	"brief_light",
	"brief_action",
	"brief_sound",
	"brief_copy",
	"brief_avoid",
	"brief_check",
	"brief_takes",
)
TOKEN_ROLES = ("Studio Founder", "System Manager")
TASK_KINDS = ("todo", "prep")
GRADES = ("", "strong", "weak")


# ---------------------------------------------------------------- shoot
def shoot_errors(status, shoot_date) -> list[str]:
	"""``status`` is one of the six values; ``Ready`` needs a date."""
	if status not in SHOOT_STATUSES:
		return [f"Shoot status must be one of {', '.join(SHOOT_STATUSES)}, not {status!r}."]
	if status == "Ready" and blank(shoot_date):
		return ["A shoot needs a date before it can be Ready."]
	return []


def validate_shoot(status, shoot_date) -> None:
	for e in shoot_errors(status, shoot_date)[:1]:
		frappe.throw(e)


def new_share_token() -> str:
	"""32 hex chars (128 random bits) from the OS CSPRNG."""
	return secrets.token_hex(16)


_TOKEN_RE = re.compile(r"^[0-9A-Za-z]{32}$")


def token_looks_valid(token) -> bool:
	"""A share token is exactly 32 letters or digits; anything else is refused before the database is asked."""
	return isinstance(token, str) and bool(_TOKEN_RE.match(token))


def tokens_match(given, stored) -> bool:
	"""Constant-time comparison of a presented token with the stored one; blank never matches."""
	if blank(given) or blank(stored):
		return False
	return hmac.compare_digest(str(given).encode(), str(stored).encode())


def share_token_for_save(current, previous, roles, privileged: bool = False) -> str:
	"""The token to keep on save.

	Generated on first save; changed afterwards only by the Founder (or System Manager, or a
	service flagged ``privileged``). Anyone else who alters it gets a refusal.
	"""
	if blank(current):
		return previous if not blank(previous) else new_share_token()
	if blank(previous) or current == previous:
		return current
	if privileged or set(roles or ()).intersection(TOKEN_ROLES):
		return current
	frappe.throw("Only the Founder can change a shoot's share token.", frappe.PermissionError)


def regenerate_share_token(roles, privileged: bool = False) -> str:
	"""A fresh token for the Founder's 'regenerate' action; anyone else is refused."""
	if not (privileged or set(roles or ()).intersection(TOKEN_ROLES)):
		frappe.throw("Only the Founder can regenerate a shoot's share token.", frappe.PermissionError)
	return new_share_token()


# ---------------------------------------------------------------- shot brief
def shot_has_brief(shot) -> bool:
	"""A shot card has a brief when ``what`` or any ``brief_*`` field has text."""
	get = shot.get if hasattr(shot, "get") else (lambda k: getattr(shot, k, None))
	return any(not blank(get(k)) for k in ("what",) + BRIEF_FIELDS)


def shots_missing_brief(shots) -> list:
	"""The non-archived shots that have neither ``what`` nor a ``brief_*`` field."""
	out = []
	for s in shots:
		get = s.get if hasattr(s, "get") else (lambda k, s=s: getattr(s, k, None))
		if get("archived"):
			continue
		if not shot_has_brief(s):
			out.append(get("name") or get("setup") or "?")
	return out


def assert_every_shot_has_brief(status, shots) -> None:
	"""Design rule 'every shot has a brief': checked when the shoot reaches ``Ready``."""
	if status != "Ready":
		return
	missing = shots_missing_brief(shots)
	if missing:
		frappe.throw(
			f"Every shot card needs a brief before the shoot is Ready. Missing on {len(missing)}: "
			+ ", ".join(str(m) for m in missing[:10])
			+ ("..." if len(missing) > 10 else "")
		)


# ---------------------------------------------------------------- shot
def piece_names(rows) -> list:
	out = []
	for r in rows or []:
		out.append(r.get("piece") if hasattr(r, "get") else getattr(r, "piece", None))
	return out


def shot_pieces_errors(rows) -> list[str]:
	names = piece_names(rows)
	if any(blank(n) for n in names):
		return ["Every row in 'Serves pieces' needs a piece."]
	dup = sorted({n for n in names if names.count(n) > 1})
	if dup:
		return ["A piece can only be listed once on a shot: " + ", ".join(dup)]
	return []


def validate_shot_pieces(rows) -> None:
	for e in shot_pieces_errors(rows)[:1]:
		frappe.throw(e)


def tick_fields(done, done_by, done_at, person, now, importing: bool = False):
	"""(done_by, done_at) for a shot after a save. Ticking needs a person; un-ticking clears both.
	The importer keeps a tick as the old data had it: who and when are not invented (a rule about WHO)."""
	if not done:
		return None, None
	if importing:
		return (done_by or person or None), done_at
	who = done_by or person
	if blank(who):
		frappe.throw("Ticking a shot needs a Studio Person for your login.")
	return who, done_at or now


# ---------------------------------------------------------------- ref link
def ref_link_errors(link, importing: bool = False) -> list[str]:
	"""Exactly one of shot / piece (structure, always); a grade needs ``judged_by`` (who judged: not under import)."""
	shot, piece = link.get("shot"), link.get("piece")
	if not exactly_one(shot, piece):
		return ["A reference link needs exactly one of Shot or Piece."]
	if (link.get("grade") or "") not in GRADES:
		return ["Grade must be blank, strong or weak."]
	if not importing and not blank(link.get("grade")) and blank(link.get("judged_by")):
		return ["A graded reference link needs 'Judged by'."]
	return []


def validate_ref_link(link, importing: bool = False) -> dict:
	"""Checks a Studio Ref Link and returns the values to enforce (``real``).

	Exactly one of shot / piece; a grade needs ``judged_by``; ``real`` is 0 for ``gen-`` references.
	"""
	for e in ref_link_errors(link, importing)[:1]:
		frappe.throw(e)
	ref = link.get("reference") or ""
	return {"real": 0 if str(ref).startswith("gen-") else 1}


def ref_link_key(link) -> tuple:
	"""The uniqueness key (reference, shot, piece); blanks are None."""
	return tuple((link.get(k) or None) for k in ("reference", "shot", "piece"))


# ---------------------------------------------------------------- task
def task_errors(task) -> list[str]:
	"""Kind is todo or prep; prep needs a shoot; done and skipped are not both set."""
	if task.get("kind") not in TASK_KINDS:
		return ["Task kind must be todo or prep (story and tick tasks are not Studio Tasks)."]
	if task.get("kind") == "prep" and blank(task.get("shoot")):
		return ["A prep task needs a shoot."]
	if task.get("done") and task.get("skipped"):
		return ["A task cannot be both done and skipped."]
	return []


def validate_task(task) -> None:
	for e in task_errors(task)[:1]:
		frappe.throw(e)


def task_tick_fields(done, done_by, done_at, person, now, importing=False):
	"""Who ticked it and when. Under import the old values are history: nothing is invented (no "now", no person)."""
	if not done:
		return None, None
	if importing:
		return done_by, done_at
	return (done_by or person), (done_at or now)
