"""Logic behind the one-off Task endpoints (``today.tasks``, ``task_create``, ``task_update``, ``task_tick``) and the
shoot prep tick (``shoots.prep_tick``). API_CONTRACT 3.2 and 3.8; DATA_MODEL 6.4.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import actor, lookups, notify, paging, words
from jarz_social.services.studio import shoot as shoot_rules
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioValidationError,
)
from jarz_social.services.studio.staleness import check_stale
from jarz_social.services.studio.timefmt import now_iso, parse_dt
from jarz_social.services.studio.wire import shoots as wire

TASK_FIELDS = [
	"name", "kind", "text", "assignee", "assignee_team", "due", "due_time", "done", "skipped", "done_by",
	"done_at", "shoot", "piece", "post", "note", "sort_order", "archived", "modified",
]  # fmt: skip
UPDATE_FIELDS = (
	"text",
	"assignee",
	"assignee_team",
	"due",
	"due_time",
	"note",
	"sort_order",
	"piece_id",
	"shoot_id",
	"post_id",
)
LINK_TARGETS = {
	"piece_id": ("piece", "Studio Piece"),
	"shoot_id": ("shoot", "Studio Shoot"),
	"post_id": ("post", "Social Post"),
}
STATUSES = ("open", "done", "all")


def _roles() -> list[str]:
	return actor.user_roles()


def task_wires(rows, roles=None, me=None) -> dict:
	"""``{task name: Task}`` for the rows, people looked up in one query."""
	roles = _roles() if roles is None else roles
	people = lookups.person_refs([r.get("assignee") for r in rows] + [r.get("done_by") for r in rows])
	return {
		r["name"]: wire.task(r, people.get(r.get("assignee")), people.get(r.get("done_by")), roles, me)
		for r in rows
	}


def task_list(rows, roles=None, me=None) -> list[dict]:
	"""``[Task]`` in the order of ``rows``."""
	wires = task_wires(rows, roles, me)
	return [wires[r["name"]] for r in rows]


def _row(task_id) -> dict:
	rows = frappe.get_all(
		"Studio Task", filters={"name": task_id, "archived": 0}, fields=TASK_FIELDS, limit_page_length=1
	)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def task_wire(task_id) -> dict:
	row = _row(task_id)
	return task_wires([row], _roles(), actor.person_for_user())[row["name"]]


def _need(value, field):
	if blank(value):
		raise StudioValidationError(f"{field} is needed.", field=field)
	return str(value).strip()


def _person(key, field="assignee"):
	if blank(key):
		return None
	key = str(key).strip()
	if not frappe.db.exists("Studio Person", key):
		raise StudioValidationError(f"{key} is not a person in Studio.", field=field)
	return key


def _team(team):
	if blank(team):
		return None
	if team not in ("creators", "claude"):
		raise StudioValidationError("assignee_team must be creators or claude.", field="assignee_team")
	return team


def _target(field, value):
	"""The linked object's name; NOT_FOUND when it does not exist."""
	if blank(value):
		return None
	doctype = LINK_TARGETS[field][1]
	if not frappe.db.exists(doctype, str(value).strip()):
		raise StudioNotFoundError(f"{str(value).strip()} is not there.")
	return str(value).strip()


def _time(value, field):
	if blank(value):
		return None
	if hasattr(value, "strftime"):
		return value.strftime("%H:%M:%S")
	from datetime import time

	try:
		return time.fromisoformat(str(value).strip()).strftime("%H:%M:%S")
	except ValueError:
		raise StudioValidationError(f"{field} must be a time like 09:00.", field=field) from None


def _date(value, field):
	if blank(value):
		return None
	try:
		return to_date(value)
	except ValueError:
		raise StudioValidationError(f"{field} must be a date like 2026-11-25.", field=field) from None


# ---- list ------------------------------------------------------------------------------------


def tasks(assignee=None, status=None, due_before=None, limit=None, after=None) -> dict:
	roles = _roles()
	me = actor.person_for_user()
	status = (status or "open").strip().lower()
	if status not in STATUSES:
		raise StudioValidationError("status must be open, done or all.", field="status")
	filters = [["archived", "=", 0]]
	or_filters = None
	manager = actor.is_founder(roles) or "Studio Marketing Lead" in roles
	who = None if blank(assignee) else str(assignee).strip()
	if who and not manager and who != me:
		raise StudioNotPermittedError("You can only list your own tasks.")
	if who == "all":
		if not manager:
			raise StudioNotPermittedError(
				"Only the founder and the marketing lead can list everyone's tasks."
			)
	elif who:
		_person(who)
		filters.append(["assignee", "=", who])
	else:
		# default: mine; a Creator also sees the tasks given to the whole creators team
		conds = []
		if me:
			conds.append(["assignee", "=", me])
		if "Studio Creator" in roles:
			conds.append(["assignee_team", "=", "creators"])
		if not conds:
			return {"items": [], "next": None}
		or_filters = conds
	if status == "open":
		filters += [["done", "=", 0], ["skipped", "=", 0]]
	elif status == "done":
		filters.append(["done", "=", 1])
	due = _date(due_before, "due_before")
	if due:
		filters.append(["due", "<=", due])
	result = paging.page(
		"Studio Task", filters, TASK_FIELDS, limit, after, order=("sort_order", "asc"), or_filters=or_filters
	)
	wires = task_wires(result["items"], roles, me)
	return {"items": [wires[r["name"]] for r in result["items"]], "next": result["next"]}


# ---- create, update --------------------------------------------------------------------------


def _next_sort_order() -> float:
	rows = frappe.get_all(
		"Studio Task", fields=["sort_order"], order_by="sort_order desc", limit_page_length=1
	)
	return float(rows[0].get("sort_order") or 0) + 1.0 if rows else 1.0


def task_create(sent) -> dict:
	"""``sent``: text, kind, assignee, assignee_team, due, due_time, piece_id, shoot_id, post_id, note."""
	text = _need(sent.get("text"), "text")
	kind = (sent.get("kind") or "todo").strip()
	if kind not in shoot_rules.TASK_KINDS:
		raise StudioValidationError("kind must be todo or prep.", field="kind")
	if kind == "prep" and blank(sent.get("shoot_id")):
		raise StudioValidationError("A prep task needs a shoot_id.", field="shoot_id")
	assignee = _person(sent.get("assignee"))
	team = _team(sent.get("assignee_team"))
	doc = frappe.get_doc(
		{
			"doctype": "Studio Task",
			"kind": kind,
			"text": text,
			"assignee": assignee,
			"assignee_team": team,
			"due": sent.get("due"),
			"due_time": _time(sent.get("due_time"), "due_time"),
			"shoot": _target("shoot_id", sent.get("shoot_id")),
			"piece": _target("piece_id", sent.get("piece_id")),
			"post": _target("post_id", sent.get("post_id")),
			"note": None if blank(sent.get("note")) else str(sent["note"]).strip(),
			"sort_order": _next_sort_order(),
			"done": 0,
			"skipped": 0,
			"archived": 0,
		}
	)
	doc.insert(ignore_permissions=True)
	_notify_assigned(assignee, doc.name, text)
	return task_wire(doc.name)


def _notify_assigned(person, task_id, text) -> None:
	if blank(person):
		return
	user = frappe.db.get_value("Studio Person", person, "user")
	if not user or user == frappe.session.user:
		return
	notify.notify(
		"assigned",
		[user],
		words.line("note.task_for_you", text=text),
		"",
		doc=("Studio Task", task_id),
		route=f"/today?task={task_id}",
	)


def task_update(task_id, fields, base_modified=None) -> dict:
	task_id = _need(task_id, "task_id")
	row = _row(task_id)
	check_stale(row.get("modified"), base_modified, lambda: task_wire(task_id))
	if not isinstance(fields, dict) or not fields:
		raise StudioValidationError("fields must be an object with at least one field.", field="fields")
	bad = sorted(set(fields) - set(UPDATE_FIELDS))
	if bad:
		raise StudioValidationError(
			"These fields cannot be changed here: " + ", ".join(bad) + ".", field="fields"
		)
	values = {}
	for key, value in fields.items():
		if key == "text":
			values["text"] = _need(value, "text")
		elif key == "assignee":
			values["assignee"] = _person(value)
		elif key == "assignee_team":
			values["assignee_team"] = _team(value)
		elif key == "due":
			values["due"] = _date(value, "due")
		elif key == "due_time":
			values["due_time"] = _time(value, "due_time")
		elif key == "note":
			values["note"] = None if blank(value) else str(value).strip()
		elif key == "sort_order":
			try:
				values["sort_order"] = float(value)
			except (TypeError, ValueError):
				raise StudioValidationError("sort_order must be a number.", field="sort_order") from None
		else:
			column = LINK_TARGETS[key][0]
			values[column] = _target(key, value)
	if row.get("kind") == "prep" and "shoot" in values and values["shoot"] is None:
		raise StudioValidationError("A prep task needs a shoot_id.", field="shoot_id")
	doc = frappe.get_doc("Studio Task", task_id)
	for key, value in values.items():
		setattr(doc, key, value)
	doc.save(ignore_permissions=True)
	if values.get("assignee") and values["assignee"] != row.get("assignee"):
		_notify_assigned(values["assignee"], task_id, doc.text)
	return task_wire(task_id)


# ---- tick ------------------------------------------------------------------------------------


def _write_state(task_id, done, skipped) -> None:
	person = actor.person_for_user() if done else None
	doc = frappe.get_doc("Studio Task", task_id)
	doc.done = 1 if done else 0
	doc.skipped = 1 if skipped else 0
	doc.done_by, doc.done_at = shoot_rules.task_tick_fields(done, None, None, person, parse_dt(now_iso()))
	doc.save(ignore_permissions=True)


def task_tick(task_id, done=None, skipped=None) -> dict:
	task_id = _need(task_id, "task_id")
	row = _row(task_id)
	roles = _roles()
	me = actor.person_for_user()
	if not wire.can_tick_task(roles, row, me):
		raise StudioNotPermittedError("You can only tick your own tasks and the ones given to the creators.")
	want_skip = bool(skipped)
	want_done = False if want_skip else (True if done is None else bool(done))
	if bool(row.get("done")) == want_done and bool(row.get("skipped")) == want_skip:
		raise StudioAlreadyDoneError(task_wire(task_id))
	_write_state(task_id, want_done, want_skip)
	return task_wire(task_id)


def prep_tick(task_id, done=True) -> dict:
	"""A prep line ticked from the shoot page. Setting the state it already has is quietly the same result."""
	row = _row(task_id)
	if row.get("kind") != "prep":
		raise StudioNotFoundError()
	if bool(row.get("done")) != bool(done) or row.get("skipped"):
		_write_state(task_id, bool(done), False)
	return task_wire(task_id)
