"""Phase 2: plan and move the work. Pieces, posts on the calendar, a 72-hour read, shoot changes.

Same rules as ``draft.py``: the model's words are resolved against the catalog the server loaded, an unknown or
ambiguous record becomes a warning and a question, and ``plan_*`` re-validates the (edited) draft against the database
at confirm and returns the Studio calls. Nothing here publishes: ``post_plan`` only plans a slot, and the posting
mode is left alone unless the person said it.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

import frappe

from jarz_social.services.studio import content, inbox_api, pieces_api, service_post
from jarz_social.services.studio import shoot as shoot_rules
from jarz_social.services.studio_assistant import draft as d
from jarz_social.services.studio_assistant import schema as sc
from jarz_social.services.studio_assistant.lines import T

STAGES = content.STAGES
#: Stages a person may NOT move a piece to: the system sets them (a cut is approved by ``approve``, a post makes a piece
#: Scheduled / Posted / Read) and "To edit" is reachable by hand only from Script (it needs the skip-shoot reason).
NEVER_MOVE_TO = ("Approved", "Scheduled", "Posted", "Read")
CHANNELS = service_post.CHANNELS
POSTING_MODES = service_post.POSTING_MODES
EDIT_FIELDS = ("title", "title_ar", "use", "persona", "situation", "layer", "route", "due_date", "note", "why")
SHOOT_FIELDS = ("title", "shoot_date", "shoot_time", "status", "place", "people", "kit", "notes")
INT_METRICS = ("views", "reach", "sends", "shares", "likes", "comments_count", "saves")
FLOAT_METRICS = ("hold3_pct", "avg_watch_s", "reel_len_s")
METRIC_NAMES = {
	"plays": "views", "view": "views", "comments": "comments_count", "comment": "comments_count", "hold": "hold3_pct",
	"hold3": "hold3_pct", "hold_3s": "hold3_pct", "hold3s": "hold3_pct", "avg_watch": "avg_watch_s", "watch": "avg_watch_s",
	"avg_watch_time": "avg_watch_s", "length": "reel_len_s", "reel_len": "reel_len_s", "reel_length": "reel_len_s",
	"share": "shares", "like": "likes", "save": "saves", "send": "sends",
}  # fmt: skip
CHOICES = {
	"use": content.USES,
	"persona": pieces_api.PERSONAS,
	"situation": pieces_api.SITUATIONS,
	"layer": pieces_api.LAYERS,
	"route": pieces_api.ROUTES,
}


# ---- helpers ---------------------------------------------------------------------------------


def iso(value: Any) -> str | None:
	"""A timestamp to the second, the form ``base_modified`` travels in (what the card showed is what is compared)."""
	if isinstance(value, datetime):
		return value.replace(microsecond=0).isoformat(sep=" ")
	return str(value)[:19] if value else None


def bag(act: dict[str, Any]) -> dict[str, str]:
	"""The model's ``fields`` list as ``{name: value}`` (names lower-cased; a later entry wins)."""
	out: dict[str, str] = {}
	for entry in act.get("fields") or []:
		if isinstance(entry, dict) and str(entry.get("name") or "").strip():
			out[str(entry["name"]).strip().lower().replace(" ", "_")] = str(entry.get("value") if entry.get("value") is not None else "").strip()
	return out


def enum_of(value: Any, allowed: tuple[str, ...], warnings: list[str] | None = None, what: str = "") -> str | None:
	"""The canonical spelling of ``value`` in ``allowed`` (case and spacing aside), else None (with a warning when said)."""
	raw = " ".join(str(value or "").split())
	if not raw:
		return None
	for item in allowed:
		if raw.casefold() == item.casefold():
			return item
	if warnings is not None:
		warnings.append(T("enum_bad", what=what, value=raw[:40]))
	return None


_ARABIC_MARKS = str.maketrans({"\u066b": ".", "\u066c": ",", "\u060c": ","})  # Arabic decimal point and thousands marks
#: The most a spoken or read number can sanely be: above these it is a mishearing, not a result.
MAX_INT_METRIC = 100_000_000
MAX_FLOAT_METRIC = {"hold3_pct": 100, "avg_watch_s": 3600, "reel_len_s": 3600}


def number_of(value: Any) -> float | None:
	"""A number from a spoken or typed value ("1,200", "3.4k", "45%"); None when it is not one."""
	raw = str(value if value is not None else "").translate(d._DIGITS).translate(_ARABIC_MARKS).strip().lower().replace(",", "").replace("%", "")
	m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*([km]?)", raw)
	if not m:
		return None
	return float(m.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[m.group(2)]


def need(allowed: Any, endpoint: str) -> None:
	if not allowed(endpoint):
		raise d.DraftInvalid(T("not_allowed"), permission=True)


def _post_of(act: dict[str, Any], ctx: dict[str, Any], warnings: list[str], asks: list[str]) -> dict[str, Any] | None:
	said = act.get("target") or act.get("piece")
	return d._pick(said, ctx.get("posts") or [], ("title", "piece_title"), warnings, asks, T("w_post"))


def _piece_of(said: Any, ctx: dict[str, Any], warnings: list[str], asks: list[str]) -> dict[str, Any] | None:
	return d._pick(said, ctx.get("pieces") or [], ("title", "title_ar"), warnings, asks, T("w_piece"))


def _slot(act: dict[str, Any], ctx: dict[str, Any], post: dict[str, Any] | None, warnings: list[str]) -> str | None:
	"""``YYYY-MM-DD HH:MM`` from the said date and time; a half-said one takes the rest from the post it moves."""
	day = d.parse_date(act.get("date"), ctx["today"], warnings, T("w_slot_date"))
	clock = d.parse_time(act.get("time"))
	if post and post.get("at") and (day or clock):  # nothing said about the slot: it stays as it is
		day = day or str(post["at"])[:10]
		clock = clock or (str(post["at"])[11:16] or None)
	return f"{day} {clock}" if day and clock else None


SLOT_GRACE = timedelta(minutes=5)


def _slot_ok(value: Any, field: str = "slot_time", future: bool = False) -> str:
	raw = str(value or "").strip().replace("T", " ")
	m = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})(?::\d{2})?", raw)
	if not m:
		raise d.DraftInvalid(T("slot_bad"), field)
	d._date_ok(m.group(1), field)
	if d.parse_time(f"{m.group(2)}:{m.group(3)}") is None:
		raise d.DraftInvalid(T("time_bad"), field)
	if future and datetime.strptime(f"{m.group(1)} {m.group(2)}:{m.group(3)}", "%Y-%m-%d %H:%M") < inbox_api._now() - SLOT_GRACE:
		raise d.DraftInvalid(T("slot_past"), field)  # a slot that is already gone: say another time
	return f"{m.group(1)}T{m.group(2)}:{m.group(3)}:00"


def _exists_row(doctype: str, name: Any, message_key: str, field: str) -> str:
	name = str(name or "").strip()
	if not name or not frappe.db.exists(doctype, name):
		raise d.DraftInvalid(T(message_key), field)
	return name


def _kw(**values: Any) -> dict[str, Any]:
	"""Only the arguments that were actually given: an endpoint leaves a field it is not sent alone."""
	return {k: v for k, v in values.items() if v is not None}


# ---- piece_new / piece_edit / piece_move -----------------------------------------------------


def build_piece_new(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	b = bag(act)
	title = d.text_of(act.get("title") or act.get("title_ar"), 200)
	fmt = enum_of(act.get("format"), sc.FORMATS, warnings, T("w_format"))
	draft = {
		"title": title,
		"title_ar": d.text_of(act.get("title_ar"), 200),
		"format": fmt,
		"flavour_ids": d.match_flavours(act.get("flavours") or [], ctx, warnings),
		"assignee": d._person(act.get("person"), ctx, warnings, asks, T("w_owner")),
		"due_date": d.parse_date(act.get("date") or b.get("due_date"), ctx["today"], warnings, T("w_due")),
		"note": d.long_text_of(act.get("body") or act.get("notes") or b.get("note"), 1500),
	}
	for key, allowed in CHOICES.items():
		draft[key] = enum_of(b.get(key), allowed, warnings, key)
	if not title:
		asks.append(T("ask_piece_title"))
	elif not fmt and not warnings:
		asks.append(T("ask_piece_format"))
	return d._out("piece_new", draft, warnings, asks, act)


def plan_piece_new(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	title = d._clean(data.get("title") or data.get("title_ar"), 200, "title", need=True)
	fmt = str(data.get("format") or "").strip().lower()
	if fmt not in sc.FORMATS:
		raise d.DraftInvalid(T("idea_format"), "format")
	flavours = [str(f) for f in data.get("flavour_ids") or [] if f]
	bad = [f for f in flavours if not d._exists("Studio Flavour", f)]
	if bad:
		raise d.DraftInvalid(T("flavour_missing", names=", ".join(bad)), "flavour_ids")
	extra: dict[str, Any] = {}
	for key, options in CHOICES.items():
		value = str(data.get(key) or "").strip()
		if value and value not in options:
			raise d.DraftInvalid(T("enum_bad", what=key, value=value[:40]), key)
		extra[key] = value or None
	return [
		d.step(
			"pieces.create",
			title,
			**_kw(
				title=title,
				format=fmt,
				title_ar=d._clean(data.get("title_ar"), 200, "title_ar"),
				flavour_ids=flavours or None,
				assignee=d._person_ok(data.get("assignee"), "assignee"),
				due_date=d._date_ok(data.get("due_date"), "due_date"),
				note=d._clean(data.get("note"), 1500, "note", long=True),
				**extra,
			),
		)
	]


def build_piece_edit(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	b = bag(act)
	piece = _piece_of(act.get("piece") or act.get("target"), ctx, warnings, asks)
	op = enum_of(act.get("to"), ("assign", "park", "unpark", "update"), None) or ""
	assignee = d._person(act.get("person"), ctx, warnings, asks, T("w_owner")) if act.get("person") else None
	changes: dict[str, Any] = {}
	for key in EDIT_FIELDS:  # only a value that was said and is valid: a wrong or empty one never clears a field
		value: Any = b.get(key) or None
		if value and key in CHOICES:
			value = enum_of(value, CHOICES[key], warnings, key)
		elif value and key == "due_date":
			value = d.parse_date(value, ctx["today"], warnings, T("w_due"))
		if value:
			changes[key] = value
	if not op:
		op = "assign" if (assignee and not changes) else "update"
	due = d.parse_date(act.get("date"), ctx["today"], warnings, T("w_due")) if op == "assign" else None
	reason = d.long_text_of(act.get("reason") or act.get("body"), 500)
	draft = {
		"piece_id": piece["id"] if piece else None,
		"piece_title": piece["title"] if piece else None,
		"op": op,
		"fields": changes if op == "update" else {},
		"assignee": assignee if op == "assign" else None,
		"due_date": due,
		"reason": reason if op == "park" else None,
		"base_modified": iso(frappe.db.get_value("Studio Piece", piece["id"], "modified")) if piece else None,
	}
	if not piece and not asks and not warnings:
		asks.append(T("ask_piece_which"))
	if op == "update" and not changes:
		asks.append(T("ask_edit_what"))
	if op == "assign" and not assignee and not (asks or warnings):
		asks.append(T("ask_assign_who"))
	if op == "park" and not reason:
		asks.append(T("ask_park_why"))
	return d._out("piece_edit", draft, warnings, asks, act)


_OP_ENDPOINT = {"update": "pieces.update", "assign": "pieces.assign", "park": "pieces.park", "unpark": "pieces.unpark"}


def plan_piece_edit(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	piece = _exists_row("Studio Piece", data.get("piece_id"), "pick_piece", "piece_id")
	op = str(data.get("op") or "update")
	if op not in _OP_ENDPOINT:
		raise d.DraftInvalid(T("draft_bad"), "op")
	need(allowed, _OP_ENDPOINT[op])
	title = str(data.get("piece_title") or piece)[:80]
	base = iso(data.get("base_modified"))
	if op == "update":
		fields = data.get("fields")
		if not isinstance(fields, dict) or not fields:
			raise d.DraftInvalid(T("ask_edit_what"), "fields")
		clean: dict[str, Any] = {}
		for key, value in fields.items():
			if key not in EDIT_FIELDS:
				raise d.DraftInvalid(T("field_not_here", name=str(key)[:40]), "fields")
			if key in CHOICES:
				if value and value not in CHOICES[key]:
					raise d.DraftInvalid(T("enum_bad", what=key, value=str(value)[:40]), "fields")
				clean[key] = value or None
			elif key == "due_date":
				clean[key] = d._date_ok(value, "fields")
			elif key == "title":
				clean[key] = d._clean(value, 200, "fields", need=True)
			else:
				clean[key] = d._clean(value, 1500 if key in ("note", "why") else 200, "fields", long=key in ("note", "why"))
		return [d.step("pieces.update", title, **_kw(piece_id=piece, fields=clean, base_modified=base))]
	if op == "assign":
		who = d._person_ok(data.get("assignee"), "assignee")
		if not who:
			raise d.DraftInvalid(T("ask_assign_who"), "assignee")
		kw: dict[str, Any] = {"piece_id": piece, "assignee": who}
		if data.get("due_date"):
			kw["due_date"] = d._date_ok(data.get("due_date"), "due_date")
		return [d.step("pieces.assign", title, **_kw(base_modified=base, **kw))]
	if op == "park":
		why = d._clean(data.get("reason"), 500, "reason", need=True, long=True)
		return [d.step("pieces.park", title, piece_id=piece, reason=why)]
	return [d.step("pieces.unpark", title, piece_id=piece)]


def build_piece_move(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	piece = _piece_of(act.get("piece") or act.get("target"), ctx, warnings, asks)
	to = enum_of(act.get("to"), STAGES, warnings, T("w_stage"))
	if to in NEVER_MOVE_TO:
		warnings.append(T("move_never", to=to))
		to = None
	reason = d.long_text_of(act.get("reason") or act.get("body"), 500)
	frm = piece["stage"] if piece else None
	if to == "To edit" and frm != "Script":
		warnings.append(T("move_never", to=to))
		to = None
	draft = {
		"piece_id": piece["id"] if piece else None,
		"piece_title": piece["title"] if piece else None,
		"from_stage": frm,
		"to": to,
		"reason": reason,
		"base_modified": iso(frappe.db.get_value("Studio Piece", piece["id"], "modified")) if piece else None,
	}
	if not piece and not asks and not warnings:
		asks.append(T("ask_piece_which"))
	if piece and not to and not warnings:
		asks.append(T("ask_move_to"))
	if piece and to and not reason and ((frm == "Script" and to == "To edit") or (frm in STAGES and STAGES.index(to) < STAGES.index(frm))):
		asks.append(T("ask_move_reason"))
	return d._out("piece_move", draft, warnings, asks, act)


def plan_piece_move(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	piece = _exists_row("Studio Piece", data.get("piece_id"), "pick_piece", "piece_id")
	to = str(data.get("to") or "").strip()
	if to not in STAGES:
		raise d.DraftInvalid(T("ask_move_to"), "to")
	frm = frappe.db.get_value("Studio Piece", piece, "stage")
	if to in NEVER_MOVE_TO or (to == "To edit" and frm != "Script"):
		raise d.DraftInvalid(T("move_never", to=to), "to")
	if frm == to:
		raise d.DraftInvalid(T("move_same", to=to), "to")
	reason = d._clean(data.get("reason"), 500, "reason", long=True)
	kw: dict[str, Any] = {"piece_id": piece, "to": to, "base_modified": iso(data.get("base_modified"))}
	if frm == "Script" and to == "To edit":
		if not reason:
			raise d.DraftInvalid(T("ask_move_reason"), "reason")
		kw["skip_shoot_reason"] = reason
	elif frm in STAGES and STAGES.index(to) < STAGES.index(frm):
		if not reason:
			raise d.DraftInvalid(T("ask_move_reason"), "reason")
		kw["reason"] = reason
	elif reason:
		kw["reason"] = reason
	return [d.step("pieces.move", str(data.get("piece_title") or piece)[:80] + " > " + to, **_kw(**kw))]


# ---- posts on the calendar -------------------------------------------------------------------


def build_post_plan(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	b = bag(act)
	post = d._pick(act.get("target"), ctx.get("posts") or [], ("title", "piece_title"), warnings, asks, T("w_post")) if act.get("target") else None
	piece = _piece_of(act.get("piece"), ctx, warnings, asks) if act.get("piece") else None
	if post and not piece and post.get("piece"):
		piece = next((p for p in ctx.get("pieces") or [] if p["id"] == post["piece"]), None)
	channel = enum_of(act.get("to") or b.get("channel"), CHANNELS, warnings, T("w_channel"))
	mode = enum_of(b.get("posting_mode"), POSTING_MODES, warnings, "posting_mode")
	slot = _slot(act, ctx, post, warnings)
	draft = {
		"post_id": post["id"] if post else None,
		"post_title": post["title"] if post else None,
		"piece_id": (piece or {}).get("id") or (post or {}).get("piece") or None,
		"piece_title": (piece or {}).get("title") or (post or {}).get("piece_title") or None,
		"version_id": None if post else ((piece or {}).get("current_version") or None),
		"channel": channel,
		"slot_time": slot,
		"caption": d.long_text_of(act.get("body"), 2200),
		"posting_mode": mode,
		"assignee": d._person(act.get("person"), ctx, warnings, asks, T("w_owner")) if act.get("person") else None,
		"base_modified": post["modified"] if post else None,
	}
	if not post and not draft["piece_id"] and not asks and not warnings:
		asks.append(T("ask_post_which"))
	if not post and draft["piece_id"]:
		if not channel and not any(T("w_channel") in w for w in warnings):
			asks.append(T("ask_channel"))
		if not slot:
			asks.append(T("ask_slot"))
		if not draft["version_id"]:
			warnings.append(T("piece_no_version"))
	return d._out("post_plan", draft, warnings, asks, act)


def plan_post_plan(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	post = str(data.get("post_id") or "").strip()
	piece = str(data.get("piece_id") or "").strip()
	if post:
		_exists_row("Social Post", post, "post_missing", "post_id")
	elif not piece:
		raise d.DraftInvalid(T("ask_post_which"), "piece_id")
	if piece:
		_exists_row("Studio Piece", piece, "piece_missing", "piece_id")
	channel = str(data.get("channel") or "").strip() or None
	if channel and channel not in CHANNELS:
		raise d.DraftInvalid(T("enum_bad", what="channel", value=channel[:40]), "channel")
	mode = str(data.get("posting_mode") or "").strip() or None
	if mode and mode not in POSTING_MODES:
		raise d.DraftInvalid(T("enum_bad", what="posting_mode", value=mode[:40]), "posting_mode")
	slot = _slot_ok(data.get("slot_time"), future=True) if data.get("slot_time") else None
	if not post and not (channel and slot):
		raise d.DraftInvalid(T("ask_slot") if channel else T("ask_channel"), "channel" if not channel else "slot_time")
	version = str(data.get("version_id") or "").strip() or None
	if version:
		of = frappe.db.get_value("Studio Version", version, "piece")
		if not of or (piece and of != piece):
			raise d.DraftInvalid(T("version_not_piece"), "version_id")
	caption = d._clean(data.get("caption"), 2200, "caption", long=True)
	kw = _kw(
		post_id=post or None,
		piece_id=piece or None,
		version_id=version,
		channel=channel,
		slot_time=slot,
		caption=caption,
		posting_mode=mode,
		assignee=d._person_ok(data.get("assignee"), "assignee"),
		base_modified=iso(data.get("base_modified")) if post else None,
	)
	return [d.step("calendar.post_set", str(data.get("post_title") or data.get("piece_title") or post or piece)[:80], **kw)]


def build_post_move(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	post = _post_of(act, ctx, warnings, asks)
	slot = _slot(act, ctx, post, warnings)
	draft = {
		"post_id": post["id"] if post else None,
		"post_title": post["title"] if post else None,
		"from_slot": post["at"] if post else None,
		"slot_time": slot,
		"base_modified": post["modified"] if post else None,
	}
	if not post and not asks and not warnings:
		asks.append(T("ask_post_which"))
	if post and not slot and not warnings:
		asks.append(T("ask_slot"))
	return d._out("post_move", draft, warnings, asks, act)


def plan_post_move(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	post = _exists_row("Social Post", data.get("post_id"), "pick_post", "post_id")
	slot = _slot_ok(data.get("slot_time"), future=True)
	return [d.step("calendar.post_move", str(data.get("post_title") or post)[:80], **_kw(post_id=post, slot_time=slot, base_modified=iso(data.get("base_modified"))))]


def build_post_wont(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	post = _post_of(act, ctx, warnings, asks)
	reason = d.long_text_of(act.get("reason") or act.get("body"), 500)
	draft = {"post_id": post["id"] if post else None, "post_title": post["title"] if post else None, "reason": reason}
	if not post and not asks and not warnings:
		asks.append(T("ask_post_which"))
	if not reason:
		asks.append(T("ask_wont_why"))
	return d._out("post_wont", draft, warnings, asks, act)


def plan_post_wont(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	post = _exists_row("Social Post", data.get("post_id"), "pick_post", "post_id")
	why = d._clean(data.get("reason"), 500, "reason", need=True, long=True)
	return [d.step("calendar.post_wont_post", str(data.get("post_title") or post)[:80], post_id=post, reason=why)]


def build_post_posted(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	post = _post_of(act, ctx, warnings, asks)
	link = str(act.get("url") or "").strip() or None
	if link and not re.match(r"^https?://\S+$", link, re.I):
		link = ("https://" + link) if "." in link and " " not in link else None
		if not link:
			warnings.append(T("link_bad"))
	draft = {"post_id": post["id"] if post else None, "post_title": post["title"] if post else None, "link": link}
	if not post and not asks and not warnings:
		asks.append(T("ask_post_which"))
	return d._out("post_posted", draft, warnings, asks, act)


def plan_post_posted(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	post = _exists_row("Social Post", data.get("post_id"), "pick_post", "post_id")
	link = str(data.get("link") or "").strip() or None
	if link and not re.match(r"^https?://\S+$", link, re.I):
		raise d.DraftInvalid(T("url_http"), "link")
	return [d.step("calendar.post_mark_posted", str(data.get("post_title") or post)[:80], **_kw(post_id=post, link=link))]


# ---- results_read ----------------------------------------------------------------------------


def metric_ok(key: str, value: Any) -> float | int | None:
	"""One metric as a number inside sane bounds, else None."""
	num = number_of(value)
	if num is None or num < 0:
		return None
	if key in INT_METRICS:
		return int(round(num)) if num <= MAX_INT_METRIC else None
	return num if num <= MAX_FLOAT_METRIC[key] else None


def _metrics(raw: dict[str, str], warnings: list[str]) -> dict[str, float | int]:
	out: dict[str, float | int] = {}
	for name, value in raw.items():
		key = METRIC_NAMES.get(name, name)
		if key not in INT_METRICS and key not in FLOAT_METRICS:
			continue
		num = metric_ok(key, value)
		if num is None:
			warnings.append(T("metric_bad", name=key, value=str(value)[:20]))
			continue
		out[key] = num
	if "avg_watch_s" in out and "reel_len_s" in out and out["avg_watch_s"] > out["reel_len_s"]:
		warnings.append(T("watch_over_len"))
		del out["avg_watch_s"]
	return out


def build_results_read(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	post = _post_of(act, ctx, warnings, asks)
	numbers = _metrics(bag(act), warnings)
	if has_image and numbers:
		warnings.append(T("check_numbers"))
	draft = {
		"post_id": post["id"] if post else None,
		"post_title": post["title"] if post else None,
		"bucket": "72h",
		"numbers": numbers,
		"from_photo": bool(has_image),
	}
	if not post and not asks and not warnings:
		asks.append(T("ask_post_which"))
	if not numbers:
		asks.append(T("ask_numbers"))
	return d._out("results_read", draft, warnings, asks, act)


def plan_results_read(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	post = _exists_row("Social Post", data.get("post_id"), "pick_post", "post_id")
	raw = data.get("numbers")
	if not isinstance(raw, dict) or not raw:
		raise d.DraftInvalid(T("ask_numbers"), "numbers")
	kw: dict[str, Any] = {}
	for key, value in raw.items():
		if key not in INT_METRICS and key not in FLOAT_METRICS:
			raise d.DraftInvalid(T("field_not_here", name=str(key)[:40]), "numbers")
		num = metric_ok(key, value)
		if num is None:
			raise d.DraftInvalid(T("metric_bad", name=key, value=str(value)[:20]), "numbers")
		kw[key] = num
	if kw.get("avg_watch_s") is not None and kw.get("reel_len_s") is not None and kw["avg_watch_s"] > kw["reel_len_s"]:
		raise d.DraftInvalid(T("watch_over_len"), "numbers")
	return [d.step("results.read_set", str(data.get("post_title") or post)[:80], post_id=post, bucket="72h", **kw)]


# ---- shoot_edit ------------------------------------------------------------------------------


def build_shoot_edit(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	b = bag(act)
	shoot = d._pick(act.get("shoot") or act.get("target"), ctx.get("shoots") or [], ("title",), warnings, asks, T("w_shoot"))
	shot = d._pick(act.get("shot"), ctx.get("shots") or [], ("what", "setup"), warnings, asks, T("w_shot")) if act.get("shot") else None
	if shot and not shoot:
		shoot = next((s for s in ctx.get("shoots") or [] if s["id"] == shot["shoot"]), None)
	changes: dict[str, Any] = {}
	for key in SHOOT_FIELDS:
		if key in b:
			changes[key] = b[key] or None
	if "shoot_date" in changes:
		changes["shoot_date"] = d.parse_date(changes["shoot_date"], ctx["today"], warnings, T("w_shoot_date"))
	if "shoot_time" in changes:
		changes["shoot_time"] = d.parse_time(changes["shoot_time"])
	if "status" in changes:
		changes["status"] = enum_of(changes["status"], shoot_rules.SHOOT_STATUSES, warnings, "status")
	if act.get("date") and "shoot_date" not in changes:
		changes["shoot_date"] = d.parse_date(act.get("date"), ctx["today"], warnings, T("w_shoot_date"))
	if act.get("time") and "shoot_time" not in changes:
		changes["shoot_time"] = d.parse_time(act.get("time"))
	assignee = d._person(act.get("person"), ctx, warnings, asks, T("w_shoot")) if act.get("person") else None
	new_shots = []
	for s in [s for s in act.get("shots") or [] if isinstance(s, dict)][: sc.MAX_SHOTS]:
		what = d.long_text_of(s.get("what"), 400)
		if what:
			try:
				secs = float(s.get("len_s") or 0)
			except (TypeError, ValueError):
				secs = 0.0
			new_shots.append({"what": what, "setup": d.text_of(s.get("setup"), 60), "len_s": secs if 0 < secs <= 600 else None})
	edit_shot = None
	if shot:
		said = d.long_text_of(act.get("body"), 400)
		edit_shot = {"shot_id": shot["id"], "was": shot["what"], "what": said}
		if not said:
			asks.append(T("ask_shot_new_text"))
	draft = {
		"shoot_id": shoot["id"] if shoot else None,
		"shoot_title": shoot["title"] if shoot else None,
		"fields": {k: v for k, v in changes.items() if v is not None},
		"assignee": assignee,
		"new_shots": new_shots,
		"edit_shot": edit_shot,
		"base_modified": iso(frappe.db.get_value("Studio Shoot", shoot["id"], "modified")) if shoot else None,
	}
	if not shoot and not asks and not warnings:
		asks.append(T("ask_shoot_which"))
	if shoot and not (draft["fields"] or assignee or new_shots or edit_shot) and not asks:
		asks.append(T("ask_edit_what"))
	return d._out("shoot_edit", draft, warnings, asks, act)


def plan_shoot_edit(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	shoot = _exists_row("Studio Shoot", data.get("shoot_id"), "shoot_missing", "shoot_id")
	title = str(data.get("shoot_title") or shoot)[:80]
	steps: list[dict[str, Any]] = []
	fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
	clean: dict[str, Any] = {}
	for key, value in fields.items():
		if key not in SHOOT_FIELDS:
			raise d.DraftInvalid(T("field_not_here", name=str(key)[:40]), "fields")
		if key == "shoot_date":
			clean[key] = d._date_ok(value, "fields")
		elif key == "shoot_time":
			clean[key] = d._time_ok(value, "fields")
		elif key == "status":
			if value not in shoot_rules.SHOOT_STATUSES:
				raise d.DraftInvalid(T("enum_bad", what="status", value=str(value)[:40]), "fields")
			clean[key] = value
		elif key == "title":
			clean[key] = d._clean(value, 200, "fields", need=True)
		else:
			clean[key] = d._clean(value, 1500, "fields", long=True)
	who = d._person_ok(data.get("assignee"), "assignee")
	if who:
		clean["assignee"] = who
	if clean:
		steps.append(d.step("shoots.update", title, shoot_id=shoot, fields=clean, base_modified=iso(data.get("base_modified"))))
	new_shots = [s for s in data.get("new_shots") or [] if isinstance(s, dict)]
	if len(new_shots) > sc.MAX_SHOTS:
		raise d.DraftInvalid(T("shots_max", n=sc.MAX_SHOTS), "new_shots")
	for s in new_shots:
		what = d._clean(s.get("what"), 400, "new_shots", need=True, long=True)
		kw: dict[str, Any] = {"shoot_id": shoot, "what": what, "setup": d._clean(s.get("setup"), 60, "new_shots")}
		try:
			secs = float(s.get("len_s") or 0)
		except (TypeError, ValueError):
			raise d.DraftInvalid(T("shot_len"), "new_shots") from None
		if secs > 0:
			kw["len_s"] = secs
		steps.append(d.step("shoots.shot_set", what, **kw))
	edit = data.get("edit_shot")
	if isinstance(edit, dict) and edit.get("shot_id"):
		shot = str(edit["shot_id"]).strip()
		if frappe.db.get_value("Studio Shot", shot, "shoot") != shoot:
			raise d.DraftInvalid(T("pick_shot"), "edit_shot")
		what = d._clean(edit.get("what"), 400, "edit_shot", need=True, long=True)
		steps.append(d.step("shoots.shot_set", what, shoot_id=shoot, shot_id=shot, what=what))
	if not steps:
		raise d.DraftInvalid(T("ask_edit_what"), "fields")
	return steps


BUILDERS = {
	"piece_new": build_piece_new,
	"piece_edit": build_piece_edit,
	"piece_move": build_piece_move,
	"post_plan": build_post_plan,
	"post_move": build_post_move,
	"post_wont": build_post_wont,
	"post_posted": build_post_posted,
	"results_read": build_results_read,
	"shoot_edit": build_shoot_edit,
}
PLANS = {
	"piece_new": plan_piece_new,
	"piece_edit": plan_piece_edit,
	"piece_move": plan_piece_move,
	"post_plan": plan_post_plan,
	"post_move": plan_post_move,
	"post_wont": plan_post_wont,
	"post_posted": plan_post_posted,
	"results_read": plan_results_read,
	"shoot_edit": plan_shoot_edit,
}
