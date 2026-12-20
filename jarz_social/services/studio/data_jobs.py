"""The registry of Studio data jobs: the only way an agent runs a one-off fix on Studio data (Abdelrahman, 11 Dec 2026).

A data job is a function ``fn(dry_run, **params)`` that finds the records it would change and, when ``dry_run`` is
false, changes them. It returns ``{"counts": {...}, "items": [...]}``: ``items`` are the records touched (a string id,
or a dict with an ``id``), ``counts`` any numbers worth showing. A dry run must write nothing.

Registering a job fixes four things the caller cannot change:

* ``apply_policy``: ``bot_after_preview`` (the studio-bot may apply, after a matching preview) or ``founder``
  (only the founder role may apply: a tap in the app or an API call from his login). A preview is open to F, L and V.
* ``max_items``: the most items one apply may change. A job that finds more is previewed (the first ``max_items`` items
  are shown) but refused at apply: narrow it with params, or change the cap in code through a release.
* ``params``: the schema of what the job accepts. Unknown or badly typed params are refused.
* title and description: lines in ``services/studio/words/`` (``job.<key>.title`` / ``job.<key>.desc``).

Code work (features, rules, screens) does not go through here. Only data.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

from jarz_social.services.studio import words
from jarz_social.services.studio.errors import StudioNotFoundError, StudioValidationError

BOT_AFTER_PREVIEW = "bot_after_preview"
FOUNDER = "founder"
POLICIES = (BOT_AFTER_PREVIEW, FOUNDER)

MAX_ITEMS_CEILING = 500  # the most items a run row keeps, so also the highest cap a job may register

PARAM_TYPES = ("str", "int", "float", "bool", "date", "list")


@dataclass(frozen=True)
class DataJob:
	key: str
	fn: Callable[..., dict]
	apply_policy: str
	max_items: int
	params: dict = field(default_factory=dict)  # name -> {"type", "required", "default", "choices"}

	def title(self):
		return words.line(f"job.{self.key}.title")

	def description(self):
		return words.line(f"job.{self.key}.desc")


REGISTRY: dict[str, DataJob] = {}


def register(key: str, fn, apply_policy: str, max_items: int, params: dict | None = None) -> DataJob:
	if apply_policy not in POLICIES:
		raise ValueError(f"{key}: apply_policy must be one of {POLICIES}")
	if not isinstance(max_items, int) or not 1 <= max_items <= MAX_ITEMS_CEILING:
		raise ValueError(f"{key}: max_items must be a whole number from 1 to {MAX_ITEMS_CEILING}")
	spec = {}
	for name, p in (params or {}).items():
		p = dict(p)
		if p.get("type") not in PARAM_TYPES:
			raise ValueError(f"{key}.{name}: type must be one of {PARAM_TYPES}")
		p.setdefault("required", False)
		p.setdefault("default", None)
		p.setdefault("choices", None)
		spec[name] = p
	job = DataJob(key=key, fn=fn, apply_policy=apply_policy, max_items=max_items, params=spec)
	REGISTRY[key] = job
	return job


def get(key) -> DataJob:
	job = REGISTRY.get(str(key or "").strip())
	if job is None:
		raise StudioNotFoundError(f"There is no data job called {key!r}.")
	return job


# ---- params ----------------------------------------------------------------------------------


def clean_params(job: DataJob, params) -> dict:
	"""The params the job accepts, typed. Unknown names, a missing required one or a wrong type: VALIDATION on ``params``."""
	if params in (None, ""):
		params = {}
	if isinstance(params, str):
		try:
			params = json.loads(params)
		except ValueError:
			raise StudioValidationError("params must be valid JSON.", field="params") from None
	if not isinstance(params, dict):
		raise StudioValidationError("params must be an object.", field="params")
	unknown = sorted(set(params) - set(job.params))
	if unknown:
		raise StudioValidationError(f"{job.key} does not take: " + ", ".join(unknown) + ".", field="params")
	out: dict[str, Any] = {}
	for name, spec in job.params.items():
		value = params.get(name)
		if value is None or value == "":
			if spec["required"]:
				raise StudioValidationError(f"{name} is needed.", field="params")
			value = spec["default"]
		else:
			value = _typed(name, value, spec["type"])
			if spec["choices"] and value not in spec["choices"]:
				raise StudioValidationError(f"{name} must be one of: " + ", ".join(map(str, spec["choices"])) + ".", field="params")
		if value is not None:
			out[name] = value.isoformat() if isinstance(value, date) else value
	return out


def _typed(name, value, kind):
	def bad(what):
		return StudioValidationError(f"{name} must be {what}.", field="params")

	if kind == "bool":
		if isinstance(value, bool):
			return value
		if str(value).strip().lower() in ("true", "1"):
			return True
		if str(value).strip().lower() in ("false", "0"):
			return False
		raise bad("true or false")
	if kind in ("int", "float"):
		if isinstance(value, bool):
			raise bad("a number")
		try:
			f = float(value)
		except (TypeError, ValueError):
			raise bad("a number") from None
		if kind == "int":
			if f != int(f):
				raise bad("a whole number")
			return int(f)
		return f
	if kind == "list":
		if isinstance(value, str):
			try:
				value = json.loads(value)
			except ValueError:
				raise bad("a list") from None
		if not isinstance(value, list):
			raise bad("a list")
		return value
	if kind == "date":
		try:
			return date.fromisoformat(str(value).strip()[:10])
		except ValueError:
			raise bad("a date like 2026-12-11") from None
	return str(value)


def canonical(params: dict) -> str:
	"""The one text form of a job's params: a preview and its apply must carry the same one."""
	return json.dumps(params or {}, sort_keys=True, separators=(",", ":"), default=str)


# ---- the registered jobs ---------------------------------------------------------------------


def _paid_only_restage(dry_run: bool, **_params) -> dict:
	from jarz_social.services.studio import paid_only_restage

	out = paid_only_restage.run(dry_run=1 if dry_run else 0)
	moved = out["moved"]
	return {
		"counts": {"checked": out["checked"], "moved": len(moved)},
		"items": [{"id": name, "to": "In review"} for name in moved],
	}


register("paid_only_restage", _paid_only_restage, BOT_AFTER_PREVIEW, max_items=200)


def _restructure_c_language(dry_run: bool, step_a: bool = True, step_b: bool = True, batch: int = 400, **_params) -> dict:
	"""Restructure C language data: A fills version langs and pairs, B splits stacked captions. Bench execution is not a route."""
	from jarz_social.patches.restructure_c import language_data

	return language_data.run_job(dry_run=dry_run, step_a=step_a, step_b=step_b, batch=max(1, min(int(batch), MAX_ITEMS_CEILING)))


register(
	"restructure_c_language",
	_restructure_c_language,
	FOUNDER,
	max_items=MAX_ITEMS_CEILING,
	params={
		"step_a": {"type": "bool", "default": True},
		"step_b": {"type": "bool", "default": True},
		"batch": {"type": "int", "default": 400},
	},
)


def _label_angle_hook(dry_run: bool, rows=None, **_params) -> dict:
	"""Set the angle and hook labels on pieces from a list of rows. Apply goes through ``pieces_api.update``."""
	from jarz_social.services.studio import label_job

	return label_job.run(dry_run, rows=rows)


register(
	"label_angle_hook",
	_label_angle_hook,
	FOUNDER,
	max_items=200,
	params={"rows": {"type": "list", "required": True}},
)


def _restore_archived(dry_run: bool, rows=None, **_params) -> dict:
	"""Bring archived pieces back, optionally setting their use. Apply goes through ``pieces_api.restore``."""
	from jarz_social.services.studio import restore_job

	return restore_job.run(dry_run, rows=rows)


register(
	"restore_archived",
	_restore_archived,
	BOT_AFTER_PREVIEW,
	max_items=200,
	params={"rows": {"type": "list", "required": True}},
)


def _rename_flavour(dry_run: bool, flavour_id=None, new_name=None, replace_titles=False, **_params) -> dict:
	"""Rename a flavour (same id), listing every title and script line that shows the old name."""
	from jarz_social.services.studio import rename_job

	return rename_job.run(dry_run, flavour_id=flavour_id, new_name=new_name, replace_titles=replace_titles)


register(
	"rename_flavour",
	_rename_flavour,
	FOUNDER,
	max_items=MAX_ITEMS_CEILING,
	params={
		"flavour_id": {"type": "str", "required": True},
		"new_name": {"type": "str", "required": True},
		"replace_titles": {"type": "bool", "default": False},
	},
)


def _story_overlay_from_notes(dry_run: bool, days=30, overwrite=False, post_ids=None, **_params) -> dict:
	"""Copy the typed lines of upcoming stories from their notes onto their frames (the system renders them into the clips)."""
	from jarz_social.services.studio import story_overlay_job

	return story_overlay_job.run(dry_run, days=days, overwrite=overwrite, post_ids=post_ids)


register(
	"story_overlay_from_notes",
	_story_overlay_from_notes,
	BOT_AFTER_PREVIEW,
	max_items=200,
	params={
		"days": {"type": "int", "default": 30},
		"overwrite": {"type": "bool", "default": False},
		"post_ids": {"type": "list"},
	},
)


def _retire_versions(dry_run: bool, version_ids=None, reason=None, **_params) -> dict:
	"""Hide and retire stray versions (never deleted); the piece's current version is recomputed."""
	from jarz_social.services.studio import tidy_jobs

	return tidy_jobs.retire_versions(dry_run, version_ids=version_ids, reason=reason)


register(
	"retire_versions",
	_retire_versions,
	FOUNDER,
	max_items=200,
	params={"version_ids": {"type": "list", "required": True}, "reason": {"type": "str"}},
)


def _archive_pieces(dry_run: bool, piece_ids=None, reason=None, **_params) -> dict:
	"""Archive pieces (never deleted); the stage does not change."""
	from jarz_social.services.studio import tidy_jobs

	return tidy_jobs.archive_pieces(dry_run, piece_ids=piece_ids, reason=reason)


register(
	"archive_pieces",
	_archive_pieces,
	FOUNDER,
	max_items=200,
	params={"piece_ids": {"type": "list", "required": True}, "reason": {"type": "str", "required": True}},
)


def _stories_load(dry_run: bool, rows=None, **_params) -> dict:
	"""Load finished story batches into calendar slots: piece, story version, Approved (as this job), one By hand post."""
	from jarz_social.services.studio import stories_load_job

	return stories_load_job.run(dry_run, rows=rows)


register(
	"stories_load",
	_stories_load,
	BOT_AFTER_PREVIEW,
	max_items=200,
	params={"rows": {"type": "list", "required": True}},
)
