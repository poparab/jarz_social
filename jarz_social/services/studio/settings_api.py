"""Logic behind the ``settings`` endpoint group (API_CONTRACT 3.16): rules, flavours, claims, moments, people
and the caller's own notification preferences. The API functions only check the role and call these."""

from __future__ import annotations

import frappe

from jarz_social.services.studio import actor, notify, paging, words
from jarz_social.services.studio import flavours as flavour_service
from jarz_social.services.studio import options as option_lists
from jarz_social.services.studio import requirements as requirement_service
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.errors import (
	StudioNotFoundError,
	StudioStaleError,
	StudioValidationError,
)
from jarz_social.services.studio.rules import today_cairo
from jarz_social.services.studio.settings_checks import (
	CLAIM_STATUSES,
	FLAVOUR_STATUSES,
	MOMENT_KINDS,
	ROLE_MAP,
)
from jarz_social.services.studio.timefmt import parse_dt
from jarz_social.services.studio.wire import claims as claim_wire
from jarz_social.services.studio.wire import flavours as flavour_wire
from jarz_social.services.studio.wire import moments as moment_wire
from jarz_social.services.studio.wire import person as person_wire
from jarz_social.services.studio.wire import rules as rule_wire
from jarz_social.services.studio.wire._fmt import hhmm

RULE_FIELDS = ["name", "rule_key", "unit", "meaning", "default_value", "source"]
RULE_VALUE_FIELDS = ["parent", "valid_from", "value", "note", "archived"]
FLAVOUR_FIELDS = [
	"name", "flavour_id", "flavour_name", "status", "available_from", "available_to", "item_code",
	"name_keywords", "note", "sort_order", "modified",
]  # fmt: skip
MOMENT_FIELDS = [
	"name", "kind", "title", "date", "end_date", "effective_date", "parent_moment", "offset_days", "flavour",
	"assignee", "note", "reveal_time", "launch_stage", "label", "name_rule", "modified",
]  # fmt: skip
PERSON_FIELDS = [
	"name", "person_key", "full_name", "studio_role", "user", "must_rate", "enabled", "sort_order",
	"quiet_from", "quiet_to", "digest_enabled", "digest_time", "studio_lang",
]  # fmt: skip
PERSON_EDITABLE = ("full_name", "studio_role", "user", "must_rate", "enabled", "sort_order")

# Other groups add a provider to run the consistency checks (DATA_MODEL section 11) after a flavour or moment
# changes: ``register_warning_provider("flavour", fn)``; ``fn(name) -> [CheckRow dict]``.
_WARNING_PROVIDERS: dict[str, list] = {"flavour": [], "moment": []}

# What each studio_role is told about (settings.my_notifications.events).
EVENTS_BY_ROLE = {
	"Founder": (
		"version_waiting", "decision_waiting", "post_published", "post_failed", "post_blocked", "job_failed",
		"read_due", "waited_too_long", "shoot_tomorrow", "scorecard_ready", "digest",
	),
	"Marketing Lead": (
		"assigned", "ready_to_post", "post_published", "post_failed", "post_blocked", "job_failed", "paid_due", "waited_too_long",
		"shoot_tomorrow", "scorecard_ready", "digest",
	),
	"Creator": ("sent_back", "rated", "commented", "assigned", "ready_to_post", "waited_too_long", "shoot_tomorrow", "digest"),
	"Story Lead": ("sent_back", "rated", "commented", "assigned", "ready_to_post", "waited_too_long", "shoot_tomorrow", "digest"),
}  # fmt: skip


def register_warning_provider(kind: str, fn) -> None:
	_WARNING_PROVIDERS[kind].append(fn)


def warnings_for(kind: str, name: str) -> list[dict]:
	out: list[dict] = []
	for fn in _WARNING_PROVIDERS.get(kind, ()):
		out.extend(fn(name) or ())
	return out


def _roles() -> list[str]:
	return actor.user_roles()


def _check_stale(row_modified, base_modified, fresh):
	"""STALE (with the fresh wire object) when the stored copy is newer than the one the client edited."""
	if base_modified is None or row_modified is None:
		return
	stored = parse_dt(row_modified).replace(microsecond=0)
	if stored > parse_dt(base_modified).replace(microsecond=0):
		raise StudioStaleError(fresh())


def _one(doctype, name, fields):
	rows = frappe.get_all(doctype, filters={"name": name}, fields=fields, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError()
	return rows[0]


def _need(value, field):
	if value is None or (isinstance(value, str) and not value.strip()):
		raise StudioValidationError(f"{field} is needed.", field=field)
	return value


def _require_link(doctype, name, field):
	if name and not frappe.db.exists(doctype, name):
		raise StudioValidationError(f"{name} does not exist.", field=field)


# ---- options ---------------------------------------------------------------------------------


def options() -> dict:
	rows = frappe.get_all("Studio Piece", filters={"archived": ["!=", 1], "batch": ["is", "set"]}, fields=["batch"], limit_page_length=0)
	return option_lists.options(r["batch"] for r in rows)


# ---- rules -----------------------------------------------------------------------------------


def _rule_wire_list(rows, on, roles) -> list[dict]:
	values: dict[str, list] = {}
	if rows:
		for v in frappe.get_all(
			"Studio Rule Value",
			filters={"parent": ["in", [r["name"] for r in rows]], "parenttype": "Studio Rule"},
			fields=RULE_VALUE_FIELDS,
			parent_doctype="Studio Rule",
			limit_page_length=0,
		):
			values.setdefault(v["parent"], []).append(v)
	return [rule_wire.rule(r, values.get(r["name"], []), on, roles) for r in rows]


def rules(q=None) -> list[dict]:
	rows = frappe.get_all(
		"Studio Rule", fields=RULE_FIELDS, order_by="rule_key asc", limit_page_length=0
	)
	needle = str(q or "").strip().lower()
	if needle:
		rows = [
			r for r in rows if needle in str(r.get("rule_key", "")).lower() or needle in str(r.get("meaning", "")).lower()
		]
	return _rule_wire_list(rows, today_cairo(), _roles())


def rule_set(rule_key, value, valid_from, note="") -> dict:
	key = str(_need(rule_key, "rule_key")).strip()
	if value is None:
		raise StudioValidationError("value is needed.", field="value")
	_need(valid_from, "valid_from")
	if not frappe.db.exists("Studio Rule", key):
		raise StudioNotFoundError()
	rule_service.set_rule(key, value, valid_from, note or "")
	return _rule_wire_list([_one("Studio Rule", key, RULE_FIELDS)], today_cairo(), _roles())[0]


# ---- requirements ----------------------------------------------------------------------------


def requirements() -> list[dict]:
	"""Every requirement row, archived ones too (an archived row is history), by stage, field and date."""
	rows = frappe.get_all("Studio Requirement", fields=requirement_service.ROW_FIELDS, limit_page_length=0)
	order = {s: i for i, s in enumerate(requirement_service.STAGES)}
	rows.sort(key=lambda r: (order.get(r.get("stage"), 99), str(r.get("field")), str(r.get("valid_from"))))
	return [requirement_service.wire(r) for r in rows]


def requirement_set(requirement_id=None, stage=None, format=None, use=None, field=None, mode=None, valid_from=None, note=None, archived=None, scope=None) -> dict:
	"""Add a requirement row, or archive (or un-archive) one by ``requirement_id``. A row is never deleted and its stage,
	format, use, field, mode and date are never rewritten here: archive it and add a new one."""
	if requirement_id:
		rid = str(requirement_id).strip()
		if any(v not in (None, "") for v in (stage, format, use, field, mode, valid_from, scope)):
			raise StudioValidationError(
				"A saved requirement only takes archived and note. To change it, archive it and add a new one.", field="requirement_id"
			)
		if archived is None and note is None:
			raise StudioValidationError("Say what to change: archived or note.", field="archived")
		_one("Studio Requirement", rid, ["name"])
		doc = frappe.get_doc("Studio Requirement", rid)
		if archived is not None:
			doc.archived = 1 if archived else 0
		if note is not None:
			doc.note = str(note).strip() or None
		doc.save(ignore_permissions=True)
		return requirement_service.wire(_one("Studio Requirement", rid, requirement_service.ROW_FIELDS))
	row = {
		"stage": _need(stage, "from_stage"),
		"format": format or None,
		"use": use or None,
		"field": _need(field, "field"),
		"mode": _need(mode, "mode"),
		"scope": scope or requirement_service.SCOPE_FROM,
		"valid_from": _need(valid_from, "valid_from"),
		"note": (str(note).strip() or None) if note else None,
		"archived": 1 if archived else 0,
	}
	errors = requirement_service.row_errors(row, frappe.get_all("Studio Requirement", fields=requirement_service.ROW_FIELDS, limit_page_length=0))
	if errors:
		raise StudioValidationError(errors[0], field="from_stage" if "stage" in errors[0].lower() else "field")
	doc = frappe.get_doc({"doctype": "Studio Requirement", **row})
	doc.insert(ignore_permissions=True)
	requirement_service.clear_cache()
	return requirement_service.wire(_one("Studio Requirement", doc.name, requirement_service.ROW_FIELDS))


# ---- flavours --------------------------------------------------------------------------------


def _flavour_wire(row) -> dict:
	return flavour_wire.flavour(row, flavour_service.price_for, _roles())


def flavours() -> list[dict]:
	rows = frappe.get_all(
		"Studio Flavour",
		filters={"archived": 0},
		fields=FLAVOUR_FIELDS,
		order_by="sort_order asc, flavour_name asc",
		limit_page_length=0,
	)
	return [_flavour_wire(r) for r in rows]


def flavour_set(flavour_id, values, base_modified=None) -> dict:
	"""``values``: only the fields the client sent (status, available_from, available_to, item_code, note, keywords)."""
	fid = str(_need(flavour_id, "flavour_id")).strip()
	row = _one("Studio Flavour", fid, FLAVOUR_FIELDS)
	_check_stale(row.get("modified"), base_modified, lambda: _flavour_wire(row))
	doc = frappe.get_doc("Studio Flavour", fid)
	if "status" in values:
		if values["status"] not in FLAVOUR_STATUSES:
			raise StudioValidationError("status must be one of: " + ", ".join(FLAVOUR_STATUSES) + ".", field="status")
		doc.status = values["status"]
	for f in ("available_from", "available_to", "item_code", "note"):
		if f in values:
			setattr(doc, f, values[f] or None)
	if "keywords" in values:
		kws = values["keywords"] or []
		if not isinstance(kws, list) or any(not isinstance(k, str) for k in kws):
			raise StudioValidationError("keywords must be a list of text.", field="keywords")
		doc.name_keywords = "\n".join(k.strip() for k in kws if k.strip())
	doc.save(ignore_permissions=True)
	return {
		"flavour": _flavour_wire(_one("Studio Flavour", fid, FLAVOUR_FIELDS)),
		"warnings": warnings_for("flavour", fid),
	}


# ---- claims ----------------------------------------------------------------------------------


def claims(limit=None, after=None, status=None) -> dict:
	filters = {}
	if status:
		if status not in CLAIM_STATUSES:
			raise StudioValidationError("status must be APPROVED, HOLD or RETIRED.", field="status")
		filters["status"] = status
	result = paging.page(
		"Studio Claim", filters, claim_wire.FIELDS, limit, after, order=("claim_id", "asc")
	)
	return {"items": [claim_wire.claim(r) for r in result["items"]], "next": result["next"]}


# ---- moments ---------------------------------------------------------------------------------


def _hydrate_moments(rows, roles) -> list[dict]:
	names = [r["name"] for r in rows]
	if not names:
		return []

	def bulk(doctype, names_, fields, key="name"):
		names_ = sorted({n for n in names_ if n})
		if not names_:
			return {}
		return {r[key]: r for r in frappe.get_all(doctype, filters={key: ["in", names_]}, fields=fields, limit_page_length=0)}

	parents = bulk("Studio Moment", [r.get("parent_moment") for r in rows], ["name", "title", "kind", "effective_date"])
	flavours_ = bulk("Studio Flavour", [r.get("flavour") for r in rows], ["name", "flavour_id", "flavour_name"])
	people = bulk("Studio Person", [r.get("assignee") for r in rows], ["name", "person_key", "full_name"])
	lines: dict[str, list] = {}
	for ln in frappe.get_all(
		"Studio Approved Line",
		filters={"parent": ["in", names], "parenttype": "Studio Moment"},
		fields=["parent", "line", "idx"],
		parent_doctype="Studio Moment",
		order_by="idx asc",
		limit_page_length=0,
	):
		lines.setdefault(ln["parent"], []).append(ln)
	out = []
	for r in rows:
		row = {**r, "approved_lines": lines.get(r["name"], [])}
		out.append(
			moment_wire.moment(
				row,
				parent=parents.get(r.get("parent_moment")),
				flavour=flavour_wire.flavour_ref(flavours_[r["flavour"]]) if r.get("flavour") in flavours_ else None,
				assignee=person_wire.person_ref(people[r["assignee"]]) if r.get("assignee") in people else None,
				roles=roles,
			)
		)
	return out


def moments(date_from=None, date_to=None, kind=None) -> list[dict]:
	filters = [["archived", "=", 0]]
	if kind:
		if kind not in MOMENT_KINDS:
			raise StudioValidationError("kind must be launch, hero_window or budget_step.", field="kind")
		filters.append(["kind", "=", kind])
	if date_from:
		filters.append(["effective_date", ">=", date_from])
	if date_to:
		filters.append(["effective_date", "<=", date_to])
	rows = frappe.get_all(
		"Studio Moment",
		filters=filters,
		fields=MOMENT_FIELDS,
		order_by="effective_date asc, name asc",
		limit_page_length=0,
	)
	return _hydrate_moments(rows, _roles())


def _moment_one(name) -> dict:
	return _hydrate_moments([_one("Studio Moment", name, MOMENT_FIELDS)], _roles())[0]


def moment_set(moment_id, values, base_modified=None) -> dict:
	"""Create (no ``moment_id``) or change a moment. ``values``: only what the client sent, wire names."""
	links = (("parent_moment_id", "Studio Moment", "parent_moment"), ("flavour_id", "Studio Flavour", "flavour"),
	         ("assignee", "Studio Person", "assignee"))  # fmt: skip
	if values.get("kind") is not None and values["kind"] not in MOMENT_KINDS:
		raise StudioValidationError("kind must be launch, hero_window or budget_step.", field="kind")
	for wire, doctype, _field in links:
		if values.get(wire):
			_require_link(doctype, values[wire], wire)
	if moment_id:
		current = _one("Studio Moment", moment_id, MOMENT_FIELDS)
		_check_stale(current.get("modified"), base_modified, lambda: _hydrate_moments([current], _roles())[0])
		doc = frappe.get_doc("Studio Moment", moment_id)
	else:
		_need(values.get("kind"), "kind")
		_need(values.get("title"), "title")
		doc = frappe.new_doc("Studio Moment")
	for f in ("kind", "title", "date", "end_date", "offset_days", "note", "reveal_time", "launch_stage", "label"):
		if f in values:
			doc.set(f, values[f] if values[f] != "" else None)
	if "name_rule" in values:
		doc.name_rule = 1 if values["name_rule"] else 0
	for wire, _doctype, field in links:
		if wire in values:
			doc.set(field, values[wire] or None)
	if "approved_lines" in values:
		lines = values["approved_lines"] or []
		if not isinstance(lines, list) or any(not isinstance(x, str) for x in lines):
			raise StudioValidationError("approved_lines must be a list of text.", field="approved_lines")
		doc.set("approved_lines", [{"line": x.strip()} for x in lines if x.strip()])
	if moment_id:
		doc.save(ignore_permissions=True)
	else:
		doc.insert(ignore_permissions=True)
	return {"moment": _moment_one(doc.name), "warnings": warnings_for("moment", doc.name)}


# ---- people ----------------------------------------------------------------------------------


def _person_wire(row) -> dict:
	return person_wire.person(row, _roles())


def people() -> list[dict]:
	rows = frappe.get_all(
		"Studio Person", fields=PERSON_FIELDS, order_by="sort_order asc, full_name asc", limit_page_length=0
	)
	return [_person_wire(r) for r in rows]


def person_set(person_key, fields) -> dict:
	key = str(_need(person_key, "person_key")).strip()
	if not isinstance(fields, dict) or not fields:
		raise StudioValidationError("fields must say what to change.", field="fields")
	unknown = sorted(set(fields) - set(PERSON_EDITABLE))
	if unknown:
		raise StudioValidationError("These cannot be changed here: " + ", ".join(unknown) + ".", field="fields")
	_one("Studio Person", key, ["name"])
	doc = frappe.get_doc("Studio Person", key)
	if "studio_role" in fields and fields["studio_role"] not in ROLE_MAP:
		raise StudioValidationError("studio_role must be one of: " + ", ".join(ROLE_MAP) + ".", field="fields")
	if fields.get("user"):
		_require_link("User", fields["user"], "fields")
	for f, v in fields.items():
		if f in ("must_rate", "enabled"):
			v = 1 if v else 0
		elif f == "sort_order":
			v = int(v or 0)
		elif f == "user":
			v = v or None
		doc.set(f, v)
	doc.save(ignore_permissions=True)
	return _person_wire(_one("Studio Person", key, PERSON_FIELDS))


# ---- my notification preferences -------------------------------------------------------------


def _my_person(required=False):
	row = frappe.db.get_value("Studio Person", {"user": frappe.session.user}, PERSON_FIELDS, as_dict=True)
	if not row and required:
		raise StudioValidationError("Your login is not linked to a Studio person yet. Ask the Founder to link it.")
	return row


def _prefs(row) -> dict:
	row = row or {}
	role = row.get("studio_role")
	return {
		"quiet_from": hhmm(row.get("quiet_from")),
		"quiet_to": hhmm(row.get("quiet_to")),
		"digest_enabled": bool(row.get("digest_enabled")),
		"digest_time": hhmm(row.get("digest_time")),
		"lang": words.norm_lang(row.get("studio_lang")) if row.get("studio_lang") else None,
		"events": [
			{"event": code, "label": notify.CONTRACT_EVENTS[code][0], "audience": notify.CONTRACT_EVENTS[code][1]}
			for code in EVENTS_BY_ROLE.get(role, ())
		],
	}


def my_notifications() -> dict:
	return _prefs(_my_person())


def set_my_notifications(values) -> dict:
	"""``values``: the preference fields the client sent; a sent null clears quiet hours, the digest time or the
	language (a person with no language set reads English)."""
	row = _my_person(required=True)
	if "lang" in values and values["lang"] is not None and str(values["lang"]).strip().lower() not in words.LANGS:
		raise StudioValidationError("lang must be en or ar.", field="lang")
	merged = {**{k: row.get(k) for k in ("quiet_from", "quiet_to", "digest_enabled", "digest_time")}, **values}
	if bool(hhmm(merged["quiet_from"])) != bool(hhmm(merged["quiet_to"])):
		raise StudioValidationError("Set both quiet hours, or clear both.", field="quiet_to")
	update = {}
	for f in ("quiet_from", "quiet_to", "digest_time"):
		if f in values:
			update[f] = hhmm(values[f])
	if "digest_enabled" in values:
		update["digest_enabled"] = 1 if values["digest_enabled"] else 0
	enabled = bool(update.get("digest_enabled", row.get("digest_enabled")))
	if enabled and not update.get("digest_time", hhmm(row.get("digest_time"))):
		update["digest_time"] = "08:00"  # the default digest time (settings_checks.default_digest_time)
	if "lang" in values:
		update["studio_lang"] = str(values["lang"]).strip().lower() if values["lang"] else ""
	if update:
		frappe.db.set_value("Studio Person", row["name"], update)
		if "studio_lang" in update:
			words.lang.remember(frappe.session.user, update["studio_lang"])
	return _prefs(_one("Studio Person", row["name"], PERSON_FIELDS))

