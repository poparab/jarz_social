"""The old GET paths that scripts call, answered from the new Studio. One function per path, ``fn(req) -> body``.

Rows come from the DocTypes (``docs.py``) and go through the pure translators; what the new system derives itself
(machine gate, calendar checks, drift) is asked of the new services and reshaped.
"""

from __future__ import annotations

import time
from datetime import date, timedelta

import frappe

from jarz_social.services.studio import calendar_drift, calendar_report, pieces_api
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.compat import docs
from jarz_social.services.studio.compat.errors import bad, not_found
from jarz_social.services.studio.compat.ids import Ids
from jarz_social.services.studio.compat.translate import misc
from jarz_social.services.studio.compat.translate import piece as piece_t
from jarz_social.services.studio.compat.translate import post as post_t
from jarz_social.services.studio.compat.translate import reference as ref_t
from jarz_social.services.studio.compat.translate import task as task_t
from jarz_social.services.studio.compat.translate._c import day, nz, utc
from jarz_social.services.studio.load import cairo_now
from jarz_social.services.studio.timefmt import iso_dt

OPEN_POST = ["Draft", "Checked", "Scheduled", "Publishing", "Failed"]
LAUNCH_STAGES = ["teasing", "live", "paused", "done"]
AD_STATES = {
	"queued": "Queued",
	"testing": "Testing",
	"winner": "Winner",
	"again": "One more round",
	"off": "Off",
	"scale": "In scale",
}


def rev() -> int:
	return int(time.time())


def _today() -> date:
	return date.fromisoformat(str(frappe.utils.nowdate())[:10])


def _q(req, key, default=""):
	return (req.query.get(key) or default) if req.query else default


def _piece_name(old_id):
	name = Ids().new(docs.PIECE, old_id)
	if not name:
		raise not_found("Piece not found.")
	return name


# ---- st/pieces, st/piece, st/gate ---------------------------------------------------------------------------------


def st_pieces(req):
	archived = 1 if _q(req, "archived") else 0
	rows = docs.rows(
		docs.PIECE, {"archived": 1} if archived else {"archived": ["!=", 1]}, order_by="modified desc"
	)
	ctx = docs.piece_context(rows)
	return {
		"pieces": [piece_t.piece_row(r, ctx) for r in rows],
		"stages": piece_t.OLD_STAGES,
		"auto": piece_t.AUTO_STAGES,
		"rev": rev(),
		"live": True,
	}


def _versions_of(piece_name, ctx):
	out = []
	for v in docs.rows(docs.VERSION, {"piece": piece_name}, order_by="version_no asc"):
		item = misc.version_item(v, ctx)
		out.append({"id": item["id"], "title": item["title"], "v": item["v"], "kind": item["kind"], "media": item["media"],
		            "status": item["status"], "outcome": v.get("review_outcome") or "", "current": bool(v.get("is_current"))})  # fmt: skip
	return out


def gate_old(wire, ctx):
	"""The old gate object from the new ``GateResult`` wire."""
	if not wire:
		return None
	return {
		"ok": bool(wire.get("ok")), "cap_hash": wire.get("caption_hash") or "", "post_id": None,
		"media_id": ctx.old("Studio Version", wire.get("version_id")) or "", "fails": list(wire.get("fails") or []),
		"checks": [{"key": c.get("key"), "label": c.get("label") or "", "ok": bool(c.get("ok")), "detail": c.get("detail") or ""} for c in wire.get("checks") or []],
	}  # fmt: skip


def st_piece(req):
	name = _piece_name(_q(req, "id"))
	doc = docs.one(docs.PIECE, name)
	ctx = docs.piece_context([doc])
	posts = docs.rows(docs.POST, {"studio_piece": name}, order_by="slot_time asc", children=False)
	ctx.posts_of = {name: [post_t.post_row(p, ctx) for p in posts]}
	ctx.versions_of = {name: _versions_of(name, ctx)}
	try:
		wire = pieces_api.piece_full(name).get("gate")
	except Exception:  # the gate is an extra; the piece still answers
		wire = None
	ctx.gate_of = {name: gate_old(wire, ctx)}
	return {"piece": piece_t.piece_full(doc, ctx)}


def st_gate(req):
	name = _piece_name(_q(req, "id"))
	ctx = docs.context()
	wire = pieces_api.piece_full(name).get("gate")
	gate = gate_old(wire, ctx) or {
		"ok": False,
		"cap_hash": "",
		"post_id": None,
		"media_id": "",
		"fails": ["No version on the piece yet."],
		"checks": [],
	}
	return {"gate": gate, "tier": "hard", "tier_why": "Every piece needs Abdelrahman's yes (approval mode 0)", "review": None,
	        "mode": int(rule_service.get_rule("approval_mode")) if _rule_exists("approval_mode") else 0, "pilot": False}  # fmt: skip


def _rule_exists(key):
	return bool(frappe.db.exists("Studio Rule", key))


# ---- calendar, posts, tasks ----------------------------------------------------------------------------------------


def _posts_ctx(posts):
	names = {
		getattr(p.get("studio_piece"), "key", p.get("studio_piece")) for p in posts if p.get("studio_piece")
	}
	pieces = (
		{r["name"]: r for r in docs.rows(docs.PIECE, {"name": ["in", sorted(names)]}, children=False)}
		if names
		else {}
	)
	ctx = docs.context()
	ctx.today = str(_today())
	ctx.piece_summary = {
		n: {"id": ctx.old(docs.PIECE, n), "title": p.get("title") or "", "fmt": p.get("format") or "", "stage": p.get("stage") or ""}
		for n, p in pieces.items()
	}  # fmt: skip
	return ctx


def _moment_row(m, ctx):
	return {
		"id": m.get("legacy_id") or m["name"], "kind": m.get("kind"), "title": nz(m.get("title")), "date": day(m.get("effective_date") or m.get("date")),
		"end_date": day(m.get("end_date")), "parent": ctx.old("Studio Moment", m.get("parent_moment")), "offset_days": m.get("offset_days"),
		"flavour_id": ctx.old("Studio Flavour", m.get("flavour")), "note": nz(m.get("note")), "archived": 1 if m.get("archived") else 0,
	}  # fmt: skip


def st_calendar(req):
	d0 = _q(req, "from") or (_today() - timedelta(days=7)).isoformat()
	d1 = _q(req, "to") or (_today() + timedelta(days=35)).isoformat()
	posts = docs.rows(
		docs.POST,
		{"slot_time": ["between", [d0 + " 00:00:00", d1 + " 23:59:59"]]},
		order_by="slot_time asc",
		children=False,
	)
	ctx = _posts_ctx(posts)
	tasks = docs.rows(
		docs.TASK, {"archived": ["!=", 1], "kind": "todo", "due": ["between", [d0, d1]]}, children=False
	)
	shoots = docs.rows(
		"Studio Shoot", {"archived": ["!=", 1], "shoot_date": ["between", [d0, d1]]}, children=False
	)
	rounds = docs.rows("Studio Round", {"archived": ["!=", 1]}, children=False)
	moments = docs.rows("Studio Moment", {"archived": ["!=", 1]}, children=False)
	return {
		"from": d0, "to": d1, "posts": [post_t.post_row(p, ctx) for p in posts], "shoots": [misc.shoot_row(s, ctx) for s in shoots],
		"rounds": [{"id": r.get("legacy_id") or r["name"], "code": r.get("round_code"), "title": nz(r.get("title")), "launch_date": day(r.get("launch_date"))} for r in rounds],
		"moments": [_moment_row(m, ctx) for m in moments], "tasks": [task_t.task_row(t, ctx) for t in tasks], "paid": [],
		"rev": rev(), "live": True,
	}  # fmt: skip


def st_posts(req):
	d0 = _q(req, "from") or (_today() - timedelta(days=1)).isoformat()
	d1 = _q(req, "to") or (_today() + timedelta(days=14)).isoformat()
	filters = {"status": ["!=", "Cancelled"]}
	if not _q(req, "all"):
		filters["slot_time"] = ["between", [d0 + " 00:00:00", d1 + " 23:59:59"]]
	posts = docs.rows(docs.POST, filters, order_by="slot_time asc", children=False)
	ctx = _posts_ctx(posts)
	out = [post_t.post_row(p, ctx) for p in posts]
	if _q(req, "missing"):
		out = [p for p in out if p["caption_missing"]]
	return {"from": d0, "to": d1, "posts": out, "rev": rev(), "live": True}


def st_posted_pieces(req):
	posts = docs.rows(docs.POST, {"status": "Published"}, order_by="published_at desc", children=False)
	ctx = docs.context()
	stories = [p["studio_version"] for p in posts if p.get("studio_channel") == "Story" and p.get("studio_version")]
	frames: dict[str, list] = {}
	if stories:
		for f in frappe.get_all(
			"Studio Version Frame",
			filters={"parent": ["in", stories], "parenttype": "Studio Version"},
			fields=["parent", "asset", "status"],
			order_by="idx asc",
			limit_page_length=0,
		):
			frames.setdefault(f["parent"], []).append(dict(f))
	return {"posted": post_t.posted_pieces(posts, frames, ctx)}


def prep(req):
	cal_id = _q(req, "cal_id")
	shoot_filter = {"legacy_cal": cal_id} if cal_id else {}
	shoots = [s["name"] for s in docs.rows("Studio Shoot", shoot_filter, children=False)] if cal_id else None
	filters = {"kind": "prep"}
	if shoots is not None:
		filters["shoot"] = ["in", shoots or ["-"]]
	ctx = docs.context()
	items = []
	for t in docs.rows(docs.TASK, filters, children=False):
		row = task_t.task_row(t, ctx)
		items.append({"id": row["id"], "cal_id": cal_id, "text": row["text"], "done": row["done"], "by": row["done_by"], "byName": "",
		              "at": row["done_at"], "created_by": "", "created_at": row["created"], "archived": row["archived"]})  # fmt: skip
	return {"items": items}


# ---- checks, drift, launches, paid, shows -----------------------------------------------------------------------


def st_checks(req):
	out = calendar_report.checks(_q(req, "days") or None)
	days = int(_q(req, "days") or 60)
	return {
		"at": out.get("at"),
		"days": days,
		"block": out.get("block", 0),
		"warn": out.get("warn", 0),
		"unread": 0,
		"items": out.get("items", []),
	}


def admin_cx_launch_guard(req):
	out = calendar_report.checks(_q(req, "days") or None)
	return {"violations": [i for i in out.get("items", []) if i.get("code") in ("R1", "R2")]}


def _flat_post(entry):
	post = entry.get("post") or {}
	slot = str(post.get("slot_time") or "")
	return {"id": post.get("id"), "kind": "post", "channel": post.get("channel"), "title": post.get("title"), "date": slot[:10],
	        "time": slot[11:16], "minutes_late": entry.get("minutes_late"), "actual": entry.get("actual")}  # fmt: skip


def st_drift(req):
	new = calendar_drift.drift(_q(req, "days") or None)
	return {
		"at": iso_dt(cairo_now()), "days": new.get("days"),
		"missing": [_flat_post(e) for e in new.get("missing", [])], "late": [_flat_post(e) for e in new.get("late", [])],
		"closed": [dict(_flat_post(e), **(e.get("actual") or {})) for e in new.get("closed", [])],
		"unplanned": [dict(u, date=str(u.get("posted_at") or "")[:10], time=str(u.get("posted_at") or "")[11:16]) for u in new.get("unplanned", [])],
		"counts": new.get("counts") or {},
	}  # fmt: skip


def st_match_candidates(req):
	d = _q(req, "date") or _today().isoformat()
	posts = docs.rows(
		docs.POST,
		{"slot_time": ["between", [d + " 00:00:00", d + " 23:59:59"]]},
		order_by="slot_time asc",
		children=False,
	)
	ctx = _posts_ctx(posts)
	return {"date": d, "slots": [post_t.post_row(p, ctx) for p in posts], "candidates": []}


def st_launches(req):
	ctx = docs.context(
		flavour_names={f["name"]: f.get("flavour_name") for f in docs.rows("Studio Flavour", children=False)}
	)
	ms = docs.rows("Studio Moment", {"kind": "launch"}, order_by="date asc")
	return {
		"launches": [misc.launch_row(m, ctx) for m in ms],
		"labels": ["old", "new"],
		"stages": LAUNCH_STAGES,
	}


def st_paid(req):
	ctx = docs.context()
	ads = [misc.ad_row(a, ctx) for a in docs.rows("Studio Ad", {"archived": ["!=", 1]}, children=False)]
	rounds = docs.rows("Studio Round", {"archived": ["!=", 1]}, children=False)
	return {
		"ads": ads, "queue": [a for a in ads if a["state"] == "queued"], "ranking": [], "round": None, "live": True,
		"rounds": [{"id": r.get("legacy_id") or r["name"], "code": r.get("round_code"), "title": nz(r.get("title")), "launch_date": day(r.get("launch_date"))} for r in rounds],
		"states": list(AD_STATES),
	}  # fmt: skip


def st_shows(req):
	ctx = docs.context()
	versions = docs.rows(docs.VERSION, children=False)
	ctx.piece_of_version = {v["name"]: ctx.old(docs.PIECE, v.get("piece")) for v in versions}
	readings = docs.rows("Studio Creative Reading")
	if _q(req, "missing"):
		read = {r.get("version") for r in readings}
		return {"missing": [{"piece_id": ctx.old(docs.PIECE, v.get("piece")), "media_id": v.get("legacy_id") or v["name"]}
		                    for v in versions if v["name"] not in read and not v.get("hidden")]}  # fmt: skip
	rows_ = [misc.shows_row(r, ctx) for r in readings if r.get("version")]
	if _q(req, "piece_id"):
		rows_ = [r for r in rows_ if r["piece_id"] == _q(req, "piece_id")]
	return {"shows": rows_}


# ---- references, rules -----------------------------------------------------------------------------------------------


def ref(req):
	ctx = docs.context()
	return {
		"refs": [ref_t.ref_row(r, ctx) for r in docs.rows("Studio Reference")],
		"comps": [ref_t.comp_row(c, ctx) for c in docs.rows("Studio Competitor")], "notes": [], "rev": rev(),
	}  # fmt: skip


def _rule_now(key):
	try:
		return rule_service.get_rule(key)
	except Exception:
		return None


def cx_rules(req):
	ctx = docs.context()
	rules = docs.rows("Studio Rule")
	out = []
	for r in rules:
		out += misc.rule_rows(r, ctx)
	return {"rules": misc.rules_map(rules, _rule_now), "rule_rows": out}


# ---- the old content system and the library ----------------------------------------------------------------------------


def _all_pieces():
	rows = docs.rows(docs.PIECE, {"archived": ["!=", 1]})
	return rows, docs.piece_context(rows)


def cx_state(req):
	rows, ctx = _all_pieces()
	shoots = docs.rows("Studio Shoot", {"archived": ["!=", 1]}, children=False)
	shots = docs.rows("Studio Shot", {"archived": ["!=", 1]})
	moments = docs.rows("Studio Moment", {"archived": ["!=", 1]})
	rules = docs.rows("Studio Rule")
	rule_rows = [r for d in rules for r in misc.rule_rows(d, ctx)]
	prep_rows = [
		task_t.task_row(t, ctx)
		for t in docs.rows(docs.TASK, {"kind": "prep", "archived": ["!=", 1]}, children=False)
	]
	flavours = docs.rows("Studio Flavour", children=False)
	return {
		"items": [piece_t.piece_row(p, ctx) for p in rows], "events": [_moment_row(m, ctx) for m in moments],
		"shoots": [misc.shoot_row(s, ctx) for s in shoots], "shots": [misc.shot_row(s, ctx) for s in shots], "prep": prep_rows,
		"flavours": [{"id": f.get("legacy_id") or f["name"], "name": f.get("flavour_name"), "status": f.get("status")} for f in flavours],
		"rules": misc.rules_map(rules, _rule_now), "rule_rows": rule_rows, "metrics": [], "trial": [], "counts": {"items": len(rows)}, "enums": {}, "rev": rev(),
	}  # fmt: skip


def admin_cx_export(req):
	rows, ctx = _all_pieces()
	return {
		"item": [piece_t.piece_row(p, ctx) for p in rows], "event": [_moment_row(m, ctx) for m in docs.rows("Studio Moment", children=False)],
		"shoot": [misc.shoot_row(s, ctx) for s in docs.rows("Studio Shoot", children=False)],
	}  # fmt: skip


def _library(ctx):
	latest = {}
	for v in docs.rows(
		"Studio Verdict", {"version": ["is", "set"]}, order_by="judged_on asc, creation asc", children=False
	):
		latest[v["version"]] = v
	ctx.verdict_of_version = latest
	items = [misc.version_item(v, ctx) for v in docs.rows(docs.VERSION)]
	items += [
		misc.asset_item(a, ctx)
		for a in docs.rows(docs.ASSET, {"archived": ["!=", 1]}, children=False)
		if a.get("kind") not in misc.STORY_KINDS
	]
	return items


def state(req):
	ctx = docs.context()
	return {
		"items": _library(ctx),
		"votes": [],
		"team": [],
		"me": {"token": True},
		"rev": rev(),
		"storyNew": 0,
		"dl": "",
	}


def admin_export(req):
	ctx = docs.context()
	stories = [
		misc.story_row(a, ctx)
		for a in docs.rows(docs.ASSET, {"kind": ["in", list(misc.STORY_KINDS)]}, children=False)
	]
	return {"items": _library(ctx), "refs": [], "people": [], "votes": [], "story": stories, "rev": rev()}


def story(req):
	ctx = docs.context()
	filters = {"kind": ["in", list(misc.STORY_KINDS)]}
	status = {"new": "New", "used": "Used", "skip": "Skipped"}.get(_q(req, "status"))
	if status:
		filters["status"] = status
	if _q(req, "cat"):
		filters["category"] = _q(req, "cat")
	if _q(req, "flavour"):
		filters["flavour"] = _q(req, "flavour")
	return {
		"items": [misc.story_row(a, ctx) for a in docs.rows(docs.ASSET, filters, children=False)],
		"rev": rev(),
	}


def admin_calkeep(req):
	ids = [s["legacy_cal"] for s in docs.rows("Studio Shoot", children=False) if s.get("legacy_cal")]
	ids += [
		p.get("legacy_id")
		for p in docs.rows(docs.POST, {"status": "Published"}, children=False)
		if p.get("legacy_id")
	]
	return {"ids": sorted(set(ids))}


def admin_st_report(req):
	raise bad(
		"The migration is finished; there is no old-table report any more. Use the Studio import report."
	)
