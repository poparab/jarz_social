"""Results shapes (API_CONTRACT 2.10): Read, Scorecard, PieceResult, ResultSummary and the AdBrief they carry.

DB: Post Results (``age_bucket`` 72h, ``avg_watch_time_ms``), Studio Scorecard (+ child ``lines``, ``added_by`` ->
``by``), Studio Piece, Social Post, Studio Ad. Pure functions; the caller passes everything already looked up.

The PieceSummary and PostSummary a result carries come from ``wire/piece.py`` and ``wire/post.py`` (through the
``Loader``): one serializer for each.
"""

from __future__ import annotations

from jarz_social.services.studio import actor, words
from jarz_social.services.studio.wire._fmt import iso_date, iso_dt, text_or_none
from jarz_social.services.studio.wire.actions import actions_for, register

REVIEW_ROLES = (actor.FOUNDER, actor.LEAD)

# (key, label, unit, DB field, rule key or fixed line, which side is good)
NUMBERS = (
	("orders", "Orders", "orders", "orders", None, None),
	("tagged_order_share", "Orders tagged by source", "%", "tagged_order_share", 90.0, "high"),
	("ad_spend", "Ad spend", "EGP", "ad_spend", None, None),
	("ad_purchases", "Ad purchases", "purchases", "ad_purchases", None, None),
	("cost_per_purchase", "Cost per purchase", "EGP", "cost_per_purchase", "again_max_cpp", "low"),
	("cpm", "Cost per 1,000 views", "EGP", "cpm", None, None),
	("cost_per_tagged_order", "Cost per tagged order", "EGP", "cost_per_tagged_order", None, None),
	("cost_per_new_customer", "Cost per new customer", "EGP", "cost_per_new_customer", "retire_new_customer_cpp", "low"),
	("frequency_max", "Highest frequency (7 days)", "x", "frequency_max", "freq_warn_7d", "low"),
	("new_creatives", "New creatives live", "ads", "new_creatives", None, None),
	("young_ad_spend_share", "Spend on ads under 7 days old", "%", "young_ad_spend_share", None, None),
	("hold3_avg", "3-second hold (average, diagnostic)", "%", "hold3_avg", None, None),
	("watch_avg_s", "Average watch time", "s", "watch_avg_s", None, None),
	("pieces_posted", "Pieces posted", "pieces", "pieces_posted", None, None),
	("whatsapp_first_reply_min", "WhatsApp median first reply", "min", "whatsapp_first_reply_min", 15.0, "low"),
)  # fmt: skip
PERSON_NUMBERS = ("whatsapp_first_reply_min",)
GATES = (
	("gate_pixel", "Gate 1: pixel fixed, 90% tagged"),
	("gate_holdout", "Gate 2: holdout read"),
	("gate_new_customer_cost", "Gate 3: cost within line"),
	("gate_frequency", "Gate 4: replacements live"),
	("gate_whatsapp", "Gate 5: first reply under 15 min"),
)
SCORECARD_FIELDS = (
	"name", "week_start", "week_end", "status", "gates_held_weeks", "review_notes", "actions_agreed",
	"reviewed_by", "reviewed_at", "modified", *[n[3] for n in NUMBERS], *[g[0] for g in GATES],
)  # fmt: skip


def _has(roles, *wanted) -> bool:
	have = set(roles or ())
	return actor.SYSTEM_MANAGER in have or bool(have.intersection(wanted))


@register("Scorecard")
def _scorecard_actions(roles, obj):
	out = []
	if _has(roles, *REVIEW_ROLES):
		out.append("note")
	if _has(roles, *REVIEW_ROLES, actor.CREATOR):
		out.append("add_line")
	if _has(roles, *REVIEW_ROLES) and obj.get("status") != "Reviewed":
		out.append("mark_reviewed")
	return out


# ---- Read ------------------------------------------------------------------------------------


def _num(row, key):
	if row is None or row.get(key) is None:
		return None
	return int(row[key])


def _flt(row, key):
	if row is None or row.get(key) is None:
		return None
	return float(row[key])


def _secs(row, key):
	if row is None or row.get(key) is None:
		return None
	return round(float(row[key]) / 1000.0, 3)


def read(post_id, piece_id, row, opens_on, due) -> dict:
	"""The 72-hour ``Read`` of a post: from its Post Results row, or the empty one still to file (``row`` None)."""
	filed = row is not None
	# an unfiled read needs only the 3-second hold; once filed, whatever the person left out is still addable
	missing = [k for k in ("hold3_pct", "sends", "reel_len_s") if filed and row.get(k) is None] or (
		[] if filed else ["hold3_pct"]
	)
	return {
		"post_id": post_id,
		"piece_id": piece_id,
		"bucket": "72h",
		"opens_on": iso_date(opens_on),
		"due": bool(due and not filed),
		"filed": filed,
		"reach": _num(row, "reach"),
		"views": _num(row, "views"),
		"shares": _num(row, "shares"),
		"saves": _num(row, "saves"),
		"likes": _num(row, "likes"),
		"comments_count": _num(row, "comments_count"),
		"avg_watch_s": _secs(row, "avg_watch_time_ms"),
		"total_watch_s": _secs(row, "total_watch_time_ms"),
		"skip_rate": _flt(row, "skip_rate"),
		"shares_per_reach": _flt(row, "shares_per_reach"),
		"fb_reach": _num(row, "fb_reach"),
		"fb_views": _num(row, "fb_views"),
		"hold3_pct": _flt(row, "hold3_pct"),
		"sends": _num(row, "sends"),
		"reel_len_s": _flt(row, "reel_len_s"),
		"source": text_or_none(row.get("source")) if filed else None,
		"entered_by": text_or_none(row.get("entered_by")) if filed else None,
		"pulled_at": iso_dt(row.get("pulled_at")) if filed else None,
		"missing": missing,
	}


# ---- Scorecard -------------------------------------------------------------------------------


def _value(row, field):
	v = row.get(field)
	return None if v is None else float(v)


def _ok(value, line, side):
	if value is None or line is None or side is None:
		return None
	return value >= line if side == "high" else value <= line


def _g(value) -> str:
	return f"{value:g}"


def scorecard_number(row, spec, line) -> dict:
	key, label, unit, field, _line, side = spec
	value = _value(row, field)
	if value is None:
		source = "missing"
	else:
		source = "person" if key in PERSON_NUMBERS else "system"
	return {
		"key": key,
		"label": words.line(f"metric.{key}"),
		"value": value,
		"unit": unit,
		"line": line,
		"ok": _ok(value, line, side),
		"source": source,
	}


def scorecard_gates(row, lines) -> list[dict]:
	"""``lines``: the rule lines by number key. The detail is a plain reading of the number behind the gate."""
	tagged = _value(row, "tagged_order_share")
	cpp = _value(row, "cost_per_purchase")
	cpp_line = lines.get("cost_per_purchase")
	reply = _value(row, "whatsapp_first_reply_min")
	detail = {
		"gate_pixel": None if tagged is None else words.line("scorecard.tagged", x=_g(tagged)),
		"gate_holdout": None,
		"gate_new_customer_cost": None
		if cpp is None or cpp_line is None
		else words.line("scorecard.against", a=_g(cpp), b=_g(cpp_line)),
		"gate_frequency": None,
		"gate_whatsapp": words.line("scorecard.not_entered") if reply is None else words.line("scorecard.minutes", x=_g(reply)),
	}
	return [{"key": k, "label": words.line(f"metric.{k}"), "ok": bool(row.get(k)), "detail": detail[k]} for k, label in GATES]


def scorecard_line(row, by) -> dict:
	"""Child row of Studio Scorecard (``added_by`` is the wire ``by``)."""
	return {
		"label": row.get("label") or "",
		"value": text_or_none(row.get("value")),
		"source": row.get("source") or "person",
		"by": by,
		"at": iso_dt(row.get("at")),
	}


def scorecard(row, lines, lines_by_rule, reviewer, roles=()) -> dict:
	"""``lines``: built ScorecardLine dicts; ``lines_by_rule``: ``{number key: rule line or None}``."""
	return {
		"id": row.get("name"),
		"week_start": iso_date(row.get("week_start")),
		"week_end": iso_date(row.get("week_end")),
		"status": row.get("status"),
		"numbers": [scorecard_number(row, spec, lines_by_rule.get(spec[0])) for spec in NUMBERS],
		"gates": scorecard_gates(row, lines_by_rule),
		"gates_held_weeks": int(row.get("gates_held_weeks") or 0),
		"lines": lines,
		"review_notes": text_or_none(row.get("review_notes")),
		"actions_agreed": text_or_none(row.get("actions_agreed")),
		"reviewed_by": reviewer,
		"reviewed_at": iso_dt(row.get("reviewed_at")),
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Scorecard", roles, row),
	}


# ---- PieceResult pieces ----------------------------------------------------------------------


def ad_brief(ad, round_code) -> dict:
	"""``AdBrief`` from a Studio Ad row (``ad_name`` -> ``name``). The thumb stays null: an ad has no file of its own."""
	return {
		"id": ad.get("name"),
		"name": ad.get("ad_name") or ad.get("name"),
		"round_code": text_or_none(round_code),
		"state": text_or_none(ad.get("state")),
		"thumb": None,
	}


def piece_result(summary, posts, reads, ads, best_views, best_hold3) -> dict:
	return {
		"piece": summary,
		"posts": posts,
		"reads": reads,
		"ads": ads,
		"best_views": best_views,
		"best_hold3": best_hold3,
	}


# ---- ResultSummary ---------------------------------------------------------------------------


def result_group(key, label, pieces, posts, reads, avg_views, avg_hold3, ads, spend, purchases) -> dict:
	return {
		"key": key,
		"label": label,
		"pieces": pieces,
		"posts": posts,
		"reads": reads,
		"avg_views": avg_views,
		"avg_hold3": avg_hold3,
		"ads": ads,
		"spend": int(round(spend)),
		"purchases": int(purchases),
	}


def result_summary(date_from, date_to, group_by, groups) -> dict:
	return {"from": iso_date(date_from), "to": iso_date(date_to), "group_by": group_by, "groups": groups}
