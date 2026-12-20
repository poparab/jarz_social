"""PieceSummary, Piece and the small shapes inside them (API_CONTRACT 2.3). DB: Studio Piece with the children
``script_lines`` (Studio Script Line) and ``flavours`` (Studio Piece Flavour).

The most reused serializers of the app: lists, the board, the week, the approve card and the piece page all
come through ``summary`` and ``piece``. Pure: the service passes in everything already looked up.
"""

from __future__ import annotations

import json

from jarz_social.services.studio import derived, stored_lines, words
from jarz_social.services.studio.wire._fmt import iso_dt, text_or_none
from jarz_social.services.studio.wire.actions import actions_for

PIECE_FIELDS = [
	"name", "legacy_id", "title", "title_ar", "format", "use", "series", "persona", "situation", "layer", "level",
	"no_flavour", "launch", "stage", "parked", "parked_by", "parked_at", "rejected_reason", "rejected_by", "rejected_at", "assignee", "assignee_team", "due_date",
	"route", "lane", "batch", "skip_shoot_reason", "script_len", "script_opening", "script_screen_ar",
	"script_screen_en", "script_block", "script_holds", "script_notes", "own_text", "ad_copy", "note", "note_lines_json", "why", "score",
	"source_key", "current_version", "verdict_label", "verdict_phase", "verdict_stale", "next_post", "paid_state",
	"archived", "owner", "creation", "modified",
	"ad_decision", "ad_decision_reason", "ad_decision_by", "ad_decision_at", "ad_decision_version", "origin", "parent_piece",
	"reference", "why_it_won", "angle", "hook", "campaign", "idea_group", "hook_no",
]  # fmt: skip
SCRIPT_LINE_FIELDS = ["parent", "lang", "t", "line", "idx"]


_NOT_ASKED = object()  # ``paid_result`` is left out of a summary the caller did not ask it for


def holds_of(value) -> list[str]:
	"""``script_holds`` is a JSON list of strings kept as text; plain lines are accepted too."""
	text = str(value or "").strip()
	if not text:
		return []
	try:
		data = json.loads(text)
		if isinstance(data, list):
			return [str(h).strip() for h in data if str(h).strip()]
	except ValueError:
		pass
	return [ln.strip() for ln in text.splitlines() if ln.strip()]


def script(row, lines) -> dict:
	"""``Script``; ``lines`` are the Studio Script Line child rows."""
	return {
		"length": text_or_none(row.get("script_len")),
		"opening": text_or_none(row.get("script_opening")),
		"screen_ar": text_or_none(row.get("script_screen_ar")),
		"screen_en": text_or_none(row.get("script_screen_en")),
		"block": text_or_none(row.get("script_block")),
		"holds": holds_of(row.get("script_holds")),
		"notes": text_or_none(row.get("script_notes")),
		"lines": [
			{"lang": r.get("lang"), "t": text_or_none(r.get("t")), "line": r.get("line") or ""}
			for r in sorted(lines, key=lambda r: r.get("idx") or 0)
		],
	}


def paid_state_of(value) -> str | None:
	return text_or_none(value)


def _level(value):
	return int(value) if value not in (None, "", 0) else None


def summary(
	row,
	*,
	flavours,
	assignee,
	picture,
	verdict,
	current_version,
	next_post,
	blocked,
	roles=(),
	action_state=None,
	waiting_for=None,
	ad_decision=None,
	paid_result=_NOT_ASKED,
	campaign_title=None,
) -> dict:
	"""``PieceSummary``. ``flavours``: ``[FlavourRef]``; ``assignee``: ``PersonRef``; ``picture``: ``Media``;
	``verdict``: ``VerdictBrief``; ``current_version``: ``VersionBrief``; ``next_post``: ``PostBrief``;
	``blocked``: ``Blocked``; each or None."""
	state = dict(row)
	state.update(action_state or {})
	out = {
		"id": row.get("name"),
		"legacy_id": text_or_none(row.get("legacy_id")),
		"title": row.get("title"),
		"title_ar": text_or_none(row.get("title_ar")),
		"format": row.get("format"),
		"use": text_or_none(row.get("use")),
		"stage": row.get("stage"),
		"parked": text_or_none(row.get("parked")),
		"rejected": text_or_none(row.get("rejected_reason")),
		"persona": text_or_none(row.get("persona")),
		"situation": text_or_none(row.get("situation")),
		"layer": text_or_none(row.get("layer")),
		"level": _level(row.get("level")),
		"series": text_or_none(row.get("series")),
		"flavours": flavours,
		"no_flavour": bool(row.get("no_flavour")),
		"assignee": assignee,
		"assignee_team": text_or_none(row.get("assignee_team")),
		"due_date": _date(row.get("due_date")),
		"picture": picture,
		"verdict": verdict,
		"current_version": current_version,
		"next_post": next_post,
		"paid_state": paid_state_of(row.get("paid_state")),
		"use_lane": derived.use_lane(row.get("use")),
		"waiting_for": waiting_for,
		"blocked": blocked,
		"modified": iso_dt(row.get("modified")),
		"actions": actions_for("Piece", roles, state),
		# contract 1.15 (paid cycle): all additive
		"ad_decision": ad_decision,
		"origin": text_or_none(row.get("origin")) or "new",
		"parent_piece": text_or_none(row.get("parent_piece")),
		"reference": text_or_none(row.get("reference")),
		"why_it_won": text_or_none(row.get("why_it_won")),
		"angle": text_or_none(row.get("angle")),
		"hook": text_or_none(row.get("hook")),
		# contract 1.22 (campaigns): additive
		"campaign": text_or_none(row.get("campaign")),
		"campaign_title": text_or_none(campaign_title),
		"idea_group": text_or_none(row.get("idea_group")),
		"hook_no": text_or_none(row.get("hook_no")),  # h1, h2, h3 (``hook`` stays the hook-type label)
	}
	if paid_result is not _NOT_ASKED:  # only where the contract lists it (get, library, paid_view, review): the reads cost queries
		out["paid_result"] = paid_result
	return out


def ad_decision_wire(row, people) -> dict | None:
	"""``AdDecision`` (contract 1.15) from the piece's ``ad_decision*`` fields, or None while there is no call."""
	decision = text_or_none(row.get("ad_decision"))
	if not decision:
		return None
	return {
		"decision": decision,
		"reason": text_or_none(row.get("ad_decision_reason")),
		"by": people.key(row.get("ad_decision_by")) if row.get("ad_decision_by") else None,
		"at": iso_dt(row.get("ad_decision_at")),
	}


def _date(value):
	from jarz_social.services.studio.timefmt import iso_date

	return iso_date(value)


def history_item(at, by, field, old, new, summary_text) -> dict:
	return {
		"at": iso_dt(at),
		"by": by,
		"field": field,
		"old": text_or_none(old),
		"new": text_or_none(new),
		"summary": summary_text,
	}


def ad_brief(row, thumb) -> dict:
	"""``AdBrief`` from a Studio Ad row; ``round_code`` is the Studio Round name (its code)."""
	return {
		"id": row.get("name"),
		"name": row.get("ad_name"),
		"round_code": text_or_none(row.get("round")),
		"state": text_or_none(row.get("state")),
		"thumb": thumb,
	}


def shot_brief(shot_row, shoot_row) -> dict:
	"""``ShotBrief`` from a Studio Shot row and its Studio Shoot row."""
	from jarz_social.services.studio.timefmt import iso_date

	return {
		"id": shot_row.get("name"),
		"shoot_id": shot_row.get("shoot"),
		"shoot_title": (shoot_row or {}).get("title") or "",
		"shoot_date": iso_date((shoot_row or {}).get("shoot_date")),
		"what": shot_row.get("what") or "",
		"done": bool(shot_row.get("done")),
	}


def piece(
	row,
	*,
	base: dict,
	script_wire: dict,
	launch,
	parked_by,
	versions,
	posts,
	reads,
	ads,
	shots,
	verdicts,
	gate,
	next_moves,
	history,
	history_total: int,
	variations=(),
) -> dict:
	"""The full ``Piece``: the summary (``base``, from ``summary``) plus script, text fields, versions, posts,
	reads, ads, shots, verdicts, the machine gate, the allowed moves and the newest history."""
	out = dict(base)
	out.update(
		{
			"route": text_or_none(row.get("route")),
			"lane": text_or_none(row.get("lane")),
			"batch": text_or_none(row.get("batch")),
			"skip_shoot_reason": text_or_none(row.get("skip_shoot_reason")),
			"script": script_wire,
			"own_text": text_or_none(row.get("own_text")),
			"ad_copy": text_or_none(row.get("ad_copy")),
			"note": stored_lines.render_text(text_or_none(row.get("note")), row.get("note_lines_json")),
			"why": text_or_none(row.get("why")),
			"score": text_or_none(row.get("score")),
			"source_key": text_or_none(row.get("source_key")),
			"launch": launch,
			"parked_by": parked_by,
			"parked_at": iso_dt(row.get("parked_at")),
			"rejected_by": text_or_none(row.get("rejected_by")),
			"rejected_at": iso_dt(row.get("rejected_at")),
			"created": iso_dt(row.get("creation")),
			"versions": versions,
			"posts": posts,
			"reads": reads,
			"ads": ads,
			"shots": shots,
			"verdicts": verdicts,
			"gate": gate,
			"next_moves": next_moves,
			"history": history,
			"history_total": int(history_total),
			"variations": list(variations),  # contract 1.15: the pieces that began as variations of this one
		}
	)
	return out


# ---- history (core Version rows of a Studio Piece, ``track_changes``) ----------------------------------------

_SKIP_HISTORY_FIELDS = (
	"modified", "modified_by", "idx", "creation", "owner", "docstatus",
	"ad_decision_by", "ad_decision_at", "ad_decision_version",  # the words of ``ad_decision`` and its reason carry them
)  # fmt: skip
_LABELS = (
	"due_date", "assignee", "assignee_team", "title", "title_ar", "use", "route", "lane", "note", "parked", "stage",
)  # the words for them: ``hlabel.<field>`` in words/


def _history_summary(field, old, new, people):
	def name(key):
		ref = people.key(key) if key else None
		return ref["full_name"] if ref else None

	if field == "stage":
		if old:
			return words.line("hist.moved", old=words.term("stage", old), new=words.term("stage", new))
		return words.line("hist.started", new=words.term("stage", new))
	if field == "parked":
		return words.line("hist.parked", new=new) if new else words.line("hist.unparked")
	if field == "assignee":
		return words.line("hist.assigned", name=name(new)) if new else words.line("hist.unassigned")
	if field == "ad_decision":
		if new == "taken":
			return words.line("hist.ad_taken")
		if new == "refused":
			return words.line("hist.ad_refused")
		if new == "edit_asked":
			return words.line("hist.ad_edit_asked")
		return words.line("hist.ad_cleared")
	if field == "ad_decision_reason":
		return words.line("hist.ad_reason", reason=new) if new else words.line("hist.ad_reason_off")
	if field == "assignee_team":
		return words.line("hist.team", team=words.term("team", new)) if new else words.line("hist.team_off")
	if field == "due_date":
		return words.line("hist.due", new=new) if new else words.line("hist.due_off")
	label = words.term("hlabel", field) if field in _LABELS else field.replace("_", " ")
	return words.line("hist.changed", label=label)


def history_items(rows, people) -> list[dict]:
	"""``[HistoryItem]`` newest first from core Version rows (``creation``, ``owner``, ``data`` JSON with
	``changed: [[field, old, new], ...]``)."""
	items = []
	for r in sorted(rows, key=lambda r: str(r.get("creation") or ""), reverse=True):
		try:
			data = json.loads(r.get("data") or "{}")
		except ValueError:
			continue
		for change in data.get("changed") or []:
			if len(change) < 3 or change[0] in _SKIP_HISTORY_FIELDS:
				continue
			field, old, new = change[0], change[1], change[2]
			items.append(
				history_item(
					r.get("creation"),
					people.user(r.get("owner")),
					field,
					old,
					new,
					_history_summary(field, old, new, people),
				)  # fmt: skip
			)
	return items
