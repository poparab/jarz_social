"""Rating, RatingStats, RatingsResult (API_CONTRACT 2.3). DB: Studio Rating (``person`` is a person key)."""

from __future__ import annotations

from jarz_social.services.studio.derived import rating_stats_wire
from jarz_social.services.studio.wire._fmt import iso_dt, text_or_none

RATING_FIELDS = ["name", "version", "asset", "person", "score", "comment", "rated_at"]


def rating(row, people) -> dict:
	"""One ``Rating``. ``people``: a ``wire._people.People``."""
	return {
		"score": int(row.get("score") or 0),
		"comment": text_or_none(row.get("comment")),
		"person": people.key(row.get("person")),
		"rated_at": iso_dt(row.get("rated_at")),
	}


def stats(rows, people) -> dict:
	"""``RatingStats`` of a target's rating rows; ``waiting`` are the ``must_rate`` people who have not rated."""
	out = rating_stats_wire(rows, people.must_rate)
	out["waiting"] = people.refs(out["waiting"])
	return out


def result(rows, people) -> dict:
	"""``RatingsResult``: the stats and every rating, newest first."""
	ordered = sorted(
		rows, key=lambda r: (str(r.get("rated_at") or ""), str(r.get("name") or "")), reverse=True
	)
	return {"stats": stats(rows, people), "items": [rating(r, people) for r in ordered]}
