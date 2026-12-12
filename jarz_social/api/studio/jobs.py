"""Studio data jobs (extension group, contract 1.13 + jobs; see docs/CONTRACT_NOTE_jobs.md).

The only way an agent runs a one-off fix on Studio data: ``list`` the registered jobs, ``preview`` one (a dry run that is
logged), ``apply`` it with that preview's id. ``apply_policy`` of the job decides who may apply. Data only: code work goes
through git, staging and a release.
"""

from __future__ import annotations

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import data_jobs_api as service


@studio_endpoint(roles=roles.LEAD_UP)
def list():
	return service.list_jobs()


@studio_endpoint(roles=(*roles.LEAD_UP, roles.V), write=True, idempotent=True)
def preview(job: str | None = None, params: Json = None, request_id: str = ""):
	return service.preview(job, params)


@studio_endpoint(roles=(roles.F, roles.V), write=True, idempotent=True)
def apply(job: str | None = None, params: Json = None, preview_run_id: str | None = None, request_id: str = ""):
	return service.apply(job, params, preview_run_id)


@studio_endpoint(roles=roles.LEAD_UP)
def runs(
	job: str | None = None, mode: str | None = None, limit: int | None = None, after: str | None = None, run_id: str | None = None
):
	"""The run log, newest first (contract 1.16: ``run_id`` returns that one run). A preview run carries everything an app needs
	to apply it from the founder's login: ``params`` (send them as they are), ``items``, ``item_count``, ``valid_until`` (2 hours),
	``expired`` and ``apply_policy``; then call ``jobs.apply(job, params, preview_run_id=run_id)``."""
	return service.runs(job, mode, limit, after, run_id)
