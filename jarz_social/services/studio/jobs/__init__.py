"""Studio scheduled jobs. One module per job, each with a pure ``decide`` and a ``run(now=None)``; the shared runner
is ``base.run_job``. The cron lines live in ``hooks.py`` (scheduler section) and are checked against the specs here
by ``tests/studio/jobs/test_registry.py``. See ``README.md``."""

from __future__ import annotations

MODULES = (
	"reminders",
	"delivery",
	"reads72",
	"scorecard_fill",
	"repair",
	"actuals_pull",
	"ads_match",
	"paid_rules",
	"reconcile",
	"used_check",
	"caption_check",
	"completeness_check",
	"post_watch",
	"health",
)


def all_specs():
	"""The ``JobSpec`` of every job, in the order of ``MODULES``."""
	import importlib

	return [importlib.import_module(f"{__name__}.{m}").SPEC for m in MODULES]
