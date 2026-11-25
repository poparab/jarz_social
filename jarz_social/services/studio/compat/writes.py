"""The old POST paths that scripts call, translated onto the new write door (``service_*`` and the plain services).

A handler turns the old body into the arguments of one new service function and answers in the old success shape.
What the new system keeps from a script (approve, send back, rate, stage by hand, delete, mark posted, tick a task)
answers with ``errors.refused`` naming the new way; nothing here ever succeeds without doing what it says.
"""

from __future__ import annotations

import time
import uuid
from datetime import date, datetime

import frappe

from jarz_social.migrate.transform.versions import asset_kind
from jarz_social.services.studio import (
	assets_api,
	service_bulk,
	service_content,
	service_plan,
	service_post,
	service_review,
	tasks_api,
	versions_api,
)
from jarz_social.services.studio.compat import docs, media_link
from jarz_social.services.studio.compat.errors import CompatError, bad, not_found, refused
from jarz_social.services.studio.compat.ids import Ids
from jarz_social.services.studio.compat.reads import gate_old
from jarz_social.services.studio.compat.translate import reference as ref_t
from jarz_social.services.studio.errors import StudioGateError

TEAMS = ("creators", "claude")
READ_WINDOWS = {"72h": "72h"}


def rev() -> int:
	return int(time.time())


def body(req, kind=dict):
	data = req.body
	if not isinstance(data, kind):
		raise bad("Send a JSON body." if kind is dict else "Send a JSON list.")
	return data


def owner_args(owner) -> tuple[str | None, str | None]:
	"""Old ``owner`` text to ``(assignee, assignee_team)``."""
	owner = (owner or "").strip() if isinstance(owner, str) else owner
	if not owner:
		return None, None
	return (None, owner) if owner in TEAMS else (owner, None)


def _need_new(doctype, old_id, label):
	name = Ids().new(doctype, old_id)
	if not name:
		raise not_found(f"{label} not found." if not old_id else f"{label} {old_id} not found.")
	return name


def _dropped(exc: StudioGateError) -> dict:
	"""An old guarded write that adds a rule problem was rolled back and answered 200 with ``dropped``."""
	frappe.db.rollback()
	return {
		"dropped": True,
		"warn": [p.get("message", "") for p in (exc.problems or [])] or [exc.message],
		"rev": rev(),
	}


# ---- st/post/set -----------------------------------------------------------------------------------------------


def st_post_set(req):
	d = body(req)
	if d.get("status") in ("posted", "skipped"):
		raise refused(
			"Marking a post posted or skipped",
			"Use Mark posted or Won't post on the post in the Studio app (Calendar), or let the reconcile job match the real post.",
		)
	name = _need_new("Social Post", d.get("id"), "Post") if d.get("id") else None
	existing = frappe.db.get_value("Social Post", name, "slot_time") if name else None
	slot = None
	if d.get("date") or d.get("time") or not name:
		old = str(existing or "").replace("T", " ")
		date_s = str(d.get("date") or old[:10] or "")[:10]
		if not date_s and not name:
			raise bad("A new post needs a date.")
		slot = datetime.fromisoformat(
			f"{date_s} {(str(d.get('time') or '') or old[11:16] or '12:00')[:5]}:00"
		)
	piece = _need_new("Studio Piece", d["piece_id"], "Piece") if d.get("piece_id") else None
	assignee, team = owner_args(d.get("owner")) if "owner" in d else (None, None)
	try:
		out = service_post.post_set(
			name,
			piece,
			None,
			d.get("channel"),
			slot,
			d.get("caption"),
			None,
			d.get("post_how"),
			assignee,
			team,
			d.get("note"),
			None,
		)
	except StudioGateError as exc:
		return _dropped(exc)
	post = out.get("post") or {}
	return {
		"id": Ids().old("Social Post", post.get("id")),
		"warnings": [_w(w) for w in out.get("warnings") or []],
		"rev": rev(),
	}


def _w(w):
	return w if isinstance(w, str) else (w.get("message") or str(w))


# ---- st/read/set -------------------------------------------------------------------------------------------------


def st_read_set(req):
	d = body(req)
	win = d.get("win")
	if win != "72h":
		raise refused(
			"A day-4 or day-7 ad read",
			"The system pulls ad numbers from Meta itself; there is nothing to file by hand.",
		)
	post = _need_new("Social Post", d.get("post_id"), "Post")
	sent = {
		"hold3_pct": _num(d.get("hold3")), "avg_watch_s": _num(d.get("watch")), "reel_len_s": _num(d.get("len")),
		"sends": _int(d.get("sends")), "reach": _int(d.get("reach")), "views": _int(d.get("views")),
	}  # fmt: skip
	service_post.read_file(post, "72h", sent)
	return {"ok": True, "rev": rev()}


def _num(v):
	return None if v in (None, "") else float(v)


def _int(v):
	return None if v in (None, "") else int(float(v))


# ---- tasks ---------------------------------------------------------------------------------------------------------


def st_task_set(req):
	d = body(req)
	if d.get("id"):
		raise refused(
			"Editing or ticking a task",
			"Tasks are ticked and changed in the Studio app (Today) by the person they belong to.",
		)
	if (d.get("kind") or "todo") != "todo":
		raise refused(
			"A story or prep task",
			"Story slots are story pieces now (add the piece in the app); prep steps go on the shoot (cx/prep/add).",
		)
	assignee, team = owner_args(d.get("owner"))
	piece = _need_new("Studio Piece", d["piece_id"], "Piece") if d.get("piece_id") else None
	shoot = _need_new("Studio Shoot", d["shoot_id"], "Shoot") if d.get("shoot_id") else None
	post = _need_new("Social Post", d["post_id"], "Post") if d.get("post_id") else None
	due = date.fromisoformat(str(d["due"])[:10]) if d.get("due") else None
	out = service_plan.task_create(
		d.get("text"), assignee, team, due, _time(d.get("time")), piece, shoot, post, d.get("note")
	)
	return {"id": Ids().old("Studio Task", out.get("id")), "warnings": [], "rev": rev()}


def _time(v):
	from datetime import time as dtime

	return dtime.fromisoformat(str(v)[:5]) if v else None


def st_task_media(req):
	raise refused(
		"Attaching a file to a story task",
		"Story slots are story pieces now: add a version with the file to the story piece in the app.",
	)


# ---- pieces ------------------------------------------------------------------------------------------------------

PIECE_DIRECT = (
	"title",
	"title_ar",
	"use",
	"series",
	"persona",
	"situation",
	"layer",
	"route",
	"lane",
	"batch",
	"own_text",
	"ad_copy",
	"note",
	"why",
	"no_flavour",
)
SCRIPT_KEYS = {
	"script_len": "length", "script_opening": "opening", "script_screen_ar": "screen_ar", "script_screen_en": "screen_en",
	"script_block": "block", "script_holds": "holds", "script_notes": "notes",
}  # fmt: skip
IGNORED = ("flag", "score", "key", "created", "updated", "id")


def piece_fields(old: dict, creating: bool = False) -> tuple[dict, list[str]]:
	"""``(fields for piece_upsert, warnings)`` from an old ``set`` object. Refuses what the new system forbids."""
	fields, warn, script = {}, [], {}
	for k, v in old.items():
		if k in PIECE_DIRECT:
			fields[k] = v
		elif k == "level":
			fields["level"] = int(v) if str(v or "").strip() else None
		elif k == "fmt":
			fields["format"] = v
		elif k == "flavours":
			fields["flavour_ids"] = list(v or [])
		elif k == "launch_id":
			fields["launch_id"] = v or None
		elif k == "owner":
			a, t = owner_args(v)
			if a:
				fields["assignee"] = a
			elif t:
				fields["assignee_team"] = t
		elif k == "team":
			if v and "assignee" not in fields and "assignee_team" not in fields:
				fields["assignee_team"] = v
		elif k in SCRIPT_KEYS:
			script[SCRIPT_KEYS[k]] = (
				[x.strip() for x in str(v or "").splitlines() if x.strip()]
				if k == "script_holds"
				else (v or None)
			)
		elif k == "stage":
			raise refused(
				"Setting a stage by hand",
				"A piece moves by itself as the gate passes; use Move in the Studio app, or Approve (Abdelrahman).",
			)
		elif k == "archived":
			raise refused("Archiving a piece", "Park or archive the piece in the Studio app.")
		elif k in ("parked", "parked_by", "parked_at"):
			raise refused("Parking a piece", "Use Park in the Studio app.")
		elif k in IGNORED:
			warn.append(f"{k} is kept by the Studio itself and was not changed")
		else:
			raise bad(f"{k} is not a piece field the Studio can set from a script.")
	if script:
		fields["script"] = script
	return fields, warn


def _upsert(piece_id, source_key, fields):
	try:
		return service_content.piece_upsert(piece_id, source_key, fields)
	except StudioGateError as exc:
		raise CompatError(400, " ".join(p.get("message", "") for p in exc.problems or []) or exc.message)


def st_piece_add(req):
	d = body(req)
	old = {k: v for k, v in d.items() if k not in ("stage",)}
	if d.get("stage") not in (None, "", "Idea"):
		raise refused("Setting a stage by hand", "A new piece starts at Idea and moves by itself.")
	if not str(d.get("title") or "").strip():
		raise bad("A piece needs a title.")
	old.setdefault("fmt", "reel")
	fields, _warn = piece_fields(old, creating=True)
	out = _upsert(None, "compat-" + uuid.uuid4().hex[:12], fields)
	return {"id": Ids().old("Studio Piece", out.get("id")), "warnings": [], "rev": rev()}


def st_piece_set(req):
	d = body(req)
	name = _need_new("Studio Piece", d.get("id"), "Piece")
	fields, warn = piece_fields(d.get("set") or {})
	if fields:
		_upsert(name, None, fields)
	return {"warnings": warn, "rev": rev()}


def st_piece_approve(req):
	raise refused(
		"Approving a piece", "Only Abdelrahman approves, with Approve in the Studio app (Inbox > To approve)."
	)


def st_piece_version(req):
	d = body(req)
	piece = _need_new("Studio Piece", d.get("id"), "Piece")
	version = Ids().new("Studio Version", d.get("media_id"))
	if version and frappe.db.get_value("Studio Version", version, "piece") == piece:
		if d.get("remove"):
			raise refused("Taking a version off a piece", "Hide or withdraw the version in the Studio app.")
		return {"rev": rev()}
	raise refused(
		"Attaching a file by its old Review Room id",
		"Add the version with its media ids (media upload, then service.version_add); this file is not a version of this piece in the Studio.",
	)


def st_verdict_add(req):
	d = body(req)
	piece = _need_new("Studio Piece", d.get("id"), "Piece")
	j = d.get("judge")
	if not isinstance(j, dict) or not j.get("verdict"):
		return {"rev": rev()}  # the old call ignored an empty judge
	phase = j.get("phase") or "final"
	version = Ids().new("Studio Version", j.get("media_id")) if j.get("media_id") else None
	if phase == "final" and not version:
		version = frappe.db.get_value("Studio Piece", piece, "current_version")
	judged = j.get("at") or date.today().isoformat()
	service_review.verdict_add(
		piece, version, phase, str(j["verdict"]).upper(), j.get("sell"), j.get("pct"), j.get("conf") or None,
		date.fromisoformat(str(judged)[:10]), j.get("why"), j.get("stops"), j.get("fixes") or [], j.get("batch"),
	)  # fmt: skip
	return {"rev": rev()}


# ---- shows and the gate ------------------------------------------------------------------------------------------


def st_admin_shows(req):
	d = body(req)
	items = d.get("items")
	if not isinstance(items, list) or not items:
		raise bad("Send items as a list.")
	ids = Ids()
	resolved = []
	for it in items:
		if not isinstance(it, dict) or not isinstance(it.get("shows"), dict):
			raise bad("Each item is {piece_id, media_id, shows}.")
		mid = it.get("media_id")
		version = ids.new("Studio Version", mid)
		asset = None if version else ids.new("Studio Asset", mid)
		if not version and not asset:
			raise bad(f"No such file in the Review Room or the story inbox: {mid}.")
		resolved.append((version, asset, it["shows"]))
	for version, asset, shows in resolved:
		service_review.creative_reading_set(version, asset, shows)
	return {"stored": len(resolved), "warnings": [], "rev": rev()}


def st_gate_attest(req):
	d = body(req)
	piece = _need_new("Studio Piece", d.get("id"), "Piece")
	checks = []
	raw = d.get("checks")
	if isinstance(raw, dict):
		raw = [dict(v if isinstance(v, dict) else {"ok": v}, key=k) for k, v in raw.items()]
	for c in raw or []:
		if not isinstance(c, dict):
			raise bad("checks is a list of {key, ok, detail}.")
		checks.append(
			{"check_key": c.get("check_key") or c.get("key"), "ok": c.get("ok"), "detail": c.get("detail")}
		)
	out = service_review.gate_attest(piece, None, None, checks)
	return {"gate": gate_old(out, docs.context()), "rev": rev()}


# ---- Today lines ---------------------------------------------------------------------------------------------------


def admin_today(req):
	d = body(req)
	lines = [
		{k: v for k, v in {"key": ln.get("key"), "level": ln.get("level"), "text": ln.get("text"),
		                   "owner_name": ln.get("owner_name") or ln.get("owner"), "ids": ln.get("ids")}.items() if v is not None}
		for ln in (d.get("lines") or []) if isinstance(ln, dict)
	]  # fmt: skip
	out = service_bulk.signals_write(
		d.get("src"),
		date.fromisoformat(str(d.get("date"))[:10]) if d.get("date") else None,
		d.get("section"),
		lines,
	)
	return dict(out, rev=rev())


# ---- references --------------------------------------------------------------------------------------------------


def _summary(out) -> dict:
	return {
		"added": out.get("created", 0),
		"updated": out.get("updated", 0),
		"skipped": out.get("skipped", []),
	}


def admin_ref_upsert(req):
	d = body(req)
	result = {"added": 0, "updated": 0, "comps": 0, "skipped": []}
	comps = [ref_t.comp_in(c)[0] for c in d.get("comps") or []]
	refs = [ref_t.ref_in(r)[0] for r in d.get("refs") or []]
	if comps:
		out = service_bulk.competitors_upsert(comps)
		result["comps"] = out["created"] + out["updated"]
		result["skipped"] += out["skipped"]
	if refs:
		out = service_bulk.references_upsert(refs)
		result["added"], result["updated"] = out["created"], out["updated"]
		result["skipped"] += out["skipped"]
	return result


def ref_add(req):
	d = body(req)
	url = str(d.get("url") or "").strip()
	if not url:
		raise bad("A reference needs a url.")
	rid = "ref-" + uuid.uuid5(uuid.NAMESPACE_URL, url).hex[:12]
	item = {"id": rid, "url": url, "title": d.get("title") or url[:140]}
	if d.get("brand"):
		item["brand"] = d["brand"]
	out = service_bulk.references_upsert([item])
	if out["skipped"]:
		raise bad(out["skipped"][0]["reason"])
	return {"ref": {"id": rid, "url": url}, "added": out["created"], "rev": rev()}


def ref_update(req):
	d = body(req)
	rid = d.get("id")
	if not rid:
		raise bad("Send the reference id.")
	if d.get("status") or d.get("note") or d.get("made") is not None:
		raise refused(
			"A reference's status, notes and remakes",
			"A person sets them in the Studio app (References); scripts may only fill the fields the intake owns.",
		)
	item, left = ref_t.ref_in(dict(d.get("set") or {}, id=rid))
	if len(item) > 1:
		out = service_bulk.references_upsert([item])
		if out["skipped"]:
			raise bad(out["skipped"][0]["reason"])
	return {"ok": True, "ignored": left, "rev": rev()}


def admin_ref_note(req):
	raise refused(
		"A reference analysis note",
		"Write it as a report with service.report_add (a title, a date and an https link).",
	)


def admin_ref_delete(req):
	raise refused(
		"Deleting references", "Drop a reference in the Studio app (References); nothing is deleted any more."
	)


def admin_cx_ref_feas(req):
	d = body(req)
	items = []
	for it in d.get("items") or []:
		new, _left = ref_t.ref_in(
			{
				"id": it.get("id"),
				**{k: it[k] for k in ("feas", "feas_block", "feas_by", "feas_make") if k in it},
			}
		)
		items.append(new)
	out = service_bulk.references_upsert(items) if items else {"created": 0, "updated": 0, "skipped": []}
	return {"updated": out["created"] + out["updated"], "skipped": len(out["skipped"])}


# ---- the old library (Review Room items) ---------------------------------------------------------------------------------

PATCH_VERDICT = {"verdict", "verdictWhy", "sell", "pct"}
# Old item field -> the field a locked version may still change (versions.LOCK_FREE_FIELDS). ``tags`` replaces the whole
# list, as the old patch did (the old export already showed tags and xtags merged).
PATCH_META = {"hide": "hidden", "tags": "tags", "xnote": "team_note", "note": "rate_prompt", "theme": "theme", "route": "ad_route"}
PATCH_ASSET_META = {"hide": "hidden", "tags": "tags", "theme": "theme"}
ROUTE_OLD = {"ads": "ads + feed", "library": None, "": None}


def _meta(sets: dict, allowed: dict) -> dict:
	out = {}
	for old, field in allowed.items():
		if old not in sets:
			continue
		v = sets[old]
		if old == "hide":
			v = bool(v) and str(v).lower() not in ("0", "false")
		elif old == "route":
			v = ROUTE_OLD.get(v, v)
		elif old == "tags":
			v = list(v) if isinstance(v, (list, tuple)) else v
		out[field] = v
	return out


def _items_piece(it, ids) -> str | None:
	"""The piece an old item belongs to: its ``piece_id``, or the piece of the group it is a version of. ``None`` is a
	loose library item (no piece named, and no group other than the item's own id)."""
	piece_old = it.get("piece_id") or it.get("piece")
	if piece_old:
		piece = ids.new("Studio Piece", piece_old)
		if not piece:
			raise bad(f"{it.get('id')}: piece {piece_old} not found.")
		return piece
	group = it.get("group")
	if group:
		piece = frappe.db.get_value("Studio Version", {"legacy_group": group}, "piece")
		if piece:
			return piece
		if group != it.get("id"):
			raise bad(
				f"{it.get('id')}: say which piece this file belongs to (piece_id); the Studio keeps every version on a piece."
			)
	return None


def _loose_asset(it, media) -> None:
	"""An old item with no piece is a library item: one Studio Asset per file (the importer's rule, same kind mapping)."""
	title = str(it.get("title") or it.get("id"))
	kind = asset_kind(it)
	for n, media_id in enumerate(media):
		legacy = it["id"] if n == 0 else f"{it['id']}#{n}"
		if frappe.db.exists("Studio Asset", {"legacy_id": legacy}) or frappe.db.exists(
			"Studio Asset", {"media": media_id, "archived": ["!=", 1]}
		):
			continue  # posted before: the same batch sent again changes nothing
		made = assets_api.create(
			media_id, kind, title if n == 0 else f"{title} ({n + 1})", None, None, it.get("tags") or [], it.get("theme"),
			it.get("note"), None,
		)  # fmt: skip
		frappe.db.set_value("Studio Asset", made["id"], "legacy_id", legacy)


def admin_items(req):
	items = body(req, list)
	ids = Ids()
	plan = []
	for it in items:
		if not isinstance(it, dict) or not str(it.get("id") or "").strip():
			raise bad(f"bad id {it.get('id') if isinstance(it, dict) else it}")
		plan.append((it, _items_piece(it, ids), media_link.plan(it.get("id"), it.get("media"))))
	for it, piece, specs in plan:
		media = [media_link.ensure(s) for s in specs]
		if not piece:
			_loose_asset(it, media)
			continue
		kind = {"image": "static"}.get(it.get("kind"), it.get("kind") or "video")
		service_review.version_add(piece, kind, media, None, None, it.get("title"), None, None, None, None)
	return {"ok": True, "count": len(items)}


def admin_patch(req):
	d = body(req)
	ids = Ids()
	plan = []
	for it in d.get("items") or []:
		version = ids.new("Studio Version", it.get("id"))
		asset = None if version else ids.new("Studio Asset", it.get("id"))
		if not version and not asset:
			raise not_found(f"File {it.get('id')} not found.")
		sets = it.get("set") or {}
		allowed = PATCH_META if version else PATCH_ASSET_META
		extra = sorted(set(sets) - set(allowed) - (PATCH_VERDICT | {"shows"} if version else set()))
		if extra:
			raise refused(
				"Changing " + ", ".join(extra) + " on a file",
				"Rating windows, status and everything about review are set in the Studio app; a script may set hide, tags, notes, theme and route, add a verdict or a reading.",
			)
		plan.append((version or asset, sets, bool(version)))
	for target, sets, is_version in plan:
		meta = _meta(sets, PATCH_META if is_version else PATCH_ASSET_META)
		if meta:
			(versions_api.set_meta if is_version else assets_api.update)(target, meta)
		if not is_version:
			continue
		version = target
		piece = frappe.db.get_value("Studio Version", version, "piece")
		if sets.get("verdict"):
			service_review.verdict_add(
				piece, version, "final", str(sets["verdict"]).upper(), sets.get("sell"), sets.get("pct"), None, date.today(),
				sets.get("verdictWhy"), None, [], None,
			)  # fmt: skip
		if isinstance(sets.get("shows"), dict):
			service_review.creative_reading_set(version, None, sets["shows"])
	return {"ok": True, "patched": len(plan), "rev": rev()}


def admin_status(req):
	"""Open or close a file for rating: the one thing the old handler did (``rating_open`` of the Version or the Asset).
	Hiding and withdrawing a file are not this call; they are set in the Studio app."""
	d = body(req)
	status = d.get("status")
	if status not in ("open", "closed"):
		raise bad("status must be open or closed")
	ids = Ids()
	version = ids.new("Studio Version", d.get("item"))
	if version:
		versions_api.set_meta(version, {"rating_open": status == "open"})
		return {"ok": True}
	asset = ids.new("Studio Asset", d.get("item"))
	if asset:
		assets_api.update(asset, {"rating_open": status == "open"})
		return {"ok": True}
	raise not_found(f"File {d.get('item')} not found.")


def admin_delete(req):
	raise refused(
		"Deleting files", "Nothing is deleted any more: hide or withdraw the file in the Studio app."
	)


def story_update(req):
	d = body(req)
	asset = _need_new("Studio Asset", d.get("id"), "Story file")
	if d.get("status"):
		raise refused(
			"Marking a story file used or skipped",
			"Use Mark used in the Studio app (Assets); it counts the use.",
		)
	changes = {}
	for old, new in (("cat", "category"), ("flavour", "flavour_id"), ("note", "note")):
		if old in d:
			changes[new] = d[old] or None
	if changes:
		from jarz_social.services.studio import assets_api

		assets_api.update(asset, changes)
	return {"item": {"id": d.get("id"), "status": "new"}, "rev": rev()}


# ---- the old content system (cx) ---------------------------------------------------------------------------------------------


def cx_item_add(req):
	d = body(req)
	sets = dict(d.get("set") or {})
	if not str(sets.get("title") or "").strip():
		raise bad("An item needs a title.")
	sets.setdefault("fmt", "reel")
	fields, _w2 = piece_fields(sets, creating=True)
	out = _upsert(None, "compat-" + uuid.uuid4().hex[:12], fields)
	return {"item": {"id": Ids().old("Studio Piece", out.get("id"))}, "rev": rev()}


def cx_item_update(req):
	d = body(req)
	name = _need_new("Studio Piece", d.get("id"), "Item")
	fields, _w2 = piece_fields(d.get("set") or {})
	if fields:
		_upsert(name, None, fields)
	return {"item": {"id": d.get("id")}, "rev": rev()}


def admin_cx_items(req):
	d = body(req)
	out = []
	for it in d.get("items") or []:
		key = it.get("key") or it.get("id")
		if not key:
			raise bad("Each item needs a key.")
		fields, _w2 = piece_fields({k: v for k, v in it.items() if k not in ("key", "id")}, creating=True)
		fields.setdefault("format", "reel")
		fields.setdefault("title", key)
		piece = Ids().new("Studio Piece", it.get("id")) if it.get("id") else None
		res = _upsert(piece, None if piece else key, fields)
		out.append({"id": Ids().old("Studio Piece", res.get("id")), "key": key})
	return {"items": out, "rev": rev()}


SHOOT_MAP = {
	"title": "title",
	"date": "shoot_date",
	"time": "shoot_time",
	"place": "place",
	"people": "people",
	"kit": "kit",
	"notes": "notes",
	"status": "status",
}
SHOT_MAP = {
	"text": "what",
	"what": "what",
	"setup": "setup",
	"ar": "ar",
	"en": "en",
	"len_s": "len_s",
	"ord": "sort_order",
	"brief": "brief",
}


def shoot_fields(old: dict) -> dict:
	out = {}
	for k, v in old.items():
		if k in SHOOT_MAP:
			out[SHOOT_MAP[k]] = v.lower().capitalize() if k == "status" and isinstance(v, str) else v
		elif k == "owner":
			a, t = owner_args(v)
			if a:
				out["assignee"] = a
			elif t:
				out["assignee_team"] = t
		elif k in ("cal_id", "key", "id", "archived"):
			continue
		else:
			raise bad(f"{k} is not a shoot field the Studio can set from a script.")
	return out


def _shoot_out(wire):
	return {"shoot": {"id": Ids().old("Studio Shoot", (wire or {}).get("id"))}, "rev": rev()}


def cx_shoot_add(req):
	d = body(req)
	fields = shoot_fields(d.get("set") or {})
	if not fields.get("title"):
		raise bad("A shoot needs a title.")
	return _shoot_out(service_plan.shoot_upsert(None, "compat-" + uuid.uuid4().hex[:12], fields, []))


def cx_shoot_update(req):
	d = body(req)
	name = _need_new("Studio Shoot", d.get("id"), "Shoot")
	return _shoot_out(service_plan.shoot_upsert(name, None, shoot_fields(d.get("set") or {}), []))


def cx_shoot_archive(req):
	d = body(req)
	name = _need_new("Studio Shoot", d.get("id"), "Shoot")
	return _shoot_out(service_plan.shoot_upsert(name, None, {"status": "Skipped"}, []))


def admin_cx_shoots(req):
	d = body(req)
	out = []
	for s in d.get("shoots") or []:
		key = s.get("key") or s.get("id")
		if not key:
			raise bad("Each shoot needs a key.")
		fields = shoot_fields({k: v for k, v in s.items() if k not in ("key", "id", "shots")})
		fields.setdefault("title", key)
		wire = service_plan.shoot_upsert(
			Ids().new("Studio Shoot", s.get("id")) if s.get("id") else None,
			None if s.get("id") else key,
			fields,
			[],
		)
		out.append({"id": Ids().old("Studio Shoot", wire.get("id")), "key": key})
	return {"shoots": out, "rev": rev()}


def _shot_card(old: dict) -> dict:
	card = {}
	for k, v in old.items():
		if k in SHOT_MAP:
			card[SHOT_MAP[k]] = v
		elif k in ("item_id", "piece_id"):
			p = Ids().new("Studio Piece", v)
			if p:
				card["piece_ids"] = [p]
		elif k == "note":
			raise refused("A shot note", "Notes on a shot are written in the Studio app on the shoot day.")
		elif k in ("shoot_id", "id", "done", "done_at"):
			continue
		else:
			raise bad(f"{k} is not a shot field the Studio can set from a script.")
	return card


def cx_shot_add(req):
	d = body(req)
	shoot = _need_new("Studio Shoot", d.get("shoot_id"), "Shoot")
	card = _shot_card({k: v for k, v in d.items() if k != "shoot_id"})
	if not card.get("what"):
		raise bad("A shot needs its text.")
	before = {
		r["name"]
		for r in frappe.get_all("Studio Shot", filters={"shoot": shoot}, fields=["name"], limit_page_length=0)
	}
	service_plan.shoot_upsert(shoot, None, {}, [card])
	new = [
		r["name"]
		for r in frappe.get_all("Studio Shot", filters={"shoot": shoot}, fields=["name"], limit_page_length=0)
		if r["name"] not in before
	]
	shot = (
		new[0] if new else frappe.db.get_value("Studio Shot", {"shoot": shoot, "what": card["what"]}, "name")
	)
	return {"shot": {"id": Ids().old("Studio Shot", shot)}, "rev": rev()}


def cx_shot_update(req):
	d = body(req)
	shot = _need_new("Studio Shot", d.get("id"), "Shot")
	shoot = frappe.db.get_value("Studio Shot", shot, "shoot")
	sets = dict(d.get("set") or {})
	if "done" in sets:
		raise refused("Ticking a shot", "Shots are ticked in the Studio app on the shoot day.")
	card = _shot_card(sets)
	card["shot_id"] = shot
	service_plan.shoot_upsert(shoot, None, {}, [card])
	return {"shot": {"id": d.get("id")}, "rev": rev()}


def cx_prep_add(req):
	d = body(req)
	shoot = _need_new("Studio Shoot", d.get("shoot_id"), "Shoot")
	if not str(d.get("text") or "").strip():
		raise bad("A prep step needs text.")
	assignee, team = owner_args(d.get("own"))
	tasks_api.task_create(
		{"text": d["text"], "kind": "prep", "shoot_id": shoot, "assignee": assignee, "assignee_team": team}
	)
	return {"rev": rev()}


def cx_rule_add(req):
	d = body(req)
	s = d.get("set") or {}
	if not s.get("key") or s.get("value") is None:
		raise bad("A rule needs a key and a value.")
	valid = date.fromisoformat(str(s.get("valid_from") or date.today().isoformat())[:10])
	service_plan.rule_set(s["key"], float(s["value"]), valid, s.get("note"))
	return {"ok": True, "rev": rev()}


def cx_rule_archive(req):
	raise refused(
		"Archiving a rule value",
		"Set the rule again with a new date in Studio Settings; a dated value is replaced, never archived.",
	)


def cx_event_refuse(req):
	raise refused(
		"Changing a calendar moment or event",
		"Moments (launches, hero windows) are changed in the Studio app (Settings > Moments) by Abdelrahman.",
	)


def cal_update(req):
	raise refused(
		"Moving or ticking a calendar slot",
		"Move a post in the Studio app (Calendar); a script sets a slot with st/post/set (date and time).",
	)


def admin_cx_metrics(req):
	raise refused(
		"Writing metrics by hand",
		"Results come from the system's own Meta and TikTok pull; a 72-hour read goes through st/read/set.",
	)


def admin_st_build(req):
	raise refused(
		"Rebuilding the Studio from the old tables",
		"The migration is finished; nothing is rebuilt from the old tables.",
	)


def admin_st_review_tick(req):
	raise refused(
		"Running the veto timer",
		"Approval is Abdelrahman's Approve in the Studio app; there is no veto window to run.",
	)
