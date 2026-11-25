"""Studio Decision rules (DATA_MODEL 9.1). Pure functions, called from the controller.

A decision is a question for the founder, of one of two kinds. ``Option``: 2 to 4 options, answered by picking one.
``Text``: no options, answered in words. The service role may create and withdraw one but never answer it.
"""

from __future__ import annotations

from jarz_social.services.studio.actor import is_founder

MIN_OPTIONS = 2
MAX_OPTIONS = 4
MAX_ANSWER_TEXT = 2000
KIND_OPTION, KIND_TEXT = "Option", "Text"
KINDS = (KIND_OPTION, KIND_TEXT)
STATUSES = ("Open", "Answered", "Superseded", "Withdrawn")
TERMINAL = ("Superseded", "Withdrawn")

# Fields that stay fixed once a decision is answered (changed_doctype / changed_name stay editable).
FROZEN_AFTER_ANSWER = ("question", "context", "dedupe_key", "raised_by", "report", "options", "answer_kind")
FOUNDER_FIELDS = ("picked_idx", "pick_note", "answer_text")


def kind_of(doc) -> str:
	"""``Option`` or ``Text``; a row that never stored the kind is an Option question."""
	return KIND_TEXT if _get(doc, "answer_kind") == KIND_TEXT else KIND_OPTION


def clean_answer_text(value) -> str:
	return str(value or "").strip()


def check_options(options) -> list[str]:
	"""2 to 4 options, every one labelled, at most one recommended."""
	rows = list(options or [])
	errors = []
	if not MIN_OPTIONS <= len(rows) <= MAX_OPTIONS:
		errors.append(f"A decision needs {MIN_OPTIONS} to {MAX_OPTIONS} options, not {len(rows)}.")
	if sum(1 for r in rows if _get(r, "recommended")) > 1:
		errors.append("Only one option can be recommended.")
	for i, r in enumerate(rows, 1):
		if not str(_get(r, "label") or "").strip():
			errors.append(f"Option {i} needs a label.")
	return errors


def has_keep_option(options) -> bool:
	"""Hint only (never enforced): one option should be 'keep what we have'."""
	return any("keep" in str(_get(r, "label") or "").lower() for r in options or [])


def options_signature(options) -> tuple:
	return tuple(
		(
			str(_get(r, "label") or ""),
			str(_get(r, "pros") or ""),
			str(_get(r, "cons") or ""),
			str(_get(r, "main_risk") or ""),
			str(_get(r, "when_right") or ""),
			bool(_get(r, "recommended")),
			str(_get(r, "raised_by_view") or ""),
		)
		for r in options or []
	)


def snapshot(doc) -> dict:
	"""The fields the rules compare, from a Document or a dict."""
	skip = ("options", "answer_kind")
	out = {k: _get(doc, k) for k in ("status",) + FOUNDER_FIELDS + FROZEN_AFTER_ANSWER if k not in skip}
	out["answer_kind"] = kind_of(doc)
	out["options"] = options_signature(_get(doc, "options"))
	return out


def evaluate(old: dict | None, new: dict, roles, n_options: int) -> list[str]:
	"""Every refusal for saving ``new`` over ``old`` (None on insert) by an actor with ``roles``.

	An ``Option`` question is answered by a pick between 1 and ``n_options``; a ``Text`` question has no options and is
	answered by non-empty ``answer_text`` (at most ``MAX_ANSWER_TEXT`` characters). Both are the founder's, once.
	"""
	errors: list[str] = []
	status = new.get("status") or "Open"
	old_status = (old or {}).get("status") or "Open"
	picked = _int(new.get("picked_idx"))
	old_picked = _int((old or {}).get("picked_idx"))
	founder = is_founder(roles)
	text_kind = kind_of(new) == KIND_TEXT
	answer = clean_answer_text(new.get("answer_text"))
	old_answer = clean_answer_text((old or {}).get("answer_text"))

	if status not in STATUSES:
		errors.append(f"Unknown status {status}.")
		return errors

	if old is not None and old_status in TERMINAL and _changed(old, new, keys=_all_keys()):
		return [f"This decision is {old_status} and cannot change."]

	if text_kind and n_options:
		errors.append("A text question has no options.")
	if old is not None and kind_of(old) != kind_of(new):
		errors.append("The kind of a question cannot change.")
	if not text_kind and answer:
		errors.append("Only a text question has a written answer.")
	if text_kind and picked:
		errors.append("A text question is answered in words, not by picking an option.")

	if status == "Answered" and text_kind:
		if not answer:
			errors.append("Answered needs the answer in words.")
		elif len(answer) > MAX_ANSWER_TEXT and answer != old_answer:
			errors.append(f"The answer is at most {MAX_ANSWER_TEXT} characters.")
		if not founder and (old_status != "Answered" or answer != old_answer):
			errors.append("Only the founder can answer a decision.")
	elif status == "Answered":
		if not picked or not 1 <= picked <= n_options:
			errors.append(f"Answered needs a picked option between 1 and {n_options}.")
		if not founder and (old_status != "Answered" or picked != old_picked):
			errors.append("Only the founder can answer a decision.")
	elif status == "Open":
		if picked:
			errors.append("A picked option needs the status Answered.")
		if answer:
			errors.append("An answer needs the status Answered.")
	elif status in TERMINAL:
		if not str(new.get("pick_note") or "").strip():
			errors.append(f"{status} needs a note saying why.")
		if status == "Withdrawn" and old_status == "Answered":
			errors.append("An answered decision cannot be withdrawn; supersede it instead.")

	# The pick and his note are the founder's, apart from the reason on Superseded / Withdrawn.
	if not founder:
		old = old or {}
		if picked != old_picked:
			errors.append("Only the founder can set or change the picked option.")
		if answer != old_answer:
			errors.append("Only the founder can write the answer.")
		if (
			str(new.get("pick_note") or "") != str(old.get("pick_note") or "")
			and status not in TERMINAL
		):
			errors.append("Only the founder can write his note.")

	if old and old_status == "Answered":
		for k in FROZEN_AFTER_ANSWER:
			if new.get(k) != old.get(k):
				errors.append(f"An answered decision is read-only: {k} cannot change.")
	return errors


def _all_keys():
	return ("status",) + FOUNDER_FIELDS + FROZEN_AFTER_ANSWER


def _changed(old: dict, new: dict, keys) -> bool:
	return any(old.get(k) != new.get(k) for k in keys)


def _int(v) -> int:
	try:
		return int(v or 0)
	except (TypeError, ValueError):
		return 0


def _get(row, key):
	if isinstance(row, dict):
		return row.get(key)
	getter = getattr(row, "get", None)
	return getter(key) if getter else getattr(row, key, None)


def normalise_key(key) -> str:
	return " ".join(str(key or "").split())


def create_or_get(values: dict) -> tuple[str, bool]:
	"""Idempotent create: returns (name, created). Re-posting a card with the same dedupe_key
	returns the existing decision untouched."""
	import frappe

	key = normalise_key(values.get("dedupe_key"))
	if not key:
		frappe.throw("A decision needs a dedupe_key.", frappe.ValidationError)
	existing = frappe.db.get_value("Studio Decision", {"dedupe_key": key}, "name")
	if existing:
		return existing, False
	doc = frappe.get_doc({**values, "doctype": "Studio Decision", "dedupe_key": key})
	doc.insert()
	return doc.name, True


def on_created(doc) -> list[str]:
	"""Tell the Founder a decision is waiting (push event ``decision_waiting``, route ``/inbox/decisions/<id>``).

	Called by the service group right after it creates a decision. Only an Open decision notifies. Never raises
	(``notify`` logs its own failures); returns the Notification Log names written.
	"""
	import frappe

	from jarz_social.services.studio import notify

	get = doc.get if hasattr(doc, "get") else (lambda k, d=None: getattr(doc, k, d))
	name = get("name")
	if not name or (get("status") or "Open") != "Open":
		return []
	founders = [
		r.get("user")
		for r in frappe.get_all(
			"Studio Person", filters={"studio_role": "Founder", "enabled": 1}, fields=["user"], limit_page_length=0
		)
		if r.get("user")
	]
	question = " ".join(str(get("question") or "").split())
	return notify.notify(
		"decision_waiting",
		founders,
		notify.CONTRACT_EVENTS["decision_waiting"][0],
		question[:140],
		doc=("Studio Decision", name),
		route=f"/inbox/decisions/{name}",
	)
