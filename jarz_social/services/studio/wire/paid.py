"""Round, RoundBrief, Ad, AdNumbers, QueueItem, PaidQueue, PaidDue, PaidOverview, Signal (API_CONTRACT 2.9).

DB: Studio Round, Studio Ad, Social Ad Daily (numbers), Studio Signal. Pure: the service looks everything up
(version briefs, piece summaries, numbers, hints) and passes it in. ``PieceRef`` and ``VersionBrief`` come from
``wire/version.py``; ``PieceSummary`` from ``wire/piece.py``.
"""

from __future__ import annotations

import json

from jarz_social.services.studio import stored_lines
from jarz_social.services.studio.timefmt import iso_date, iso_dt
from jarz_social.services.studio.wire._fmt import text_or_none
from jarz_social.services.studio.wire.actions import actions_for

ROUND_FIELDS = [
	"name",
	"round_code",
	"title",
	"launch_date",
	"assignee",
	"note",
	"archived",
	"creation",
	"modified",
]
AD_FIELDS = [
	"name", "ad_name", "piece", "version", "round", "adset", "social_ad", "meta_ad_id", "state", "queue_rank",
	"queue_note", "cbo_on", "state_set_at", "headline_ar", "headline_en", "primary_text", "note", "archived",
	"owner", "creation", "modified",
]  # fmt: skip
SIGNAL_FIELDS = [
	"name", "signal_date", "section", "src", "signal_key", "level", "text", "text_key", "text_params_json", "owner_name", "ids_json", "resolved",
]  # fmt: skip
NOT_SET = "Not set"


def state_of(value) -> str | None:
	return text_or_none(value)


def round_brief(row, d4, d7, n_ads: int) -> dict:
	return {
		"code": row.get("round_code") or row.get("name"),
		"title": text_or_none(row.get("title")),
		"launch_date": iso_date(row.get("launch_date")),
		"d4_date": iso_date(d4),
		"d7_date": iso_date(d7),
		"n_ads": int(n_ads),
	}


def round_(row, d4, d7, assignee, ads: list, roles=()) -> dict:
	"""``Round``; ``assignee``: ``PersonRef`` or None; ``ads``: ``[Ad]``."""
	counts: dict[str, int] = {}
	for a in ads:
		label = a["state_label"]
		counts[label] = counts.get(label, 0) + 1
	return {
		"code": row.get("round_code") or row.get("name"),
		"title": text_or_none(row.get("title")),
		"launch_date": iso_date(row.get("launch_date")),
		"d4_date": iso_date(d4),
		"d7_date": iso_date(d7),
		"assignee": assignee,
		"note": text_or_none(row.get("note")),
		"ads": ads,
		"state_counts": counts,
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Round", roles, row),
	}


def numbers(window_start, window_end, totals: dict) -> dict:
	"""``AdNumbers`` from the sums of Social Ad Daily rows in the window (``totals`` keys: spend, impressions, reach,
	purchases, purchase_value, clicks, video_plays_3s). Ratios are None when their divisor is 0."""
	spend = float(totals.get("spend") or 0)
	imps = int(totals.get("impressions") or 0)
	reach = int(totals.get("reach") or 0)
	purchases = int(totals.get("purchases") or 0)
	return {
		"window_start": iso_date(window_start),
		"window_end": iso_date(window_end),
		"spend": int(round(spend)),
		"impressions": imps,
		"reach": reach,
		"purchases": purchases,
		"purchase_value": int(round(float(totals.get("purchase_value") or 0))),
		"cpa": int(round(spend / purchases)) if purchases else None,
		"ctr": round(float(totals.get("clicks") or 0) / imps * 100, 2) if imps else None,
		"frequency": round(imps / reach, 2) if reach else None,
		"hold3": round(float(totals.get("video_plays_3s") or 0) / imps * 100, 1) if imps else None,
	}


def ad(row, *, piece, version, thumb, numbers_, windows, read_due, hint, roles=()) -> dict:
	"""``Ad``. ``piece``: ``PieceRef``; ``version``: ``VersionBrief``; ``thumb``: ``Media``; each or None."""
	state = state_of(row.get("state"))
	return {
		"id": row.get("name"),
		"name": row.get("ad_name"),
		"piece": piece,
		"version": version,
		"round_code": text_or_none(row.get("round")),
		"adset": text_or_none(row.get("adset")),
		"social_ad_id": text_or_none(row.get("social_ad")),
		"meta_ad_id": text_or_none(row.get("meta_ad_id")),
		"state": state,
		"state_label": state or NOT_SET,
		"queue_rank": int(row["queue_rank"]) if row.get("queue_rank") not in (None, "") else None,
		"queue_note": text_or_none(row.get("queue_note")),
		"cbo_on": iso_date(row.get("cbo_on")),
		"state_set_at": iso_dt(row.get("state_set_at")),
		"headline_ar": text_or_none(row.get("headline_ar")),
		"headline_en": text_or_none(row.get("headline_en")),
		"primary_text": text_or_none(row.get("primary_text")),
		"thumb": thumb,
		"numbers": numbers_,
		"windows": windows,
		"read_due": read_due,
		"hint": hint,
		"note": text_or_none(row.get("note")),
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Ad", roles, row),
	}


def queue_item(row, *, version, piece, ready_for_ads, queued_by, roles=()) -> dict:
	"""``QueueItem``; ``version``: ``VersionBrief``; ``piece``: ``PieceSummary``; ``queued_by``: ``PersonRef``."""
	return {
		"ad_id": row.get("name"),
		"version": version,
		"piece": piece,
		"queue_rank": int(row.get("queue_rank") or 0),
		"queue_note": text_or_none(row.get("queue_note")),
		"ready_for_ads": bool(ready_for_ads),
		"queued_by": queued_by,
		"queued_at": iso_dt(row.get("creation")),
		"actions": actions_for("QueueItem", roles, row),
	}


def due(kind, title, why, due_date, level, route, ad_id=None, round_code=None) -> dict:
	return {
		"kind": kind,
		"title": title,
		"why": why,
		"due_date": iso_date(due_date),
		"level": level,
		"route": route,
		"ad_id": ad_id,
		"round_code": round_code,
	}


def _ids(value) -> list[str]:
	try:
		data = json.loads(value) if isinstance(value, str) and value.strip() else (value or [])
	except ValueError:
		return []
	return [str(x) for x in data] if isinstance(data, list) else []


def signal(row, roles=()) -> dict:
	"""``Signal`` from a Studio Signal row."""
	return {
		"id": row.get("name"),
		"signal_date": iso_date(row.get("signal_date")),
		"section": row.get("section"),
		"src": row.get("src"),
		"key": row.get("signal_key"),
		"level": row.get("level"),
		"text": stored_lines.unpack(row.get("text_key"), row.get("text_params_json"), row.get("text")),
		"owner_name": text_or_none(row.get("owner_name")),
		"ids": _ids(row.get("ids_json")),
		"resolved": bool(row.get("resolved")),
		"route": "/paid",
		"actions": actions_for("Signal", roles, row),
	}
