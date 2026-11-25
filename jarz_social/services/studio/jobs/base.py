"""The shared runner of every Studio scheduled job (SYSTEM_DESIGN 4 and 7, DATA_MODEL 9.6).

Every job is a small module with a pure ``decide(...)`` (facts in, actions out) and a thin ``run(now=None)``
that loads the facts, calls ``decide`` and applies the actions. ``run_job`` wraps the runner:

* **Mode.** A job with ``shadow_ok=True`` only computes and writes Studio Signal rows (or, for `actuals_pull`, Studio Actual rows that notify nobody), so it may run in Shadow.
  A job that notifies people or writes results does not run in Shadow (it returns ``shadow``, skipped).
* **Lock.** One cache lock per job, so two workers never run the same job at once.
* **Items.** ``ctx.item(label, fn)`` commits per item; a bad row is rolled back, logged, counted, and the rest go on.
* **Health.** Start, end, counts and errors are written to one Studio Signal row per job and day
  (section ``signals``, src ``jobs-health``, key ``job:<name>``), resolved when the run was fine. A job that
  fails tells the founder and lead once per streak; ``health.run`` tells them when a job has not run in twice
  its interval.
"""

from __future__ import annotations

import json
import secrets
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable

import frappe

from jarz_social.services.studio import notify, rules, signals, stored_lines, words
from jarz_social.services.studio import settings as studio_settings

HEALTH_SRC = "jobs-health"
HEALTH_SECTION = "signals"
MIN_INTERVAL_MIN = 5
LOCK_PREFIX = "studio_job_lock:"
MAX_ERRORS_KEPT = 5

try:  # a machine without a zone database falls back to the winter offset
	from zoneinfo import ZoneInfo

	CAIRO = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover
	from datetime import timezone

	CAIRO = timezone(timedelta(hours=2))


@dataclass(frozen=True)
class JobSpec:
	name: str  # stable key, used in the lock and the health signal
	label: str  # plain words for the health line
	interval_min: int  # how often the scheduler fires it (hooks.py); health checks against twice this
	shadow_ok: bool  # True: only computes and writes signals, may run in Shadow
	runner: Callable[["Ctx"], None]
	cron: str = ""  # the hooks.py expression, kept here so the README and the tests read one source

	def __post_init__(self):
		if self.interval_min < MIN_INTERVAL_MIN:
			raise ValueError(f"{self.name}: a job never runs more often than every {MIN_INTERVAL_MIN} minutes")


# ------------------------------------------------------------------ time


def wall(value) -> datetime | None:
	"""A moment as naive Cairo wall time (what the database holds). Aware values are converted; naive ones are
	taken to be Cairo already; strings are parsed."""
	if value in (None, ""):
		return None
	if isinstance(value, datetime):
		dt = value
	elif isinstance(value, date):
		dt = datetime(value.year, value.month, value.day)
	else:
		dt = datetime.fromisoformat(str(value).replace("Z", "+00:00").replace("T", " "))
	if dt.tzinfo is not None:
		dt = dt.astimezone(CAIRO).replace(tzinfo=None)
	return dt


def now_cairo(now=None) -> datetime:
	"""``now`` (test seam) or the current time, as naive Cairo wall time."""
	return wall(now) if now is not None else wall(datetime.now(CAIRO))


def rule(key: str, on=None):
	"""A Studio rule value. A rule that is not in the table fails loudly (the job health page reports the job)."""
	return rules.get_rule(key, on)


# ------------------------------------------------------------------ lock


def _lock_key(name: str) -> str:
	return LOCK_PREFIX + name


def acquire_lock(name: str, ttl_s: int) -> str | None:
	"""Take the job's lock; returns a token, or None when another worker holds it."""
	token = secrets.token_hex(8)
	cache = frappe.cache()
	key = _lock_key(name)
	if callable(getattr(cache, "make_key", None)) and callable(getattr(cache, "set", None)):
		try:  # real Redis: one atomic SET NX EX
			return token if cache.set(cache.make_key(key), token, nx=True, ex=int(ttl_s)) else None
		except Exception:
			pass
	held = cache.get_value(key)
	if isinstance(held, dict) and float(held.get("until", 0)) > time.time():
		return None
	cache.set_value(key, {"token": token, "until": time.time() + ttl_s}, expires_in_sec=int(ttl_s))
	return token


def release_lock(name: str, token: str | None) -> None:
	if not token:
		return
	cache = frappe.cache()
	key = _lock_key(name)
	try:
		if callable(getattr(cache, "make_key", None)) and callable(getattr(cache, "get", None)):
			raw = cache.make_key(key)
			current = cache.get(raw)
			current = current.decode() if isinstance(current, bytes) else current
			if current == token:
				cache.delete(raw)
			return
	except Exception:
		pass
	held = cache.get_value(key)
	if isinstance(held, dict) and held.get("token") == token:
		cache.delete_value(key)


# ------------------------------------------------------------------ context


def commit() -> None:
	try:
		frappe.db.commit()
	except Exception:
		pass


def rollback() -> None:
	try:
		frappe.db.rollback()
	except Exception:
		pass


class Ctx:
	"""What a runner works with: ``now`` (naive Cairo), ``counts``, ``errors`` and ``item``."""

	def __init__(self, spec: JobSpec, now: datetime, live: bool):
		self.spec = spec
		self.now = now
		self.today = now.date()
		self.live = live
		self.counts: Counter = Counter()
		self.errors: list[str] = []
		self.items_ok = 0

	def item(self, label: str, fn: Callable, *args, **kwargs):
		"""Run one item and commit it. A failure rolls the item back, is logged and counted; the job goes on."""
		try:
			out = fn(*args, **kwargs)
			commit()
			self.items_ok += 1
			return out
		except Exception as exc:
			rollback()
			self.fail(label, exc)
			return None

	def fail(self, label: str, exc: BaseException | str) -> None:
		self.counts["errors"] += 1
		if len(self.errors) < MAX_ERRORS_KEPT:
			self.errors.append(f"{label}: {str(exc)[:160]}")
		try:
			frappe.log_error(title=f"Studio job {self.spec.name}: {label}", message=frappe.get_traceback())
		except Exception:
			pass

	def count(self, key: str, n: int = 1) -> None:
		self.counts[key] += n


def is_live() -> bool:
	try:
		return bool(studio_settings.is_live())
	except Exception:
		return False


# ------------------------------------------------------------------ health record


def health_key(name: str) -> str:
	return f"job:{name}"


def last_record(name: str) -> dict | None:
	"""The newest health record of a job: the parsed ``ids_json`` plus ``signal_date``, or None."""
	rows = frappe.get_all(
		"Studio Signal",
		filters={"src": HEALTH_SRC, "signal_key": health_key(name)},
		fields=["name", "signal_date", "ids_json", "level"],
		order_by="signal_date desc",
		limit_page_length=1,
	)
	if not rows:
		return None
	try:
		body = json.loads(rows[0].get("ids_json") or "{}")
	except ValueError:
		body = {}
	body["signal_date"] = rows[0].get("signal_date")
	body["signal_name"] = rows[0].get("name")
	return body


def _iso(dt: datetime | None) -> str | None:
	return dt.isoformat(sep=" ", timespec="seconds") if dt else None


def put_signal(values: dict) -> None:
	"""Insert the signal, or update the row of the same name (a re-run replaces its own line)."""
	name = signals.signal_name(*(values.get(k) for k in signals.IDENTITY))
	if frappe.db.exists("Studio Signal", name):
		changed = {k: v for k, v in values.items() if k not in signals.IDENTITY}
		frappe.db.set_value("Studio Signal", name, changed)
	else:
		signals.upsert(values)


def text_values(line) -> dict:
	"""The text fields of a signal: the English text as it was always stored, and the key and parameters it was made from
	(none for a plain string), so a reader gets it in their own language."""
	text, key, params = stored_lines.pack(line)
	return {"text": text[:400], "text_key": key, "text_params_json": params}


def write_record(name: str, label: str, today: date, body: dict, ok: bool, text) -> None:
	put_signal(
		{
			"signal_date": today,
			"section": HEALTH_SECTION,
			"src": HEALTH_SRC,
			"signal_key": health_key(name),
			"level": "ok" if ok else "bad",
			**text_values(text),
			"owner_name": "Claude",
			"ids_json": json.dumps(body, ensure_ascii=False),
			"resolved": 1 if ok else 0,
		}
	)


def record(spec: JobSpec, started: datetime, ended: datetime, ok: bool, ctx: Ctx, prev: dict | None, note: str = "") -> dict:
	"""Write this run into the job's health signal and return what was written."""
	body = {
		"job": spec.name,
		"interval_min": spec.interval_min,
		"started": _iso(started),
		"ended": _iso(ended),
		"ok": ok,
		"counts": dict(ctx.counts),
		"errors": list(ctx.errors),
		"last_ok": _iso(ended) if ok else (prev or {}).get("last_ok"),
		"alerted_for": (prev or {}).get("alerted_for"),
	}
	summary = ", ".join(f"{k} {v}" for k, v in sorted(ctx.counts.items())) or words.line("sig.nothing_to_do")
	if ok:
		text = words.line("sig.job_ok", label=spec.label, summary=summary)
	else:
		text = words.line("sig.job_failed", label=spec.label, detail=note or "; ".join(ctx.errors) or words.line("sig.see_error_log"))
	write_record(spec.name, spec.label, ctx.today, body, ok, text)
	return body


def recipients() -> list[str]:
	"""Founder and lead logins (who hears a job failure)."""
	from jarz_social.services.studio import actor as actors
	from jarz_social.services.studio import lifecycle_facts

	return unique(lifecycle_facts.users_with_role(actors.FOUNDER) + lifecycle_facts.users_with_role(actors.LEAD))


def tell_failure(label: str, name: str, detail: str) -> None:
	notify.notify(
		"job_failed",
		recipients(),
		words.line("note.job_failed", label=label),
		detail[:300],
		("Studio Signal", health_key(name)),
		"/today",
	)


def run_job(spec: JobSpec, now=None) -> dict:
	"""Run one job once. Never raises; returns ``{job, status, counts, errors}`` with status ``ok``, ``failed``,
	``locked`` or ``shadow`` (the last two: skipped)."""
	now = now_cairo(now)
	live = is_live()
	if not live and not spec.shadow_ok:
		return {"job": spec.name, "status": "shadow", "counts": {}, "errors": []}
	token = acquire_lock(spec.name, max(spec.interval_min * 60, 600))
	if not token:
		return {"job": spec.name, "status": "locked", "counts": {}, "errors": []}
	ctx = Ctx(spec, now, live)
	started, ok, note = now_cairo(), True, ""
	try:
		prev = last_record(spec.name)
	except Exception:
		prev = None
	try:
		spec.runner(ctx)
		commit()
	except Exception as exc:
		rollback()
		ok, note = False, f"{type(exc).__name__}: {str(exc)[:200]}"
		try:
			frappe.log_error(title=f"Studio job failed: {spec.name}", message=frappe.get_traceback())
		except Exception:
			pass
	try:
		# a run that raised, or whose every item failed, is a failed run; a few bad items are not
		if ok and ctx.counts.get("errors") and not ctx.items_ok:
			ok, note = False, "every item failed"
		record(spec, started, now_cairo(), ok, ctx, prev, note)
		if not ok and live and (prev is None or prev.get("ok", True)):
			tell_failure(spec.label, spec.name, note or "; ".join(ctx.errors))
		commit()
	except Exception:
		rollback()
		try:
			frappe.log_error(title=f"Studio job health write failed: {spec.name}", message=frappe.get_traceback())
		except Exception:
			pass
	finally:
		release_lock(spec.name, token)
	return {"job": spec.name, "status": "ok" if ok else "failed", "counts": dict(ctx.counts), "errors": list(ctx.errors)}


# ------------------------------------------------------------------ signals a check job writes


def write_signals(src: str, rows: Iterable[dict], today: date, ctx: Ctx | None = None) -> int:
	"""Write a check job's warnings for the day and resolve its rows of the day that are no longer true, so the
	list shrinks as problems are fixed. ``rows``: ``{key, level, text, owner, ids}``. Returns the number written."""
	keep = set()
	written = 0
	for r in rows:
		values = {
			"signal_date": today,
			"section": r.get("section", "signals"),
			"src": src,
			"signal_key": r["key"],
			"level": r.get("level", "warn"),
			**text_values(r["text"]),
			"owner_name": r.get("owner", ""),
			"ids_json": json.dumps(r.get("ids") or {}, ensure_ascii=False),
			"resolved": 0,
		}
		keep.add(signals.signal_name(today, values["section"], src, r["key"]))
		try:
			put_signal(values)
			written += 1
		except Exception as exc:
			if ctx is not None:
				ctx.fail(f"signal {r['key']}", exc)
	for old in frappe.get_all(
		"Studio Signal", filters={"src": src, "signal_date": today, "resolved": 0}, fields=["name"], limit_page_length=0
	):
		if old["name"] not in keep:
			frappe.db.set_value("Studio Signal", old["name"], "resolved", 1, update_modified=False)
	return written


def resolve_earlier(srcs: Iterable[str], today: date) -> int:
	"""Close the open rows of earlier days of these sources. ``write_signals`` replaces the rows of one day only, while the
	paid overview lists every open stop sign whatever its date, so a line from yesterday whose cause is gone would stay."""
	n = 0
	for old in frappe.get_all(
		"Studio Signal",
		filters={"src": ["in", list(srcs)], "signal_date": ["<", today.isoformat()], "resolved": 0},
		fields=["name"],
		limit_page_length=0,
	):
		frappe.db.set_value("Studio Signal", old["name"], "resolved", 1, update_modified=False)
		n += 1
	return n


def unique(items: Iterable[Any]) -> list:
	return list(dict.fromkeys(i for i in items if i))
