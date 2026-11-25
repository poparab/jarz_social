"""Logic behind the ``shoots`` endpoint group (API_CONTRACT 3.8): plan, on-set sync, ticks, notes, prep, share.

The API functions only check the role and call these. Piece restaging after a tick belongs to the lifecycle
package: ``shot_tick`` calls its single hook ``on_shot_ticked(shot)`` when that module exists.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from urllib.parse import quote

import frappe

from jarz_social.services.studio import actor, lifecycle, lookups, notify, paging, settings, tasks_api, words
from jarz_social.services.studio import shoot as shoot_rules
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.errors import (
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioValidationError,
)
from jarz_social.services.studio.staleness import check_stale
from jarz_social.services.studio.timefmt import now_iso, parse_dt
from jarz_social.services.studio.wire import shoots as wire

SHOOT_FIELDS = [
	"name", "legacy_id", "title", "shoot_date", "shoot_time", "status", "place", "people", "kit", "notes",
	"footage", "assignee", "assignee_team", "share_token", "archived", "modified",
]  # fmt: skip
SHOT_FIELDS = [
	"name", "shoot", "setup", "sort_order", "what", "len_s", "note", "ar", "en", *shoot_rules.BRIEF_FIELDS,
	"done", "done_by", "done_at", "ticked_at", "archived", "modified",
]  # fmt: skip
LINK_FIELDS = ["name", "reference", "shot", "grade", "real"]
REF_FIELDS = ["name", "title", "brand", "status", "media_type", "src_type", "image", "url", "remake"]
PIECE_FIELDS = ["name", "title", "format", "stage"]

UPDATE_FIELDS = (
	"title", "shoot_date", "shoot_time", "status", "place", "people", "kit", "notes", "footage", "assignee",
	"assignee_team",
)  # fmt: skip
TEXT_FIELDS = ("place", "people", "kit", "notes", "footage")
BRIEF_KEYS = tuple(f[len("brief_") :] for f in shoot_rules.BRIEF_FIELDS)
TEAMS = ("creators", "claude")
DONE_STATUSES = ("Done", "Skipped")

TICK_REPLAY_SECONDS = 24 * 60 * 60
PREP_PER_IP = 30  # public prep page: requests a minute per client address (API_CONTRACT 3.8)
PREP_PER_TOKEN = 60  # and a minute per token, whoever asks


def _roles() -> list[str]:
	return actor.user_roles()


def _now() -> datetime:
	"""Cairo wall time now, naive (what Frappe stores)."""
	return parse_dt(now_iso())


# ---- lookups ---------------------------------------------------------------------------------


def require_person(key, field="assignee"):
	if blank(key):
		return None
	key = str(key).strip()
	if not frappe.db.exists("Studio Person", key):
		raise StudioValidationError(f"{key} is not a person in Studio.", field=field)
	return key


def check_team(team, field="assignee_team"):
	if blank(team):
		return None
	if team not in TEAMS:
		raise StudioValidationError("assignee_team must be creators or claude.", field=field)
	return team


def notify_assigned(person, doctype, name, title, route) -> None:
	"""The ``assigned`` push to the assignee (not to the person who did the assigning)."""
	if blank(person):
		return
	user = frappe.db.get_value("Studio Person", person, "user")
	if not user or user == frappe.session.user:
		return
	notify.notify("assigned", [user], title, "", doc=(doctype, name), route=route)


def _time_value(value, field):
	if blank(value):
		return None
	if isinstance(value, time):
		return value.strftime("%H:%M:%S")
	try:
		return time.fromisoformat(str(value).strip()).strftime("%H:%M:%S")
	except ValueError:
		raise StudioValidationError(f"{field} must be a time like 09:00.", field=field) from None


def _date_value(value, field):
	if blank(value):
		return None
	try:
		return to_date(value)
	except ValueError:
		raise StudioValidationError(f"{field} must be a date like 2026-11-25.", field=field) from None


# ---- hydration -------------------------------------------------------------------------------


def _shot_context(shots) -> dict:
	"""Pieces, reference links, references and their media for a batch of shot rows, in four queries."""
	ctx = {"pieces": {}, "links": {}, "refs": {}, "media": {}}
	names = [s["name"] for s in shots]
	if not names:
		return ctx
	serves = frappe.get_all(
		"Studio Shot Piece",
		filters={"parent": ["in", names], "parenttype": "Studio Shot"},
		fields=["parent", "piece", "idx"],
		parent_doctype="Studio Shot",
		order_by="idx asc",
		limit_page_length=0,
	)
	pieces = lookups.bulk("Studio Piece", [r["piece"] for r in serves], PIECE_FIELDS)
	for r in serves:
		if r["piece"] in pieces:
			ctx["pieces"].setdefault(r["parent"], []).append(pieces[r["piece"]])
	links = frappe.get_all(
		"Studio Ref Link",
		filters=[["shot", "in", names]],
		fields=LINK_FIELDS,
		order_by="name asc",
		limit_page_length=0,
	)
	for ln in links:
		ctx["links"].setdefault(ln["shot"], []).append(ln)
	ctx["refs"] = lookups.bulk("Studio Reference", [ln["reference"] for ln in links], REF_FIELDS)
	ctx["media"] = lookups.bulk("Studio Media", [r.get("image") for r in ctx["refs"].values()], lookups.MEDIA_FIELDS)
	return ctx


def _shot_wires(shots, roles) -> list[dict]:
	ctx = _shot_context(shots)
	people = lookups.person_refs([s.get("done_by") for s in shots])
	out = []
	for s in shots:
		links = ctx["links"].get(s["name"], [])
		refs = []
		for ln in links:
			ref = ctx["refs"].get(ln["reference"])
			if ref:
				refs.append(wire.shot_ref(ln, ref, ctx["media"].get(ref.get("image"))))
		out.append(
			wire.shot(s, ctx["pieces"].get(s["name"], []), refs, links, people.get(s.get("done_by")), roles)
		)
	return out


def _shots_for(shoot_names) -> list[dict]:
	if not shoot_names:
		return []
	return frappe.get_all(
		"Studio Shot",
		filters=[["shoot", "in", list(shoot_names)], ["archived", "=", 0]],
		fields=SHOT_FIELDS,
		order_by="sort_order asc, name asc",
		limit_page_length=0,
	)


def _prep_for(shoot_names) -> list[dict]:
	if not shoot_names:
		return []
	return frappe.get_all(
		"Studio Task",
		filters=[["shoot", "in", list(shoot_names)], ["kind", "=", "prep"], ["archived", "=", 0]],
		fields=tasks_api.TASK_FIELDS,
		order_by="sort_order asc, name asc",
		limit_page_length=0,
	)


def _stats(shots, shot_wires, prep) -> dict:
	piece_ids = {p["id"] for w in shot_wires for p in w["pieces"]}
	live = [t for t in prep if not t.get("skipped")]
	return {
		"n_shots": len(shots),
		"n_done": sum(1 for s in shots if s.get("done")),
		"n_no_ref": sum(1 for w in shot_wires if not w["ref_ok"]),
		"n_pieces": len(piece_ids),
		"n_missing_brief": len(shoot_rules.shots_missing_brief(shots)),
		"prep_total": len(live),
		"prep_done": sum(1 for t in live if t.get("done")),
	}


def hydrate(rows, full, roles=None) -> list[dict]:
	"""ShootSummary (``full`` False) or Shoot (``full`` True) for each shoot row, bulk-loaded."""
	roles = _roles() if roles is None else roles
	names = [r["name"] for r in rows]
	shots_by, prep_by = {}, {}
	all_shots = _shots_for(names)
	for s in all_shots:
		shots_by.setdefault(s["shoot"], []).append(s)
	all_prep = _prep_for(names)
	for t in all_prep:
		prep_by.setdefault(t["shoot"], []).append(t)
	shot_wire_by = {}
	for w in _shot_wires(all_shots, roles):
		shot_wire_by.setdefault(w["shoot_id"], []).append(w)
	people = lookups.person_refs([r.get("assignee") for r in rows])
	me = actor.person_for_user()
	prep_wires = {}
	if full:
		prep_wires = tasks_api.task_wires(all_prep, roles, me)
	out = []
	for r in rows:
		shots, shot_wires, prep = (
			shots_by.get(r["name"], []),
			shot_wire_by.get(r["name"], []),
			prep_by.get(r["name"], []),
		)
		stats = _stats(shots, shot_wires, prep)
		assignee = people.get(r.get("assignee"))
		if not full:
			out.append(wire.shoot_summary(r, stats, assignee, roles))
			continue
		seen, pieces = set(), []
		for w in shot_wires:
			for p in w["pieces"]:
				if p["id"] not in seen:
					seen.add(p["id"])
					pieces.append(p)
		out.append(
			wire.shoot(r, stats, assignee, shot_wires, [prep_wires[t["name"]] for t in prep], pieces, roles)
		)
	return out


def _shoot_row(shoot_id) -> dict:
	rows = frappe.get_all(
		"Studio Shoot", filters={"name": shoot_id, "archived": 0}, fields=SHOOT_FIELDS, limit_page_length=1
	)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def _shoot_wire(shoot_id) -> dict:
	return hydrate([_shoot_row(shoot_id)], True)[0]


def _shot_row(shot_id) -> dict:
	rows = frappe.get_all("Studio Shot", filters={"name": shot_id}, fields=SHOT_FIELDS, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def _shot_wire(shot_id) -> dict:
	return _shot_wires([_shot_row(shot_id)], _roles())[0]


# ---- list, get, sync -------------------------------------------------------------------------


def _deleted_since(since) -> list[str]:
	gone = frappe.get_all(
		"Deleted Document",
		filters={"deleted_doctype": "Studio Shoot", "creation": [">", since]},
		fields=["deleted_name"],
		limit_page_length=0,
	)
	return [g["deleted_name"] for g in gone if g.get("deleted_name")]


def _sync_page(filters, since, limit, after, full, newest_first=False, or_filters=None) -> dict:
	"""``{items, next, deleted, server_time}``; ``server_time`` is read before the query so no change is missed."""
	server_time = now_iso()
	since_dt = None
	if not blank(since):
		try:
			since_dt = parse_dt(since)
		except ValueError:
			raise StudioValidationError(
				"modified_since must be a date and time.", field="modified_since"
			) from None
	if since_dt is not None:
		# a changed shoot is sent whatever its status or date: the app applies its own filters
		result = paging.page(
			"Studio Shoot",
			[["modified", ">", since_dt]],
			SHOOT_FIELDS,
			limit,
			after,
			order=("modified", "asc"),
		)
		live = [r for r in result["items"] if not r.get("archived")]
		deleted = [r["name"] for r in result["items"] if r.get("archived")]
		if not after:
			deleted += _deleted_since(since_dt)
		rows, nxt, deleted = live, result["next"], sorted(set(deleted))
	else:
		result = paging.page(
			"Studio Shoot",
			[["archived", "=", 0], *filters],
			SHOOT_FIELDS,
			limit,
			after,
			order=("modified", "desc" if newest_first else "asc"),
			or_filters=or_filters,
		)
		rows, nxt, deleted = result["items"], result["next"], []
	return {"items": hydrate(rows, full), "next": nxt, "deleted": deleted, "server_time": server_time}


def list_shoots(status, from_date, to_date, include_done, limit, after, modified_since) -> dict:
	filters = []
	if not blank(status):
		if status not in shoot_rules.SHOOT_STATUSES:
			raise StudioValidationError(
				"status must be one of: " + ", ".join(shoot_rules.SHOOT_STATUSES) + ".", field="status"
			)
		filters.append(["status", "=", status])
	elif not include_done:
		filters.append(["status", "not in", list(DONE_STATUSES)])
	if from_date:
		filters.append(["shoot_date", ">=", from_date])
	if to_date:
		filters.append(["shoot_date", "<=", to_date])
	return _sync_page(filters, modified_since, limit, after, full=False, newest_first=True)


def get(shoot_id) -> dict:
	return _shoot_wire(_need(shoot_id, "shoot_id"))


def sync(modified_since, from_date, limit, after) -> dict:
	"""Full shoots for the offline "On set" screen. The first sync starts ``from_date`` (default 30 days ago)."""
	filters, or_filters = [], None
	if blank(modified_since):
		start = from_date or (_now().date() - timedelta(days=30))
		or_filters = [["shoot_date", ">=", start], ["shoot_date", "is", "not set"]]
	return _sync_page(filters, modified_since, limit, after, full=True, or_filters=or_filters)


def _need(value, field):
	if blank(value):
		raise StudioValidationError(f"{field} is needed.", field=field)
	return str(value).strip()


# ---- create, update --------------------------------------------------------------------------


def create(title, shoot_date, shoot_time, place, people, kit, notes, assignee, assignee_team) -> dict:
	title = _need(title, "title")
	assignee = require_person(assignee)
	team = check_team(assignee_team)
	doc = frappe.get_doc(
		{
			"doctype": "Studio Shoot",
			"title": title,
			"status": "Idea",
			"shoot_date": shoot_date,
			"shoot_time": _time_value(shoot_time, "shoot_time"),
			"place": None if blank(place) else str(place).strip(),
			"people": None if blank(people) else str(people).strip(),
			"kit": None if blank(kit) else str(kit).strip(),
			"notes": None if blank(notes) else str(notes).strip(),
			"assignee": assignee,
			"assignee_team": team,
			"archived": 0,
		}
	)
	doc.insert(ignore_permissions=True)
	notify_assigned(
		assignee, "Studio Shoot", doc.name, words.line("note.shoot_assigned", title=title), f"/shoots/{doc.name}"
	)
	return _shoot_wire(doc.name)


def _clean_update(fields) -> dict:
	if not isinstance(fields, dict) or not fields:
		raise StudioValidationError("fields must be an object with at least one field.", field="fields")
	bad = sorted(set(fields) - set(UPDATE_FIELDS))
	if bad:
		raise StudioValidationError(
			"These fields cannot be changed here: " + ", ".join(bad) + ".", field="fields"
		)
	out = {}
	for key, value in fields.items():
		if key == "title":
			out[key] = _need(value, "title")
		elif key == "shoot_date":
			out[key] = _date_value(value, key)
		elif key == "shoot_time":
			out[key] = _time_value(value, key)
		elif key == "status":
			if value not in shoot_rules.SHOOT_STATUSES:
				raise StudioValidationError(
					"status must be one of: " + ", ".join(shoot_rules.SHOOT_STATUSES) + ".", field="status"
				)
			out[key] = value
		elif key in TEXT_FIELDS:
			out[key] = None if blank(value) else str(value).strip()
		elif key == "assignee":
			out[key] = require_person(value)
		elif key == "assignee_team":
			out[key] = check_team(value)
	return out


def update(shoot_id, fields, base_modified=None) -> dict:
	shoot_id = _need(shoot_id, "shoot_id")
	row = _shoot_row(shoot_id)
	check_stale(row.get("modified"), base_modified, lambda: _shoot_wire(shoot_id))
	values = _clean_update(fields)
	status = values.get("status", row.get("status"))
	the_date = values["shoot_date"] if "shoot_date" in values else row.get("shoot_date")
	field = "status" if "status" in values else "shoot_date"
	try:
		shoot_rules.validate_shoot(status, the_date)
		shoot_rules.assert_every_shot_has_brief(status, _shots_for([shoot_id]))
	except frappe.ValidationError as exc:
		raise StudioValidationError(_plain_message(exc), field=field) from None
	doc = frappe.get_doc("Studio Shoot", shoot_id)
	for key, value in values.items():
		setattr(doc, key, value)
	doc.save(ignore_permissions=True)
	if "assignee" in values and values["assignee"] != row.get("assignee"):
		notify_assigned(
			values["assignee"],
			"Studio Shoot",
			shoot_id,
			words.line("note.shoot_assigned", title=doc.title),
			f"/shoots/{shoot_id}",
		)
	return _shoot_wire(shoot_id)


def _plain_message(exc) -> str:
	import html
	import re

	text = re.sub(r"<br\s*/?>", " ", str(exc), flags=re.I)
	return html.unescape(re.sub(r"<[^>]+>", "", text)).strip() or "Check the value and try again."


# ---- shot cards ------------------------------------------------------------------------------


def _clean_brief(value) -> dict:
	if not isinstance(value, dict):
		raise StudioValidationError("brief must be an object.", field="brief")
	bad = sorted(set(value) - set(BRIEF_KEYS))
	if bad:
		raise StudioValidationError("The brief has no field: " + ", ".join(bad) + ".", field="brief")
	return {f"brief_{k}": (None if blank(v) else str(v).strip()) for k, v in value.items()}


def _clean_piece_ids(value) -> list[str]:
	if value is None:
		return []
	if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
		raise StudioValidationError("piece_ids must be a list of piece ids.", field="piece_ids")
	ids = [v.strip() for v in value if v.strip()]
	dup = sorted({p for p in ids if ids.count(p) > 1})
	if dup:
		raise StudioValidationError(
			"A piece can only be listed once on a shot: " + ", ".join(dup), field="piece_ids"
		)
	missing = [p for p in ids if not frappe.db.exists("Studio Piece", p)]
	if missing:
		raise StudioValidationError(
			"These pieces do not exist: " + ", ".join(missing) + ".", field="piece_ids"
		)
	return ids


def shot_set(shoot_id, shot_id, sent, base_modified=None) -> dict:
	"""``sent``: only the parameters the client sent (what, setup, len_s, ar, en, brief, piece_ids, sort_order, archived)."""
	shoot_id = _need(shoot_id, "shoot_id")
	_shoot_row(shoot_id)  # NOT_FOUND for an unknown or archived shoot
	creating = blank(shot_id)
	if creating:
		if blank(sent.get("what")):
			raise StudioValidationError("Say what the shot is.", field="what")
		doc = frappe.get_doc({"doctype": "Studio Shot", "shoot": shoot_id, "archived": 0, "done": 0})
	else:
		row = _shot_row(str(shot_id).strip())
		if row.get("shoot") != shoot_id:
			raise StudioNotFoundError()
		check_stale(row.get("modified"), base_modified, lambda: _shot_wire(row["name"]))
		doc = frappe.get_doc("Studio Shot", row["name"])
	if "what" in sent:
		doc.what = _need(sent["what"], "what")
	for key in ("setup", "ar", "en"):
		if key in sent:
			setattr(doc, key, None if blank(sent[key]) else str(sent[key]).strip())
	if "len_s" in sent:
		doc.len_s = _positive(sent["len_s"], "len_s")
	if "brief" in sent and sent["brief"] is not None:
		for key, value in _clean_brief(sent["brief"]).items():
			setattr(doc, key, value)
	if "piece_ids" in sent:
		doc.set("pieces", [{"piece": p} for p in _clean_piece_ids(sent["piece_ids"])])
	if "sort_order" in sent and sent["sort_order"] is not None:
		doc.sort_order = float(sent["sort_order"])
	elif creating:
		doc.sort_order = _next_sort_order(shoot_id)
	if "archived" in sent and sent["archived"] is not None:
		doc.archived = 1 if sent["archived"] else 0
	if creating:
		doc.insert(ignore_permissions=True)
	else:
		doc.save(ignore_permissions=True)
	return _shot_wire(doc.name)


def _positive(value, field):
	if value is None:
		return None
	try:
		n = float(value)
	except (TypeError, ValueError):
		raise StudioValidationError(f"{field} must be a number.", field=field) from None
	if n <= 0:
		raise StudioValidationError(f"{field} must be more than 0.", field=field)
	return n


def _next_sort_order(shoot_id) -> float:
	rows = frappe.get_all(
		"Studio Shot", filters={"shoot": shoot_id}, fields=["sort_order"], limit_page_length=0
	)
	return max((float(r.get("sort_order") or 0) for r in rows), default=0.0) + 1.0


# ---- ticks and notes -------------------------------------------------------------------------


def _bool_value(value):
	if isinstance(value, bool):
		return value
	text = str(value).strip().lower()
	if text in ("true", "1"):
		return True
	if text in ("false", "0"):
		return False
	return None


def _problem(code, message) -> dict:
	return {"code": code, "message": message}


def _moved_refs(returned) -> list[dict]:
	"""PieceRef dicts from whatever the hook gave back: piece ids, or rows/dicts with ``id`` or ``name``."""
	ids = []
	for item in returned or ():
		key = item if isinstance(item, str) else (item.get("id") or item.get("name"))
		if key and key not in ids:
			ids.append(key)
	rows = lookups.bulk("Studio Piece", ids, PIECE_FIELDS)
	return [wire.piece_ref(rows[i]) for i in ids if i in rows]


def _tick_key(request_id) -> str:
	return f"studio_shot_tick|{frappe.session.user}|{request_id}"


def shot_tick(ticks) -> dict:
	"""Apply each tick; one bad tick never loses the others. Last write wins by ``at`` (open point 9)."""
	if not isinstance(ticks, list) or not ticks:
		raise StudioValidationError("ticks must be a list with at least one tick.", field="ticks")
	me = actor.person_for_user()
	now = _now()
	results, touched, moved = [], [], []
	for item in ticks:
		shot_id = str(item.get("shot_id") or "").strip() if isinstance(item, dict) else ""
		try:
			changed = _apply_tick(item, shot_id, me, now)
		except _TickRefused as refused:
			results.append(wire.tick_item(shot_id, False, _problem(refused.code, str(refused))))
			continue
		results.append(wire.tick_item(shot_id, True))
		if shot_id not in touched:
			touched.append(shot_id)
		if changed is not None:
			try:
				moved += list(lifecycle.on_shot_ticked(changed) or ())
			except Exception:
				frappe.log_error(title="Studio shot tick: lifecycle hook", message=frappe.get_traceback())
	roles = _roles()
	rows = [r for r in (_safe_shot_row(s) for s in touched) if r]
	return {"results": results, "shots": _shot_wires(rows, roles), "pieces_moved": _moved_refs(moved)}


class _TickRefused(Exception):
	def __init__(self, code, message):
		super().__init__(message)
		self.code = code


def _safe_shot_row(shot_id):
	try:
		return _shot_row(shot_id)
	except StudioNotFoundError:
		return None


def _apply_tick(item, shot_id, me, now):
	"""Apply one tick. Returns the saved shot document when its state changed, else None. Raises ``_TickRefused``."""
	if not isinstance(item, dict) or not shot_id:
		raise _TickRefused("bad_tick", "A tick needs a shot_id and done.")
	done = _bool_value(item.get("done"))
	if done is None:
		raise _TickRefused("bad_tick", "done must be true or false.")
	request_id = str(item.get("request_id") or "").strip()
	if request_id and frappe.cache().get_value(_tick_key(request_id)) is not None:
		return None  # a replay of a tick that was already applied
	at = now
	if not blank(item.get("at")):
		try:
			at = min(parse_dt(item["at"]), now)  # a phone clock ahead of the server cannot win every merge
		except ValueError:
			raise _TickRefused(
				"bad_time", "at must be a date and time like 2026-11-25T14:05:00+02:00."
			) from None
	rows = frappe.get_all("Studio Shot", filters={"name": shot_id}, fields=SHOT_FIELDS, limit_page_length=1)
	if not rows or rows[0].get("archived"):
		raise _TickRefused("not_found", "This shot is no longer there.")
	row = rows[0]
	if done and blank(me):
		raise _TickRefused(
			"no_person", "Your login is not linked to a person in Studio, so a tick cannot be recorded."
		)
	changed = None
	last = row.get("ticked_at") or row.get("done_at")
	if last is not None and at < parse_dt(last):
		pass  # a later tick of the other kind already stands: the result list shows the final state
	elif bool(row.get("done")) == done:
		if last is None or at > parse_dt(last):
			frappe.db.set_value("Studio Shot", shot_id, "ticked_at", at, update_modified=False)
	else:
		doc = frappe.get_doc("Studio Shot", shot_id)
		doc.done = 1 if done else 0
		doc.done_by = me if done else None
		doc.done_at = at if done else None
		doc.ticked_at = at
		doc.save(ignore_permissions=True)
		changed = doc
	if request_id:
		frappe.cache().set_value(_tick_key(request_id), {"at": str(at)}, expires_in_sec=TICK_REPLAY_SECONDS)
	return changed


def shot_note(shot_id, note, base_modified=None) -> dict:
	shot_id = _need(shot_id, "shot_id")
	row = _shot_row(shot_id)
	check_stale(row.get("modified"), base_modified, lambda: _shot_wire(shot_id))
	doc = frappe.get_doc("Studio Shot", shot_id)
	doc.note = None if blank(note) else str(note).strip()
	doc.save(ignore_permissions=True)
	return _shot_wire(shot_id)


# ---- prep ------------------------------------------------------------------------------------


def prep_tick(task_id, done) -> dict:
	return tasks_api.prep_tick(_need(task_id, "task_id"), True if done is None else bool(done))


# ---- share -----------------------------------------------------------------------------------


def web_base() -> str:
	"""The public address of the Studio web app (Studio Settings ``web_app_url``), else the site's own."""
	try:
		base = settings.get_settings().get("web_app_url")
	except Exception:
		base = None
	if blank(base):
		try:
			base = frappe.utils.get_url()
		except Exception:
			base = ""
	return str(base or "").rstrip("/")


def _when_text(row) -> str:
	d = to_date(row.get("shoot_date"))
	if d is None:
		return ""
	text = f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"
	hhmm = wire.hhmm(row.get("shoot_time"))
	return f"{text}, {hhmm}" if hhmm else text


def share_link(shoot_id, regenerate=False) -> dict:
	shoot_id = _need(shoot_id, "shoot_id")
	row = _shoot_row(shoot_id)
	roles = _roles()
	token = row.get("share_token")
	regenerated = False
	if regenerate:
		token = shoot_rules.regenerate_share_token(roles)  # Founder only; anyone else gets NOT_PERMITTED
		regenerated = True
	elif blank(token):
		token = shoot_rules.new_share_token()
	if token != row.get("share_token"):
		doc = frappe.get_doc("Studio Shoot", shoot_id)
		doc.share_token = token
		doc.save(ignore_permissions=True)
	url = f"{web_base()}/prep/{token}"
	lines = [f"*{row.get('title') or ''}*"]
	when = _when_text(row)
	if when:
		lines.append(when)
	lines.append(f"Jar prep list: {url}")
	message = "\n".join(lines)
	return wire.share_link(url, token, message, "https://wa.me/?text=" + quote(message, safe=""), regenerated)


def _limited(key, limit) -> bool:
	"""Count this request in the current minute under ``key``; True when it is over ``limit``."""
	cache = frappe.cache()
	bucket = f"studio_prep_rl|{key}|{int(_now().timestamp() // 60)}"
	count = int(cache.get_value(bucket) or 0) + 1
	cache.set_value(bucket, count, expires_in_sec=120)
	return count > limit


def public_prep(token) -> dict:
	"""The read-only prep page for a share token: the plan and the prep list, nothing else."""
	ip = getattr(getattr(frappe, "local", None), "request_ip", None) or "unknown"
	if _limited(f"ip|{ip}", PREP_PER_IP) or _limited(f"token|{str(token)[:40]}", PREP_PER_TOKEN):
		raise frappe.RateLimitExceededError("Too many requests. Wait a moment and try again.")
	if not shoot_rules.token_looks_valid(token):
		raise StudioNotFoundError("This link does not work.")
	rows = frappe.get_all(
		"Studio Shoot",
		filters={"share_token": token, "archived": 0},
		fields=["name", "title", "shoot_date", "shoot_time", "place", "kit", "share_token"],
		limit_page_length=1,
	)
	if not rows or not shoot_rules.tokens_match(token, rows[0].get("share_token")):
		raise StudioNotFoundError("This link does not work.")
	prep = [t for t in _prep_for([rows[0]["name"]]) if not t.get("skipped")]
	return wire.public_prep(rows[0], prep)
