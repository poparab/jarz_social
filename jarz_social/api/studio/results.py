"""Studio results endpoints (API_CONTRACT 3.13): the Sunday scorecard, 72-hour reads, by piece and by group."""

from __future__ import annotations

from datetime import date, datetime

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import paid_cycle
from jarz_social.services.studio import results as service
from jarz_social.services.studio import results_ratings

WITH_CREATORS = (roles.F, roles.L, roles.C)


@studio_endpoint(roles=WITH_CREATORS)
def scorecard(week_start: date | None = None):
	return service.scorecard(week_start)


@studio_endpoint(roles=WITH_CREATORS, write=True, idempotent=True)
def scorecard_note(
	week_start: date | None = None,
	review_notes: str | None = None,
	actions_agreed: str | None = None,
	line: Json = None,
	mark_reviewed: bool | None = None,
	base_modified: datetime | None = None,
	request_id: str = "",
):
	return service.scorecard_note(
		week_start, review_notes, actions_agreed, line, mark_reviewed, base_modified
	)


# ``from`` is a Python keyword and ``format`` a builtin: they arrive as from_date and fmt.
@studio_endpoint(roles=roles.LEAD_UP, aliases={"from": "from_date", "to": "to_date", "format": "fmt"})
def by_piece(
	from_date: date | None = None,
	to_date: date | None = None,
	fmt: str | None = None,
	persona: str | None = None,
	layer: str | None = None,
	sort: str | None = None,
	limit: int | None = None,
	after: str | None = None,
):
	return service.by_piece(from_date, to_date, fmt, persona, layer, sort, limit, after)


@studio_endpoint(roles=roles.LEAD_UP, aliases={"from": "from_date", "to": "to_date"})
def summary(from_date: date | None = None, to_date: date | None = None, group_by: str | None = None):
	return service.summary(from_date, to_date, group_by)


@studio_endpoint(roles=roles.LEAD_UP)
def ratings():
	return results_ratings.ratings()


@studio_endpoint(roles=WITH_CREATORS, write=True, idempotent=True)
def read_set(
	post_id: str | None = None,
	bucket: str | None = None,
	hold3_pct: float | None = None,
	views: int | None = None,
	reach: int | None = None,
	sends: int | None = None,
	shares: int | None = None,
	likes: int | None = None,
	comments_count: int | None = None,
	saves: int | None = None,
	avg_watch_s: float | None = None,
	reel_len_s: float | None = None,
	request_id: str = "",
):
	sent = {
		"hold3_pct": hold3_pct, "views": views, "reach": reach, "sends": sends, "shares": shares, "likes": likes,
		"comments_count": comments_count, "saves": saves, "avg_watch_s": avg_watch_s, "reel_len_s": reel_len_s,
	}  # fmt: skip
	return service.read_set(post_id, bucket, sent)


@studio_endpoint(roles=roles.LEAD_UP)
def link_health(days: int | None = None):
	"""How many of the Meta ads that spent in the last 60 days carry a creative, and the names of those that do not (contract 1.15)."""
	return paid_cycle.link_health(days)


@studio_endpoint(roles=roles.LEAD_UP)
def winning(days: int | None = None, by: str | None = None):
	"""What is winning (contract 1.15): the creatives with ad spend grouped by angle, hook, format, flavour, persona or origin
	over the last 30, 60 or 90 days, cheapest cost per purchase first."""
	return paid_cycle.winning(days, by)
