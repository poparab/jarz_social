"""Planning writes of the ``service`` group (API_CONTRACT 3.18): ``report_add``, ``decision_ask``, ``ad_plan_set``,
``rule_set``, ``shoot_upsert`` and ``task_create``.

Each one finds what it writes by a natural key (the decision's ``dedupe_key``, a report's kind-date-link, the ad's
name, the rule's key and date, the shoot's ``source_key``, a task's text and targets), so a routine that runs twice
returns the same object and changes nothing. None of them can answer, approve or set a state: a decision is only
asked, a rule only gains a dated row, an ad's plan side is written and its ``state`` is not.
"""

from __future__ import annotations

import json

import frappe

from jarz_social.services.studio import rejected
from jarz_social.services.studio import (
	decisions,
	decisions_api,
	lookups,
	paid,
	reports,
	reports_api,
	requirements,
	shoots_api,
	tasks_api,
)
from jarz_social.services.studio import settings_api
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.errors import StudioNotFoundError, StudioValidationError
from jarz_social.services.studio.load import Loader
from jarz_social.services.studio.rules import get_rule
from jarz_social.services.studio.service_common import (
	MAX_IDEAS,
	as_list,
	as_object,
	need,
	rows,
	text,
)
from jarz_social.services.studio.wire import paid as paid_wire
from jarz_social.services.studio.timefmt import iso_date
from jarz_social.services.studio.wire import version as version_wire

REPORT, DECISION, AD, RULE = "Studio Report", "Studio Decision", "Studio Ad", "Studio Rule"
OPTION_KEYS = ("label", "pros", "cons", "main_risk", "when_right", "recommended", "raised_by_view")
DECISION_KEYS = ("dedupe_key", "question", "context", "options", "report_id", "answer_kind")
VIEWS = ("claude", "neon", "both")
BOT = "claude"


# ---- decisions -------------------------------------------------------------------------------


def _clean_decision(spec) -> dict:
	spec = as_object(spec, "decisions")
	extra = sorted(set(spec) - set(DECISION_KEYS))
	if extra:
		raise StudioValidationError("A decision has no field: " + ", ".join(extra) + ".", field="decisions")
	key = decisions.normalise_key(spec.get("dedupe_key"))
	if not key:
		raise StudioValidationError("A decision needs a dedupe_key.", field="dedupe_key")
	kind = _kind(spec.get("answer_kind"))
	raw_options = spec.get("options")
	if kind == decisions.KIND_TEXT and raw_options:
		raise StudioValidationError("A text question has no options.", field="options")
	options = []
	for i, o in enumerate(as_list(raw_options, "options", empty_ok=kind == decisions.KIND_TEXT), 1):
		o = as_object(o, "options")
		extra = sorted(set(o) - set(OPTION_KEYS))
		if extra:
			raise StudioValidationError(f"Option {i} has no field: " + ", ".join(extra) + ".", field="options")
		view = text(o.get("raised_by_view"))
		if view and view not in VIEWS:
			raise StudioValidationError(f"Option {i}: raised_by_view is claude, neon or both.", field="options")
		options.append({k: (1 if o.get(k) else 0) if k == "recommended" else text(o.get(k)) for k in OPTION_KEYS})
	errors = [] if kind == decisions.KIND_TEXT else decisions.check_options(options)
	if errors:
		raise StudioValidationError(errors[0], field="options")
	report = text(spec.get("report_id"))
	if report and not frappe.db.exists(REPORT, report):
		raise StudioValidationError("This report does not exist.", field="report_id")
	return {
		"dedupe_key": key,
		"question": need(spec.get("question"), "question"),
		"context": text(spec.get("context")),
		"answer_kind": kind,
		"options": options,
		"report": report,
	}


def _kind(raw) -> str:
	"""``option`` (the default) or ``text``, as the bot writes it; the stored value is ``Option`` or ``Text``."""
	value = str(raw or "option").strip().lower()
	if value not in ("option", "text"):
		raise StudioValidationError("answer_kind is option or text.", field="answer_kind")
	return value.capitalize()


def _ask(clean: dict) -> tuple[str, bool]:
	"""``(decision name, created)``. An existing ``dedupe_key`` returns that decision untouched and tells nobody."""
	name, created = decisions.create_or_get(
		{**clean, "status": "Open", "raised_by": BOT, "waiting_since": frappe.utils.now_datetime()}
	)
	if created:
		decisions.on_created(frappe.get_doc(DECISION, name))
	return name, created


def decision_ask(dedupe_key, question, context, options, report_id, answer_kind=None) -> dict:
	clean = _clean_decision(
		{
			"dedupe_key": dedupe_key,
			"question": question,
			"context": context,
			"options": options,
			"report_id": report_id,
			"answer_kind": answer_kind,
		}
	)
	name, created = _ask(clean)
	return {"decision": decisions_api._wire(name), "created": created}


# ---- reports ---------------------------------------------------------------------------------


def report_add(title, kind, report_date, summary, url, data, decision_specs) -> dict:
	"""A report and the questions it raises, written together. The same kind, date and link is the same report:
	a repeat returns it and asks nothing twice (each question has its own ``dedupe_key``)."""
	title = need(title, "title")
	need(report_date, "report_date")
	err = reports.check_url(url)
	if err or blank(url):
		raise StudioValidationError(err or "The report link is needed.", field="url")
	if kind not in reports.KINDS:
		raise StudioValidationError("kind must be one of: " + ", ".join(reports.KINDS) + ".", field="kind")
	if data is not None and not isinstance(data, (dict, list)):
		raise StudioValidationError("data must be an object or a list.", field="data")
	specs = [_clean_decision(s) for s in rows(decision_specs, "decisions", MAX_IDEAS)] if decision_specs else []
	existing = frappe.get_all(
		REPORT,
		filters={"report_kind": kind, "report_date": report_date, "url": url.strip(), "archived": 0},
		fields=["name"],
		limit_page_length=1,
	)
	if existing:
		name = existing[0]["name"]
	else:
		doc = frappe.get_doc(
			{
				"doctype": REPORT,
				"title": title,
				"report_kind": kind,
				"report_date": report_date,
				"summary": text(summary),
				"url": url.strip(),
				"created_by": BOT,
				"data_json": json.dumps(data, ensure_ascii=False) if data else None,
				"archived": 0,
			}
		)
		doc.insert(ignore_permissions=True)
		name = doc.name
	for spec in specs:
		_ask({**spec, "report": name})
	return reports_api.get(name)


# ---- rules -----------------------------------------------------------------------------------


def rule_set(rule_key, value, valid_from, note) -> dict:
	"""A new dated value for a rule. The same day with the same value is a repeat (nothing is written); the same
	day with another value is refused, because an old row is never edited."""
	key = need(rule_key, "rule_key")
	if value is None:
		raise StudioValidationError("value is needed.", field="value")
	day = to_date(need(valid_from, "valid_from"))
	for row in frappe.get_all(
		"Studio Rule Value",
		filters={"parent": key, "parenttype": RULE},
		fields=["valid_from", "value", "archived"],
		parent_doctype=RULE,
		limit_page_length=0,
	):
		if to_date(row.get("valid_from")) == day and not row.get("archived"):
			if float(row.get("value")) == float(value):
				return _rule_wire(key)
			raise StudioValidationError(
				"This rule already has a value for that date. Pick a later date; an old row is never edited.",
				field="valid_from",
			)
	return settings_api.rule_set(key, value, day, text(note) or "")


def requirement_set(requirement_id, stage, format, use, field, mode, valid_from, note, archived, scope=None) -> dict:
	"""Add a requirement row or archive one (never deleted). The same row asked for twice is a repeat: the active row is returned."""
	if not requirement_id and stage and field:
		day = to_date(valid_from)
		for row in frappe.get_all("Studio Requirement", fields=requirements.ROW_FIELDS, limit_page_length=0):
			if (
				not row.get("archived")
				and requirements.row_key(row) == (stage, format or None, use or None, field, scope or requirements.SCOPE_FROM)
				and row.get("mode") == mode
				and to_date(row.get("valid_from")) == day
			):
				return requirements.wire(row)
	return settings_api.requirement_set(requirement_id, stage, format, use, field, mode, to_date(valid_from) if valid_from else None, text(note), archived, scope)


def _rule_wire(key) -> dict:
	for r in settings_api.rules(key):
		if r["key"] == key:
			return r
	raise StudioNotFoundError()


# ---- ads -------------------------------------------------------------------------------------


def _ad_wire(name: str) -> dict:
	row = frappe.get_all(
		AD,
		filters={"name": name},
		fields=[
			"name", "ad_name", "piece", "version", "round", "adset", "social_ad", "meta_ad_id", "state", "queue_rank",
			"queue_note", "cbo_on", "state_set_at", "headline_ar", "headline_en", "primary_text", "note", "modified",
		],
		limit_page_length=1,
	)[0]  # fmt: skip
	piece = lookups.bulk("Studio Piece", [row.get("piece")], ["title", "format", "stage"]).get(row.get("piece"))
	version = lookups.bulk("Studio Version", [row.get("version")], version_wire.VERSION_FIELDS).get(row.get("version"))
	brief = None
	if version:
		brief = Loader().version_briefs([version], {version["piece"]: (piece or {}).get("stage")})[version["name"]]
	windows = None
	if row.get("round"):
		launch = frappe.db.get_value("Studio Round", row["round"], "launch_date")
		if launch:
			windows = paid.read_dates(
				launch, int(get_rule("read_d4_offset")), int(get_rule("read_d7_offset"))
			)
	win = windows or {}
	# A plan write carries no numbers, read_due or hint, and no actions (the bot never sets a state).
	return paid_wire.ad(
		row,
		piece=version_wire.piece_ref(piece) if piece else None,
		version=brief,
		thumb=(brief or {}).get("thumb"),
		numbers_=None,
		windows={"d4": iso_date(win.get("d4")), "d7": iso_date(win.get("d7"))},
		read_due=None,
		hint=None,
		roles=(),
	)


def ad_plan_set(ad_name, piece_id, version_id, round_code, adset, meta_ad_id, headline_ar, headline_en, primary_text, note) -> dict:
	"""The plan side of an ad, by its name. The state, the queue and the numbers are not here, and never typed."""
	name = need(ad_name, "ad_name")
	values = {
		"piece": text(piece_id), "version": text(version_id), "round": text(round_code), "adset": text(adset),
		"meta_ad_id": text(meta_ad_id), "headline_ar": text(headline_ar), "headline_en": text(headline_en),
		"primary_text": text(primary_text), "note": text(note),
	}  # fmt: skip
	values = {k: v for k, v in values.items() if v is not None}
	for field, doctype in (("piece", "Studio Piece"), ("version", "Studio Version"), ("round", "Studio Round")):
		if field in values and not frappe.db.exists(doctype, values[field]):
			raise StudioNotFoundError()
	rejected.refuse_if_rejected(values.get("piece"))  # no ad queue entry for a rejected piece
	found = frappe.get_all(AD, filters={"ad_name": name}, fields=["name", *values], limit_page_length=1)
	if not found:
		doc = frappe.get_doc({"doctype": AD, "ad_name": name, "archived": 0, **values})
		doc.insert(ignore_permissions=True)
		return _ad_wire(doc.name)
	row = found[0]
	if any((row.get(k) or None) != v for k, v in values.items()):
		doc = frappe.get_doc(AD, row["name"])
		for k, v in values.items():
			doc.set(k, v)
		doc.save(ignore_permissions=True)
	return _ad_wire(row["name"])


# ---- shoots ----------------------------------------------------------------------------------

SHOOT_CREATE = ("title", "shoot_date", "shoot_time", "place", "people", "kit", "notes", "assignee", "assignee_team")
SHOOT_KEYS = (*SHOOT_CREATE, "status", "footage")
SHOT_KEYS = ("shot_id", "what", "setup", "len_s", "ar", "en", "brief", "piece_ids", "sort_order", "archived")


def _find_shoot(shoot_id, source_key) -> str | None:
	if shoot_id:
		found = frappe.get_all("Studio Shoot", filters={"name": shoot_id, "archived": 0}, fields=["name"], limit_page_length=1)
		if not found:
			raise StudioNotFoundError()
		return found[0]["name"]
	found = frappe.get_all("Studio Shoot", filters={"source_key": source_key, "archived": 0}, fields=["name"], limit_page_length=1)
	return found[0]["name"] if found else None


def shoot_upsert(shoot_id, source_key, fields, shots) -> dict:
	"""Plan a shoot and its shot cards. A card is matched by its ``shot_id`` or, without one, by what it says
	(``what``), so a repeat updates the same cards and a ticked shot stays ticked."""
	fields = as_object(fields, "fields")
	extra = sorted(set(fields) - set(SHOOT_KEYS))
	if extra:
		raise StudioValidationError("These cannot be changed here: " + ", ".join(extra) + ".", field="fields")
	key, shoot_id = text(source_key), text(shoot_id)
	if not shoot_id and not key:
		raise StudioValidationError("Give shoot_id, or a source_key so a repeat finds the same shoot.", field="source_key")
	cards = [as_object(c, "shots") for c in as_list(shots, "shots")]
	for i, card in enumerate(cards, 1):
		extra = sorted(set(card) - set(SHOT_KEYS))
		if extra:
			raise StudioValidationError(f"Shot {i} has no field: " + ", ".join(extra) + ".", field="shots")
	name = _find_shoot(shoot_id, key)
	if name is None:
		need(fields.get("title"), "fields")
		made = shoots_api.create(*(fields.get(k) for k in SHOOT_CREATE))
		name = made["id"]
		frappe.db.set_value("Studio Shoot", name, "source_key", key, update_modified=False)
		rest = {k: fields[k] for k in ("status", "footage") if k in fields}
	else:
		rest = dict(fields)
	if rest:
		shoots_api.update(name, rest)
	for card in cards:
		_shot(name, card)
	return shoots_api._shoot_wire(name)


def _shot(shoot: str, card: dict) -> None:
	shot_id = text(card.get("shot_id"))
	if not shot_id and not blank(card.get("what")):
		found = frappe.get_all(
			"Studio Shot", filters={"shoot": shoot, "what": str(card["what"]).strip(), "archived": 0}, fields=["name"], limit_page_length=1
		)
		shot_id = found[0]["name"] if found else None
	sent = {k: v for k, v in card.items() if k != "shot_id"}
	shoots_api.shot_set(shoot, shot_id, sent)


# ---- tasks -----------------------------------------------------------------------------------


def _is(field, value):
	return value if value is not None else ["is", "not set"]


def task_create(text_, assignee, assignee_team, due, due_time, piece_id, shoot_id, post_id, note) -> dict:
	"""A one-off ask from Claude. The same text for the same people and targets, still open, is the same ask."""
	body = need(text_, "text")
	sent = {
		"text": body, "assignee": text(assignee), "assignee_team": text(assignee_team), "due": due,
		"due_time": due_time, "piece_id": text(piece_id), "shoot_id": text(shoot_id), "post_id": text(post_id),
		"note": text(note),
	}  # fmt: skip
	filters = {
		"text": body, "kind": "todo", "done": 0, "skipped": 0, "archived": 0,
		"assignee": _is("assignee", sent["assignee"]), "assignee_team": _is("assignee_team", sent["assignee_team"]),
		"due": _is("due", due), "piece": _is("piece", sent["piece_id"]), "shoot": _is("shoot", sent["shoot_id"]),
		"post": _is("post", sent["post_id"]),
	}  # fmt: skip
	found = frappe.get_all("Studio Task", filters=filters, fields=["name"], limit_page_length=1)
	if found:
		return tasks_api.task_wire(found[0]["name"])
	return tasks_api.task_create(sent)
