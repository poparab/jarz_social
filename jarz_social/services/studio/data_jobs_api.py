"""Logic behind the ``jobs`` endpoint group: list, preview, apply and the run log of the registered data jobs.

The rules (Abdelrahman, 11 Dec 2026: every change Claude makes to Studio data passes the API, so the rules bind Claude too):

* A job runs only when it is registered (``data_jobs.REGISTRY``), with params its schema accepts.
* ``preview`` runs it with ``dry_run=True`` and logs a Studio Job Run row. It changes nothing.
* ``apply`` needs a ``preview_run_id`` of the same job and the same params, made within ``PREVIEW_VALID`` by anyone. The
  dry run is repeated inside the apply, and the apply is refused when the job now finds an item the preview did not show.
  ``apply_policy`` says who may apply: ``founder`` only the founder role, ``bot_after_preview`` also the studio-bot.
* A job that finds more than its ``max_items`` is previewed but never applied.
* Every preview and every apply (failures too) is one Studio Job Run row; an apply links the preview that allowed it.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import frappe

from jarz_social.services.studio import actor, data_jobs, paging, words
from jarz_social.services.studio.errors import (
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioValidationError,
)
from jarz_social.services.studio.timefmt import iso_dt, parse_dt

RUN = "Studio Job Run"
PREVIEW_VALID = timedelta(hours=2)
STORED_ITEMS_CEILING = data_jobs.MAX_ITEMS_CEILING
ERROR_CHARS = 500

FIELDS = [
	"name", "creation", "job", "mode", "status", "run_by", "preview_run", "params_json", "counts_json",
	"items_json", "item_count", "truncated", "report_file", "error",
]


def _now() -> datetime:
	"""Cairo wall time now, naive (the site zone). A function so a test can pin it."""
	return frappe.utils.now_datetime()


# ---- wire --------------------------------------------------------------------------------------


def _param_wire(name: str, spec: dict) -> dict:
	return {
		"name": name,
		"type": spec["type"],
		"required": bool(spec["required"]),
		"default": spec["default"],
		"choices": list(spec["choices"]) if spec["choices"] else None,
	}


def _job_wire(job: data_jobs.DataJob) -> dict:
	return {
		"key": job.key,
		"title": job.title(),
		"description": job.description(),
		"apply_policy": job.apply_policy,
		"max_items": job.max_items,
		"params": [_param_wire(n, s) for n, s in job.params.items()],
	}


def _loads(text, default):
	try:
		return json.loads(text) if text else default
	except ValueError:
		return default


def _run_wire(row: dict) -> dict:
	job = data_jobs.REGISTRY.get(row.get("job"))
	created = parse_dt(row.get("creation"))
	preview = row.get("mode") == "Preview"
	return {
		"run_id": row["name"],
		"job": row.get("job"),
		"job_title": job.title() if job else row.get("job"),
		"mode": row.get("mode"),
		"status": row.get("status"),
		"by": row.get("run_by") or "",
		"at": iso_dt(created),
		"params": _loads(row.get("params_json"), {}),
		"counts": _loads(row.get("counts_json"), {}),
		"item_count": int(row.get("item_count") or 0),
		"items": _loads(row.get("items_json"), []),
		"truncated": bool(row.get("truncated")),
		"apply_policy": job.apply_policy if job else data_jobs.FOUNDER,
		"max_items": job.max_items if job else 0,
		"preview_run": row.get("preview_run") or None,
		"valid_until": iso_dt(created + PREVIEW_VALID) if preview and created else None,
		"expired": bool(preview and created and _now() - created > PREVIEW_VALID),
		"report_file": row.get("report_file") or None,
		"error": row.get("error") or None,
	}


# ---- running a job -----------------------------------------------------------------------------


def _items_of(raw) -> list[dict]:
	out = []
	for item in raw or ():
		if isinstance(item, dict):
			entry = dict(item)
			entry["id"] = str(entry.get("id", ""))
		else:
			entry = {"id": str(item)}
		out.append(entry)
	return out


def _run(job: data_jobs.DataJob, params: dict, dry_run: bool) -> dict:
	raw = job.fn(dry_run, **params) or {}
	items = _items_of(raw.get("items"))
	return {"counts": dict(raw.get("counts") or {}), "items": items, "report_file": raw.get("report_file")}


def _log(job_key, mode, params, result, by, status="Done", preview_run=None, error=None, cap=0) -> dict:
	items = result["items"] if result else []
	shown = items[:cap] if cap else items[:STORED_ITEMS_CEILING]
	doc = frappe.get_doc(
		{
			"doctype": RUN,
			"job": job_key,
			"mode": mode,
			"status": status,
			"run_by": by,
			"preview_run": preview_run,
			"params_json": data_jobs.canonical(params),
			"counts_json": json.dumps((result or {}).get("counts") or {}, default=str),
			"items_json": json.dumps(shown, default=str),
			"item_count": len(items),
			"truncated": 1 if len(shown) < len(items) else 0,
			"report_file": (result or {}).get("report_file"),
			"error": (str(error)[:ERROR_CHARS] if error else None),
		}
	)
	doc.insert(ignore_permissions=True)
	return _run_wire(dict(doc.as_dict()))


def _failed(job, mode, params, by, exc, preview_run=None):
	"""A job that raised leaves a Failed row of its own: undo what it wrote, log, commit the log, then let the error out."""
	frappe.db.rollback()
	_log(job.key, mode, params, None, by, status="Failed", preview_run=preview_run, error=exc or "Failed")
	frappe.db.commit()


# ---- the endpoints -----------------------------------------------------------------------------


def list_jobs() -> list[dict]:
	return [_job_wire(j) for j in sorted(data_jobs.REGISTRY.values(), key=lambda j: j.key)]


def preview(job_key, params) -> dict:
	job = data_jobs.get(job_key)
	clean = data_jobs.clean_params(job, params)
	by = frappe.session.user
	try:
		result = _run(job, clean, True)
	except Exception as exc:
		_failed(job, "Preview", clean, by, exc)
		raise
	return _log(job.key, "Preview", clean, result, by, cap=job.max_items)


def _preview_row(job, clean, preview_run_id) -> dict:
	if not preview_run_id:
		raise StudioValidationError("Run a preview first and send its run_id as preview_run_id.", field="preview_run_id")
	rows = frappe.get_all(RUN, filters={"name": preview_run_id}, fields=FIELDS, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError(f"There is no job run {preview_run_id}.")
	row = rows[0]
	if row.get("mode") != "Preview" or row.get("status") != "Done":
		raise StudioValidationError(f"{preview_run_id} is not a finished preview.", field="preview_run_id")
	if row.get("job") != job.key:
		raise StudioValidationError(f"{preview_run_id} is a preview of {row.get('job')}, not {job.key}.", field="preview_run_id")
	if row.get("params_json") != data_jobs.canonical(clean):
		raise StudioValidationError("The params differ from the preview's. Preview again with these params.", field="params")
	made = parse_dt(row.get("creation"))
	if made is None or _now() - made > PREVIEW_VALID:
		raise StudioValidationError("The preview is more than 2 hours old. Preview again.", field="preview_run_id")
	return row


def apply(job_key, params, preview_run_id) -> dict:
	job = data_jobs.get(job_key)
	clean = data_jobs.clean_params(job, params)
	by = frappe.session.user
	if job.apply_policy == data_jobs.FOUNDER and not actor.is_founder(actor.user_roles()):
		raise StudioNotPermittedError("Only the founder may apply this job: it needs his tap or his login.")
	row = _preview_row(job, clean, preview_run_id)
	if int(row.get("item_count") or 0) > job.max_items:
		raise StudioValidationError(
			f"The job found {row['item_count']} items; it applies at most {job.max_items}. Narrow it with params.",
			field="params",
		)
	seen = {i.get("id") for i in _loads(row.get("items_json"), [])}
	now = _run(job, clean, True)
	grown = [i["id"] for i in now["items"] if i["id"] not in seen]
	if grown:
		raise StudioValidationError(
			f"{len(grown)} more item(s) match now than the preview showed ({', '.join(grown[:5])}). Preview again.",
			field="preview_run_id",
		)
	if len(now["items"]) > job.max_items:
		raise StudioValidationError(f"The job applies at most {job.max_items} items. Narrow it with params.", field="params")
	try:
		result = _run(job, clean, False)
	except Exception as exc:
		_failed(job, "Apply", clean, by, exc, preview_run=row["name"])
		raise
	return _log(job.key, "Apply", clean, result, by, preview_run=row["name"], cap=job.max_items)


def runs(job_key=None, mode=None, limit=None, after=None, run_id=None) -> dict:
	filters: list = []
	if run_id:
		filters.append(["name", "=", run_id])
	if job_key:
		filters.append(["job", "=", job_key])
	if mode:
		if mode not in ("Preview", "Apply"):
			raise StudioValidationError("mode must be Preview or Apply.", field="mode")
		filters.append(["mode", "=", mode])
	page = paging.page(RUN, filters, FIELDS, limit, after, order=("creation", "desc"))
	return {"items": [_run_wire(r) for r in page["items"]], "next": page["next"]}
