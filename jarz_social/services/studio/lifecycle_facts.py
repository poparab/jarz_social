"""The thin Frappe glue of the lifecycle: reads the site into the plain ``facts`` dict that ``gate.py`` and
``lifecycle.derive_stage`` work on (see the ``gate`` module docstring for its shape), and finds who to tell.

Nothing here decides anything. Keep it dumb: one query per kind of fact, for one piece or for a whole list of them
(``load_facts_many``; ``load_facts`` is the one-piece case of it).
"""

from __future__ import annotations

import json
import frappe

from jarz_social.services.studio import requirements
from jarz_social.services.studio import settings as studio_settings
from jarz_social.services.studio import shoot, verdicts
from jarz_social.services.studio.lookups import FLAVOUR_FIELDS, bulk, child_rows
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import verdict as verdict_wire
from jarz_social.services.studio.wire import version as version_wire

PIECE = "Studio Piece"
VERSION = "Studio Version"
POST = "Social Post"

VERSION_FACT_FIELDS = ("name", "is_current", "review_outcome", "review_reason", "kind", "locked")
VERDICT_FACT_FIELDS = ("name", "phase", "verdict", "stale", "version", "judged_on", "creation")

POST_FIELDS = [
	"name", "status", "workflow_state", "studio_channel", "slot_time", "caption", "studio_version", "studio_piece",
	"posting_mode", "moment", "approval_hash", "content_hash", "approved_by", "preflight_ok", "studio_fail_kind",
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
	return load_facts_many([piece_name], {piece_name: piece} if piece else None)[piece_name]


class _Plain:
	"""Reads rows straight from the database. A ``Loader`` (``load.py``) has the same methods and, with ``memo``, keeps what
	it read, so a caller that already hydrated the pieces' flavours, versions and verdicts hands its loader in."""

	@staticmethod
	def bulk(doctype, names, fields):
		return bulk(doctype, names, fields)

	@staticmethod
	def child(child_doctype, parent_doctype, parents, fields):
		return child_rows(child_doctype, parent_doctype, parents, fields)

	@staticmethod
	def verdict_rows(piece_names):
		return frappe.get_all(
			"Studio Verdict", filters={"piece": ["in", sorted(set(piece_names))]}, fields=verdict_wire.VERDICT_FIELDS, limit_page_length=0
		)


def load_facts_many(piece_names, pieces: dict | None = None, reader=None) -> dict[str, dict]:
	"""``{piece name: facts}`` for several pieces, one query per kind of fact for the whole list (never one per piece).
	``pieces`` may hold piece dicts already read (``piece_dict`` shape); the others are read here. ``reader`` is the
	object that reads rows (see ``_Plain``)."""
	reader = reader or _Plain()
	names = list(dict.fromkeys(n for n in piece_names if n))
	if not names:
		return {}
	have = {n: p for n, p in (pieces or {}).items() if p}
	have.update(_piece_dicts([n for n in names if n not in have], reader))
	versions = _current_versions(have, names, reader)
	posts = _posts(names)
	approved = {
		r["piece"]
		for r in frappe.get_all(
			VERSION, filters={"piece": ["in", names], "review_outcome": "Approved"}, fields=["piece"], limit_page_length=0
		)
	}
	readings = _readings([v["name"] for v in versions.values() if v])
	newest = _newest_verdicts(names, reader)
	attestations = _attestations(names)
	banned, claims = _banned_words(), _claims()
	shots = _shots(names)
	flavours = _flavours(have, names, reader)
	reqs = requirements.load_rows()  # None = the table is not there or never seeded: the gate falls back to the seed rows
	return {
		n: {
			"piece": have[n],
			"version": versions.get(n),
			"any_approved": n in approved,
			"reading": readings.get((versions.get(n) or {}).get("name")),
			"posts": posts.get(n, []),
			"verdict": newest.get(n),
			"attestations": attestations.get(n, {}),
			"banned_words": [dict(w) for w in banned],
			"claims": [dict(c) for c in claims],
			"shots": shots.get(n, []),
			"flavours": flavours.get(n, []),
			"requirements": reqs,
		}
		for n in names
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


def _piece_dicts(names, reader) -> dict[str, dict]:
	"""``piece_dict`` for several pieces: the rows, their flavours (names) and their script lines, 3 queries."""
	if not names:
		return {}
	rows = {
		r["name"]: dict(r)
		for r in frappe.get_all(PIECE, filters={"name": ["in", sorted(names)]}, fields=["*"], limit_page_length=0)
	}
	flavours = reader.child("Studio Piece Flavour", PIECE, names, ["parent", "flavour", "idx"])
	lines = reader.child("Studio Script Line", PIECE, names, piece_wire.SCRIPT_LINE_FIELDS)
	out = {}
	for n in names:
		if n not in rows:
			raise frappe.DoesNotExistError(f"{PIECE} {n} not found")
		d = rows[n]
		d["doctype"] = PIECE
		d["flavours"] = [r.get("flavour") for r in flavours.get(n, [])]
		d["script_lines"] = [{"lang": r.get("lang"), "line": r.get("line")} for r in lines.get(n, [])]
		out[n] = d
	return out


def _current_versions(pieces: dict, names, reader) -> dict[str, dict | None]:
	"""``{piece: its current version row (with n_frames), or None}``: 2 queries for all of them."""
	wanted = {n: pieces[n].get("current_version") for n in names if pieces[n].get("current_version")}
	out: dict[str, dict | None] = {n: None for n in names}
	if not wanted:
		return out
	rows = {
		n: {k: r.get(k) for k in VERSION_FACT_FIELDS}
		for n, r in reader.bulk(VERSION, sorted(set(wanted.values())), version_wire.VERSION_FIELDS).items()
	}
	frames: dict[str, int] = {}
	for f in frappe.get_all("Studio Version Frame", filters={"parent": ["in", list(rows)]}, fields=["parent"], limit_page_length=0):
		frames[f["parent"]] = frames.get(f["parent"], 0) + 1
	for piece, vname in wanted.items():
		if vname in rows:
			out[piece] = {**rows[vname], "n_frames": frames.get(vname, 0)}
	return out


def _readings(version_names) -> dict[str, dict]:
	"""``{version: reading}`` for the versions that have a Studio Creative Reading (named ``<version>::read``)."""
	ids = {f"{v}::read": v for v in version_names if v}
	if not ids:
		return {}
	out = {}
	for r in frappe.get_all(
		"Studio Creative Reading",
		filters={"name": ["in", sorted(ids)]},
		fields=["name", "text_ar", "text_en", "claims_json"],
		limit_page_length=0,
	):
		row = {k: r.get(k) for k in ("text_ar", "text_en", "claims_json")}
		try:
			row["claims"] = json.loads(row.get("claims_json") or "[]")
		except ValueError:
			row["claims"] = []
		out[ids[r["name"]]] = row
	return out


def _posts(piece_names) -> dict[str, list[dict]]:
	rows = [
		dict(r)
		for r in frappe.get_all(
			POST, filters={"studio_piece": ["in", list(piece_names)]}, fields=POST_FIELDS, limit_page_length=0
		)
	]
	if not rows:
		return {}
	done = set(
		frappe.get_all(
			"Post Results",
			filters={"social_post": ["in", [r["name"] for r in rows]], "age_bucket": "72h"},
			pluck="social_post",
			limit_page_length=0,
		)
	)
	out: dict[str, list[dict]] = {}
	for r in rows:
		r["has_72h"] = r["name"] in done
		r["status"] = r.get("status") or r.get("workflow_state")
		out.setdefault(r["studio_piece"], []).append(r)
	return out


def _newest_verdicts(piece_names, reader) -> dict[str, dict]:
	groups: dict[str, list] = {}
	for r in reader.verdict_rows(piece_names):
		groups.setdefault(r["piece"], []).append({k: r.get(k) for k in VERDICT_FACT_FIELDS})
	out = {}
	for piece, rows in groups.items():
		top = verdicts.latest(rows)
		if top:
			out[piece] = dict(top)
	return out


def _attestations(piece_names) -> dict[str, dict]:
	rows = frappe.get_all(
		"Studio Gate Check",
		filters={"piece": ["in", list(piece_names)], "kind": "attest"},
		fields=["check_key", "ok", "detail", "version", "caption_hash", "at", "creation", "piece"],
		limit_page_length=0,
	)
	out: dict[str, dict] = {}
	for r in sorted(rows, key=lambda r: (str(r.get("at") or ""), str(r.get("creation") or ""))):
		# later rows overwrite: the newest of each key stays
		out.setdefault(r["piece"], {})[r["check_key"]] = {k: v for k, v in dict(r).items() if k != "piece"}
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


def _shots(piece_names) -> dict[str, list[dict]]:
	links = frappe.get_all(
		"Studio Shot Piece",
		filters={"piece": ["in", list(piece_names)], "parenttype": "Studio Shot"},
		fields=["piece", "parent"],
		limit_page_length=0,
	)
	shot_names = sorted({lk["parent"] for lk in links})
	if not shot_names:
		return {}
	rows = {
		r["name"]: r
		for r in frappe.get_all(
			"Studio Shot",
			filters={"name": ["in", shot_names]},
			fields=["name", "archived", "done", "what", *shoot.BRIEF_FIELDS],
			limit_page_length=0,
		)
	}
	with_ref = set(
		frappe.get_all(
			"Studio Ref Link",
			filters={"shot": ["in", shot_names], "real": 1, "grade": ["in", ["strong", "weak"]]},
			pluck="shot",
			limit_page_length=0,
		)
	)
	out: dict[str, list[dict]] = {}
	seen: dict[str, set] = {}
	for lk in links:
		piece, name = lk["piece"], lk["parent"]
		if name in seen.setdefault(piece, set()) or name not in rows:
			continue
		seen[piece].add(name)
		s = rows[name]
		out.setdefault(piece, []).append(
			{
				"name": name,
				"archived": s.get("archived"),
				"done": s.get("done"),
				"has_brief": shoot.shot_has_brief(s),
				"ref_ok": name in with_ref,
			}
		)
	return out


def _flavours(pieces: dict, names, reader) -> dict[str, list[dict]]:
	wanted = sorted({f for n in names for f in pieces[n].get("flavours") or []})
	if not wanted:
		return {}
	rows = reader.bulk("Studio Flavour", wanted, FLAVOUR_FIELDS)
	launches: dict[str, list[str]] = {}
	for r in frappe.get_all(
		"Studio Moment", filters={"kind": "launch", "flavour": ["in", wanted]}, fields=["name", "flavour"], limit_page_length=0
	):
		launches.setdefault(r["flavour"], []).append(r["name"])
	return {
		n: [
			{
				"flavour": f,
				"status": (rows.get(f) or {}).get("status"),
				"available_from": (rows.get(f) or {}).get("available_from"),
				"available_to": (rows.get(f) or {}).get("available_to"),
				"launch_moments": list(launches.get(f, [])),
			}
			for f in pieces[n].get("flavours") or []
		]
		for n in names
	}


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
