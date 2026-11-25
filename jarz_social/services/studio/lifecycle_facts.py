"""The thin Frappe glue of the lifecycle: reads the site into the plain ``facts`` dict that ``gate.py`` and
``lifecycle.derive_stage`` work on (see the ``gate`` module docstring for its shape), and finds who to tell.

Nothing here decides anything. Keep it dumb: one query per fact.
"""

from __future__ import annotations

import json
import frappe

from jarz_social.services.studio import settings as studio_settings
from jarz_social.services.studio import shoot, verdicts

PIECE = "Studio Piece"
VERSION = "Studio Version"
POST = "Social Post"

POST_FIELDS = [
	"name", "status", "workflow_state", "studio_channel", "slot_time", "caption", "studio_version", "studio_piece",
	"posting_mode", "moment", "approval_hash", "content_hash", "approved_by", "preflight_ok",
]  # fmt: skip


def piece_dict(piece_name: str) -> dict:
	"""The piece as a plain dict, with ``flavours`` as a list of names and ``script_lines`` as dicts."""
	doc = frappe.get_doc(PIECE, piece_name)
	d = dict(doc.as_dict())
	d["flavours"] = [r.get("flavour") for r in doc.get("flavours") or []]
	d["script_lines"] = [{"lang": r.get("lang"), "line": r.get("line")} for r in doc.get("script_lines") or []]
	return d


def load_facts(piece_name: str, piece: dict | None = None) -> dict:
	"""Everything the gate and the stage derivation read about one piece."""
	piece = piece or piece_dict(piece_name)
	ver = _current_version(piece)
	vname = ver["name"] if ver else None
	posts = _posts(piece_name)
	return {
		"piece": piece,
		"version": ver,
		"any_approved": bool(frappe.db.exists(VERSION, {"piece": piece_name, "review_outcome": "Approved"})),
		"reading": _reading(vname),
		"posts": posts,
		"verdict": _newest_verdict(piece_name),
		"attestations": _attestations(piece_name),
		"banned_words": _banned_words(),
		"claims": _claims(),
		"shots": _shots(piece_name),
		"flavours": _flavours(piece),
	}


def load_post_facts(post_name: str) -> tuple[dict, dict]:
	"""(post dict, facts) for ``publishable``; facts carry ``studio_live``."""
	post = dict(frappe.db.get_value(POST, post_name, POST_FIELDS, as_dict=True) or {})
	post["name"] = post_name
	piece_name = post.get("studio_piece")
	if not piece_name and post.get("studio_version"):
		piece_name = frappe.db.get_value(VERSION, post["studio_version"], "piece")
	facts = load_facts(piece_name) if piece_name else {}
	facts["studio_live"] = studio_settings.is_live()
	if post.get("studio_version"):
		facts["post_version"] = (
			frappe.db.get_value(
				VERSION, post["studio_version"], ["name", "is_current", "review_outcome", "piece"], as_dict=True
			)
			or None
		)
	return post, facts


# ------------------------------------------------------------------ the pieces of the facts


def _current_version(piece: dict) -> dict | None:
	name = piece.get("current_version")
	if not name:
		return None
	row = frappe.db.get_value(
		VERSION, name, ["name", "is_current", "review_outcome", "review_reason", "kind", "locked"], as_dict=True
	)
	if not row:
		return None
	row = dict(row)
	row["n_frames"] = frappe.db.count("Studio Version Frame", {"parent": name})
	return row


def _reading(version: str | None) -> dict | None:
	if not version:
		return None
	row = frappe.db.get_value("Studio Creative Reading", f"{version}::read", ["text_ar", "text_en", "claims_json"], as_dict=True)
	if not row:
		return None
	row = dict(row)
	try:
		row["claims"] = json.loads(row.get("claims_json") or "[]")
	except ValueError:
		row["claims"] = []
	return row


def _posts(piece_name: str) -> list[dict]:
	rows = [dict(r) for r in frappe.get_all(POST, filters={"studio_piece": piece_name}, fields=POST_FIELDS, limit_page_length=0)]
	if not rows:
		return rows
	done = set(
		frappe.get_all(
			"Post Results",
			filters={"social_post": ["in", [r["name"] for r in rows]], "age_bucket": "72h"},
			pluck="social_post",
			limit_page_length=0,
		)
	)
	for r in rows:
		r["has_72h"] = r["name"] in done
		r["status"] = r.get("status") or r.get("workflow_state")
	return rows


def _newest_verdict(piece_name: str) -> dict | None:
	rows = frappe.get_all(
		"Studio Verdict",
		filters={"piece": piece_name},
		fields=["name", "phase", "verdict", "stale", "version", "judged_on", "creation"],
		limit_page_length=0,
	)
	top = verdicts.latest([dict(r) for r in rows])
	return dict(top) if top else None


def _attestations(piece_name: str) -> dict:
	rows = frappe.get_all(
		"Studio Gate Check",
		filters={"piece": piece_name, "kind": "attest"},
		fields=["check_key", "ok", "detail", "version", "caption_hash", "at", "creation"],
		limit_page_length=0,
	)
	out: dict = {}
	for r in sorted(rows, key=lambda r: (str(r.get("at") or ""), str(r.get("creation") or ""))):
		out[r["check_key"]] = dict(r)  # later rows overwrite: the newest of each key stays
	return out


def _banned_words() -> list[dict]:
	"""The one banned list: the Social Banned Word rows of Social Account Settings."""
	rows = frappe.get_cached_doc("Social Account Settings").get("banned_words") or []
	return [
		{k: r.get(k) for k in ("word", "kind", "exempt_pattern", "needs_pattern", "reason")} for r in rows
	]


def _claims() -> list[dict]:
	out = []
	for r in frappe.get_all(
		"Studio Claim", filters={"status": ["in", ["HOLD", "RETIRED"]]}, fields=["claim_id", "status", "text_en", "keywords_json"], limit_page_length=0
	):
		try:
			kws = json.loads(r.get("keywords_json") or "[]")
		except ValueError:
			kws = []
		out.append({"claim_id": r.get("claim_id"), "status": r.get("status"), "text_en": r.get("text_en"), "keywords": kws})
	return out


def _shots(piece_name: str) -> list[dict]:
	names = frappe.get_all("Studio Shot Piece", filters={"piece": piece_name, "parenttype": "Studio Shot"}, pluck="parent", limit_page_length=0)
	out = []
	for name in dict.fromkeys(names):
		s = frappe.db.get_value("Studio Shot", name, ["name", "archived", "done", "what", *shoot.BRIEF_FIELDS], as_dict=True)
		if not s:
			continue
		out.append(
			{
				"name": name,
				"archived": s.get("archived"),
				"done": s.get("done"),
				"has_brief": shoot.shot_has_brief(s),
				"ref_ok": bool(
					frappe.db.exists("Studio Ref Link", {"shot": name, "real": 1, "grade": ["in", ["strong", "weak"]]})
				),
			}
		)
	return out


def _flavours(piece: dict) -> list[dict]:
	out = []
	for flavour in piece.get("flavours") or []:
		fl = frappe.db.get_value("Studio Flavour", flavour, ["status", "available_from", "available_to"], as_dict=True) or {}
		out.append(
			{
				"flavour": flavour,
				"status": fl.get("status"),
				"available_from": fl.get("available_from"),
				"available_to": fl.get("available_to"),
				"launch_moments": frappe.get_all("Studio Moment", filters={"kind": "launch", "flavour": flavour}, pluck="name"),
			}
		)
	return out


# ------------------------------------------------------------------ who to tell


def users_with_role(role: str) -> list[str]:
	"""Enabled users holding ``role``."""
	names = frappe.get_all("Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent", limit_page_length=0)
	if not names:
		return []
	return list(
		frappe.get_all("User", filters={"name": ["in", list(dict.fromkeys(names))], "enabled": 1}, pluck="name", limit_page_length=0)
	)


def owner_users(piece: dict) -> list[str]:
	"""The piece's owner: the assignee's login, else the owner team (creators: every Studio Creator login)."""
	if piece.get("assignee"):
		user = frappe.db.get_value("Studio Person", piece["assignee"], "user")
		return [user] if user else []
	if piece.get("assignee_team") == "creators":
		return users_with_role("Studio Creator")
	return []

