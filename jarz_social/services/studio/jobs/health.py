"""Job health (SYSTEM_DESIGN 4 "checks job, heartbeat: Keep ... with failure alerts").

Every runner records its own start, end, counts and errors (``base.run_job``) and tells the founder and lead when
a run fails. This job covers the other failure: a job that did not run at all. A job whose last run ended more than
twice its interval ago is reported once per incident (``job_failed``, route ``/today``) and its health line turns
bad on Today. A job that has never run is not reported (a fresh install has no history).

Runs in Shadow too, but only for the jobs that run in Shadow, and it raises no notification there (signals only).
It cannot see its own silence; the scheduler log shows that.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

from jarz_social.services.studio import jobs
from jarz_social.services.studio.jobs import base

OVERDUE_X = 2  # a job is overdue after this many intervals without a run


def decide(specs: Iterable[base.JobSpec], records: Mapping[str, Mapping[str, Any] | None], now: datetime, live: bool) -> list[dict]:
	"""The overdue jobs: ``{name, label, ended, overdue_min, alert}``. ``alert`` is False when this incident was
	already reported (``alerted_for`` equals the last end)."""
	out = []
	for spec in specs:
		if not live and not spec.shadow_ok:
			continue  # it is not supposed to run in Shadow
		rec = records.get(spec.name)
		ended = base.wall(rec.get("ended")) if rec else None
		if ended is None:
			continue
		limit = timedelta(minutes=spec.interval_min * OVERDUE_X)
		if now - ended <= limit:
			continue
		out.append(
			{
				"name": spec.name,
				"label": spec.label,
				"ended": ended,
				"overdue_min": int((now - ended - limit).total_seconds() // 60),
				"alert": rec.get("alerted_for") != rec.get("ended") and live,
			}
		)
	return out


def _flag(item: Mapping[str, Any], rec: Mapping[str, Any], ctx: base.Ctx) -> None:
	body = {k: v for k, v in rec.items() if k not in ("signal_date", "signal_name")}
	text = f"{item['label']}: has not run since {item['ended']:%d %b %H:%M} (more than twice its interval)."
	if item["alert"]:
		base.tell_failure(item["label"], item["name"], text)
		body["alerted_for"] = body.get("ended")
		ctx.count("alerts")
	base.write_record(item["name"], item["label"], base.wall(rec["signal_date"]).date(), body, False, text)


def _run(ctx: base.Ctx) -> None:
	specs = jobs.all_specs()
	records = {s.name: base.last_record(s.name) for s in specs if s.name != SPEC.name}
	overdue = decide([s for s in specs if s.name != SPEC.name], records, ctx.now, ctx.live)
	ctx.count("overdue", len(overdue))
	for item in overdue:
		ctx.item(f"flag {item['name']}", _flag, item, records[item["name"]], ctx)


SPEC = base.JobSpec("job_health", "Job health", 30, True, _run, "*/30 * * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
