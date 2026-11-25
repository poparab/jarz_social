"""Load Studio rows (with their child tables) as plain dicts for the translators. Read-only, no business rules."""

from __future__ import annotations

import frappe

from jarz_social.services.studio.compat.ids import Ids
from jarz_social.services.studio.compat.translate._c import Ctx

PIECE, POST, TASK, VERSION, ASSET = (
	"Studio Piece",
	"Social Post",
	"Studio Task",
	"Studio Version",
	"Studio Asset",
)

# parent DocType -> {table fieldname: child DocType}
CHILDREN = {
	"Studio Piece": {"script_lines": "Studio Script Line", "flavours": "Studio Piece Flavour"},
	"Studio Reference": {
		"links": "Studio Reference URL",
		"made": "Studio Reference Made",
		"notes": "Studio Note Row",
	},
	"Studio Competitor": {"notes": "Studio Note Row"},
	"Studio Rule": {"dated_values": "Studio Rule Value"},
	"Studio Moment": {"approved_lines": "Studio Approved Line"},
	"Studio Shot": {"pieces": "Studio Shot Piece"},
	"Studio Version": {"media": "Studio Version Media"},
	"Studio Verdict": {"fixes": "Studio Verdict Fix"},
	"Studio Creative Reading": {
		"flavours_named": "Studio Flavour Ref",
		"flavours_shown": "Studio Flavour Ref",
	},
}


def rows(doctype, filters=None, order_by=None, children=True) -> list[dict]:
	"""Every matching row as a dict, child tables under their fieldnames."""
	found = [
		dict(r)
		for r in frappe.get_all(
			doctype, filters=filters, fields=["*"], order_by=order_by, limit_page_length=0
		)
	]
	if children and doctype in CHILDREN and found:
		names = [r["name"] for r in found]
		for fieldname, child in CHILDREN[doctype].items():
			filt = {"parent": ["in", names], "parenttype": doctype}
			if doctype == "Studio Creative Reading":
				filt["parentfield"] = fieldname
			got = frappe.get_all(
				child,
				filters=filt,
				fields=["*"],
				order_by="idx asc",
				parent_doctype=doctype,
				limit_page_length=0,
			)
			by_parent: dict[str, list] = {}
			for c in got:
				by_parent.setdefault(c["parent"], []).append(dict(c))
			for r in found:
				r[fieldname] = by_parent.get(r["name"], [])
	return found


def one(doctype, name) -> dict | None:
	r = rows(doctype, {"name": name})
	return r[0] if r else None


def people_names() -> dict:
	return {
		r["name"]: r.get("full_name") or r["name"]
		for r in frappe.get_all("Studio Person", fields=["name", "full_name"], limit_page_length=0)
	}


def media_rows() -> list[dict]:
	return frappe.get_all("Studio Media", fields=["name", "cdn_url", "kind"], limit_page_length=0)


def media_urls() -> dict:
	return {r["name"]: r.get("cdn_url") for r in media_rows()}


def context(**extra) -> Ctx:
	"""A translation context bound to this site (old ids from legacy ids, person names, file urls)."""
	media = media_rows()
	today = str(frappe.utils.nowdate())[:10]
	flavours = frappe.get_all("Studio Flavour", fields=["name", "status"], limit_page_length=0)
	extra.setdefault("flavour_status", {f["name"]: f.get("status") for f in flavours})
	return Ctx(
		ids=Ids(),
		people=people_names(),
		media_urls={m["name"]: m.get("cdn_url") for m in media},
		media_kinds={m["name"]: m.get("kind") for m in media},
		today=today,
		**extra,
	)


def piece_context(piece_rows: list[dict]) -> Ctx:
	"""Context for a list of pieces: latest verdict and next planned post of each, plus the flavour names."""
	names = [p["name"] for p in piece_rows]
	verdicts = (
		rows("Studio Verdict", {"piece": ["in", names]}, order_by="judged_on desc, creation desc")
		if names
		else []
	)
	by_piece: dict[str, list] = {}
	for v in verdicts:
		by_piece.setdefault(v["piece"], []).append(v)
	latest = {k: v[0] for k, v in by_piece.items()}
	posts = (
		rows(
			POST,
			{
				"studio_piece": ["in", names],
				"status": ["in", ["Draft", "Checked", "Scheduled", "Publishing", "Failed"]],
			},
			order_by="slot_time asc",
			children=False,
		)
		if names
		else []
	)
	nxt: dict[str, dict] = {}
	for p in posts:
		nxt.setdefault(p["studio_piece"], p)
	ctx = context(verdicts_of=latest, verdict_rows_of=by_piece)
	from jarz_social.services.studio.compat.translate.post import OLD_STATUS, slot_parts

	ctx.next_post_of = {
		k: {"id": p.get("legacy_id") or p["name"], "channel": p.get("studio_channel"), "date": slot_parts(p.get("slot_time"))[0],
		    "time": slot_parts(p.get("slot_time"))[1], "status": OLD_STATUS.get(p.get("status"), "planned")}
		for k, p in nxt.items()
	}  # fmt: skip
	return ctx
