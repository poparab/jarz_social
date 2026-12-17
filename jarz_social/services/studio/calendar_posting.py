"""The ``calendar`` writes (API_CONTRACT 3.7): ``post_set``, ``post_move``, ``post_wont_post``,
``post_mark_posted``, ``post_retry`` and ``frame_set``.

The rules are the ones of DATA_MODEL 5.1 and 12.3 (``post_rules``) and the checks of 11 (``calendar_checks``).
A write that would add a blocking check is refused BEFORE anything is saved: the facts are read once as they are
and once with the proposed post swapped in (``calendar_facts.load_check_facts(override=...)``), so nothing is
written and nothing needs rolling back. New warnings come back in ``PostResult.warnings``.

Posts leave Draft, Checked and Scheduled only through the Social Post controller (``scheduling.advance`` and the
publisher own the rest); a hand post is closed here with the controller's own checks. After every change the
piece is re-staged (the Social Post controller calls ``lifecycle.on_post_changed``; ``on_post_published`` is called here).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import frappe

from jarz_social.services.studio import language, rejected
from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import (
	approval,
	derived,
	flavours,
	lifecycle,
	lifecycle_facts,
	notify,
	post_rules,
	words,
)
from jarz_social.services.studio import calendar_checks as checks
from jarz_social.services.studio import calendar_facts as facts_loader
from jarz_social.services.studio import load as load_mod
from jarz_social.services.studio.calendar_api import post_get
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioGateError,
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioStaleError,
	StudioValidationError,
)
from jarz_social.services.studio.gate import problem
from jarz_social.services.studio.load import get_all
from jarz_social.services.studio.timefmt import parse_dt

POST = "Social Post"
NEW = "NEW-POST"
MAX_CAPTION = 6000
MAX_NOTE = 2000
MAX_LINK = 500
TEAMS = ("creators", "claude")
MODES = ("By system", "By hand")
# What a person may do to a post in each state (DATA_MODEL 12.3).
OPEN_STATES = ("Draft", "Checked", "Scheduled", "Failed")
FORMAT_CHANNEL = {"reel": "Feed reel", "trial": "Trial reel", "carousel": "Feed carousel", "static": "Feed static", "story": "Story"}
ROW_FIELDS = [
	*dict.fromkeys(
		[
			"name", "title", "studio_piece", "studio_version", "studio_channel", "slot_time", "status", "workflow_state", "posting_mode",
			"assignee", "assignee_team", "moment", "moment_offset_days", "caption", "caption_ready", "post_how", "studio_note",
			"skip_reason", "posted_by", "posted_how", "published_at", "ig_permalink", "fb_permalink", "approval_hash", "content_hash",
			"approved_by", "last_error", "attempts", "studio_fail_kind", "modified", "lang", "caption_ar", "caption_en",
		]
	)
]  # fmt: skip


# ------------------------------------------------------------------ helpers


def _roles() -> list[str]:
	return actors.user_roles()


def _me() -> str:
	"""Who to write as ``posted_by``: the Studio Person key, else the login."""
	return actors.person_for_user() or frappe.session.user


def _row(post_id) -> dict:
	rows = frappe.get_all(POST, filters={"name": post_id}, fields=ROW_FIELDS, limit_page_length=1) if post_id else []
	if not rows or not (rows[0].get("studio_channel") or rows[0].get("studio_piece")):
		raise StudioNotFoundError()
	return dict(rows[0])


def _state(row) -> str:
	return row.get("status") or row.get("workflow_state") or "Draft"


def _fresh(post_id) -> dict:
	return post_get(post_id)


def _stale(row, base_modified):
	if base_modified is None or row.get("modified") is None:
		return
	if parse_dt(row["modified"]).replace(microsecond=0) > parse_dt(base_modified).replace(microsecond=0):
		raise StudioStaleError(_fresh(row["name"]))


def _story_only(roles, channel):
	"""A Story Lead handles story posts only."""
	if actors.can_review(roles):
		return
	if actors.STORY_LEAD in roles and channel == "Story":
		return
	raise StudioNotPermittedError("You can only do this to a story post.")


def _need(value, field, what=None):
	if value is None or (isinstance(value, str) and not value.strip()):
		raise StudioValidationError(f"{what or field} is needed.", field=field)
	return value.strip() if isinstance(value, str) else value


def _text(value, field, limit):
	if value is None:
		return None
	text = str(value).strip()
	if len(text) > limit:
		raise StudioValidationError(f"{field} can be at most {limit} characters.", field=field)
	return text or None


def _gate(code, message):
	raise StudioGateError([problem(code, message)], message=message)


def _save(name, values, state=None, **flags):
	"""Save the post through its controller (its checks run). ``state`` sets status and workflow_state together."""
	doc = frappe.get_doc(POST, name)
	for k, v in values.items():
		doc.set(k, v)
	if state:
		doc.set("workflow_state", state)
		doc.set("status", state)
		doc.flags.ignore_workflow = True
	for k, v in flags.items():
		setattr(doc.flags, k, v)
	doc.save(ignore_permissions=True)
	return doc


def _check_item(r) -> dict:
	return {"code": r["code"], "severity": r["level"], "message": r["message"]}


def _problems(rows) -> list[dict]:
	return [problem(r["code"], r["message"]) for r in rows]


def _result(post_id, warnings=()) -> dict:
	return {"post": _fresh(post_id), "warnings": list(warnings)}


def _piece_facts(piece_name) -> dict | None:
	if not piece_name:
		return None
	piece = frappe.db.get_value(
		"Studio Piece", piece_name, ["name", "title", "format", "use", "stage", "parked", "archived", "current_version", "persona", "situation"], as_dict=True
	)  # fmt: skip
	return dict(piece) if piece else None


def _flavour_problems(piece_name, day, moment_flavour) -> list[str]:
	"""The old ``flavour_date_problem``: each flavour of the piece that is not on sale on ``day``."""
	names = get_all("Studio Piece Flavour", filters={"parent": piece_name, "parenttype": "Studio Piece"}, fields=["flavour"], parent_doctype="Studio Piece") if piece_name else []
	out = []
	for r in names:
		f = frappe.db.get_value("Studio Flavour", r["flavour"], ["name", "flavour_name", "status", "available_from", "available_to", "archived"], as_dict=True)
		if not f:
			continue
		out.append(
			{
				"id": f["name"], "name": f.get("flavour_name") or f["name"], "status": f.get("status"),
				"available_from": facts_loader.iso_day(f.get("available_from")), "available_to": facts_loader.iso_day(f.get("available_to")),
				"is_live": flavours.is_live(dict(f), day),
			}
		)  # fmt: skip
	return checks.flavour_date_problems(out, day, [moment_flavour] if moment_flavour else [])


def _moment(moment_id) -> dict:
	m = frappe.db.get_value("Studio Moment", moment_id, ["name", "kind", "effective_date", "date", "flavour", "parent_moment", "archived"], as_dict=True) if moment_id else None
	if not m or m.get("archived"):
		raise StudioValidationError("That moment is not there.", field="moment_id")
	if not (m.get("effective_date") or m.get("date")):
		raise StudioValidationError("That moment has no date yet.", field="moment_id")
	return dict(m)


def _launch_flavour_of_moment(moment_id) -> str | None:
	"""The flavour of the launch a moment belongs to, when it is one."""
	seen = set()
	name = moment_id
	while name and name not in seen:
		seen.add(name)
		m = frappe.db.get_value("Studio Moment", name, ["kind", "flavour", "parent_moment"], as_dict=True)
		if not m:
			return None
		if m.get("kind") == "launch":
			return m.get("flavour")
		name = m.get("parent_moment")
	return None


def _guard(post_name, new_row, changed: bool, day: str):
	"""Refuse a write that adds a blocking check; return the warnings it adds. Nothing has been written yet."""
	if not changed:
		return []
	today = load_mod.cairo_now().date()
	span = max(60, (date.fromisoformat(day) - today).days + 1) if day else 60
	before = facts_loader.run(span)
	after = facts_loader.run(span, override={post_name: new_row})
	added = checks.new_problems(before, after)
	hard = checks.blocks(added)
	if hard:
		raise StudioGateError(_problems(hard), message=hard[0]["message"])
	return [_check_item(r) for r in checks.warns(added)]


def _tell_assigned(person_key, post_name, title):
	user = frappe.db.get_value("Studio Person", person_key, "user")
	if user and user != frappe.session.user:
		notify.notify(
			"assigned", [user], words.line("note.post_yours", title=title), words.line("note.post_assigned_body"),
			(POST, post_name), f"/calendar/post/{post_name}",
		)


# ------------------------------------------------------------------ post_set / post_move


def _plan(post_id, given: dict, base_modified, *, move: bool, bot: bool = False) -> dict:
	"""The shared body of ``post_set`` and ``post_move``. ``given``: what the client sent (UNSET already removed);
	``slot_time`` is a naive Cairo datetime. Returns ``PostResult``."""
	roles = _roles()
	row = _row(post_id) if post_id else None
	creating = row is None
	state = _state(row) if row else "Draft"
	reopen = False

	if row:
		_stale(row, base_modified)
		if state == "Published":
			if move:
				raise StudioAlreadyDoneError(current=_fresh(post_id), message="This post has already gone out, so it cannot move.")
			_gate("published", "This post has already gone out, so it cannot be changed.")
		if state == "Publishing":
			_gate("publishing", "This post is being sent right now. Try again in a minute.")
		if state == "Cancelled":
			if move or bot or not actors.is_founder(roles):
				_gate("cancelled", "This post will not go out. Only Abdelrahman can bring it back." if not move else "This post will not go out, so it cannot move.")
			reopen = True
	piece_name = given.get("piece_id") or (row or {}).get("studio_piece")
	channel = given.get("channel") or (row or {}).get("studio_channel")
	piece = _piece_facts(piece_name)
	if state != "Cancelled" or given.get("slot_time") or given.get("piece_id"):
		rejected.refuse_if_rejected(piece_name)  # no post or slot for a rejected piece (closing one stays possible)
	version = None
	if given.get("version_id"):
		version = frappe.db.get_value("Studio Version", given["version_id"], ["name", "piece", "is_current"], as_dict=True)
		if not version:
			raise StudioValidationError("That version is not there.", field="version_id")
		if not piece_name:
			piece_name = version["piece"]
			piece = _piece_facts(piece_name)
		err = post_rules.version_link_error(piece_name, version["name"], version["piece"])
		if err:
			raise StudioValidationError(err, field="version_id")
		if version["name"] != (row or {}).get("studio_version") and not version.get("is_current"):
			raise StudioValidationError("That is not the current version of the piece. Pick the current one.", field="version_id")
	if piece_name and not piece:
		raise StudioValidationError("That piece is not there.", field="piece_id")
	if piece and given.get("piece_id") and (piece.get("archived") or piece.get("parked")):
		raise StudioValidationError("This piece is parked or archived. Unpark it before it gets a slot.", field="piece_id")
	if not channel and piece:
		channel = FORMAT_CHANNEL.get(piece.get("format"))
	if not channel:
		raise StudioValidationError("Pick a channel.", field="channel")
	if channel not in post_rules.CHANNEL_MAP:
		raise StudioValidationError("Channel is one of: " + ", ".join(post_rules.CHANNEL_MAP) + ".", field="channel")
	if not bot:
		if row:
			_story_only(roles, row.get("studio_channel"))
		_story_only(roles, channel)
	# Whether the channel fits the piece is checked when this call sets them (a new post, or a changed channel or
	# piece); moving or re-captioning an old post that no longer fits is allowed (the calendar checks show the misfit,
	# and Approve asks again in the post's own rules).
	if piece and (not row or channel != row.get("studio_channel") or piece_name != row.get("studio_piece")):
		err = post_rules.channel_format_error(channel, piece.get("format"), piece.get("use"))
		if err:
			raise StudioValidationError(err, field="channel")
	version_name = (row or {}).get("studio_version")
	if version:
		version_name = version["name"]
	elif piece_name and piece_name != (row or {}).get("studio_piece"):
		version_name = (piece or {}).get("current_version") or None  # a new piece brings its current version
	mode = given.get("posting_mode") or (row or {}).get("posting_mode")
	if given.get("posting_mode") and mode not in MODES:
		raise StudioValidationError("Goes out is By system or By hand.", field="posting_mode")
	how_text = _text(given["post_how"], "post_how", MAX_NOTE) if "post_how" in given else (row or {}).get("post_how")
	note_text = _text(given["note"], "note", MAX_NOTE) if "note" in given else (row or {}).get("studio_note")
	if not given.get("posting_mode") and (not mode or (row and (channel != row.get("studio_channel") or post_rules.is_trial_share(channel, how_text, note_text)))):
		mode = post_rules.default_posting_mode(
			channel, None, how_text, note_text, story_all_video=_story_all_video(version_name) if channel == "Story" else None
		)  # the channel sets the way it goes out; a trial share stays By hand; a story of videos only is By system, any photo makes it By hand
	for err in post_rules.video_by_hand_errors(channel, mode, how_text, note_text):
		if row is None or channel != row.get("studio_channel") or mode != row.get("posting_mode"):  # an old post left as stored is not refused
			raise StudioValidationError(err, field="posting_mode")

	# team and owner
	assignee = (row or {}).get("assignee")
	team = (row or {}).get("assignee_team")
	if "assignee" in given:
		person = given["assignee"] or None
		if person and not frappe.db.exists("Studio Person", person):
			raise StudioValidationError("That person is not there.", field="assignee")
		assignee = person
		if person and "assignee_team" not in given:
			team = None
	if "assignee_team" in given:
		team = given["assignee_team"] or None
		if team and team not in TEAMS:
			raise StudioValidationError("The team is creators or claude.", field="assignee_team")
		if team and "assignee" not in given:
			assignee = None
	if row is None or team != row.get("assignee_team") or mode != row.get("posting_mode"):  # an edit that leaves both as stored is not refused
		for err in post_rules.hand_posting_errors(team, mode):
			raise StudioValidationError(err, field="posting_mode")

	# the slot: pinned to a moment, or its own day and time
	cur_slot = parse_dt((row or {}).get("slot_time"))
	slot_given = given.get("slot_time")
	moment, offset = (row or {}).get("moment"), (row or {}).get("moment_offset_days")
	if "moment_id" in given:
		moment = given["moment_id"] or None
		if not moment:
			offset = None
		elif moment != (row or {}).get("moment"):
			offset = 0
	if "moment_offset_days" in given and moment:
		offset = given["moment_offset_days"] if given["moment_offset_days"] is not None else 0
	pin_given = "moment_id" in given or "moment_offset_days" in given
	m = _moment(moment) if moment else None
	if m:
		offset = int(offset or 0)
		pin_day = datetime.strptime(facts_loader.iso_day(m.get("effective_date") or m.get("date")), "%Y-%m-%d").date() + timedelta(days=offset)
		if slot_given and not pin_given and slot_given.date() != pin_day:
			moment, offset, m = None, None, None  # dragged off its moment: the pin is dropped
	if m:
		clock = (slot_given or cur_slot or datetime(2000, 1, 1, 12, 0)).time()
		slot = datetime.combine(pin_day, clock)
	else:
		moment, offset = None, None
		slot = slot_given or cur_slot
	if slot is None:
		raise StudioValidationError("Give the slot a date and time.", field="slot_time")
	day = slot.date().isoformat()
	if move and slot == cur_slot and not reopen:
		return _result(post_id)  # nothing to move

	changed = creating or reopen or any(
		[
			channel != (row or {}).get("studio_channel"), piece_name != (row or {}).get("studio_piece"),
			version_name != (row or {}).get("studio_version"), slot != cur_slot, moment != (row or {}).get("moment"),
			"caption" in given and (_text(given["caption"], "caption", MAX_CAPTION) or None) != ((row or {}).get("caption") or None),
			("caption_ar" in given or "caption_en" in given) and (language.join_caption(given.get("caption_ar", (row or {}).get("caption_ar")), given.get("caption_en", (row or {}).get("caption_en"))) or None) != ((row or {}).get("caption") or None),
		]
	)  # fmt: skip
	if (creating or reopen or piece_name != (row or {}).get("studio_piece") or slot != cur_slot) and piece_name:
		pinned_flavour = _launch_flavour_of_moment(moment) if moment else None
		problems = _flavour_problems(piece_name, day, pinned_flavour)
		if problems:
			raise StudioGateError([problem("flavour_not_live", p) for p in problems], message=problems[0])

	caption = (row or {}).get("caption")
	if "caption" in given:
		caption = _text(given["caption"], "caption", MAX_CAPTION)
	# Language (restructure C, drop 3): the two parts and the language; a caption sent alone is split by the server.
	cap_ar, cap_en, cap_lang = (row or {}).get("caption_ar"), (row or {}).get("caption_en"), (row or {}).get("lang") or "both"
	if "caption_ar" in given:
		cap_ar = _text(given["caption_ar"], "caption_ar", MAX_CAPTION)
	if "caption_en" in given:
		cap_en = _text(given["caption_en"], "caption_en", MAX_CAPTION)
	if "lang" in given:
		cap_lang = given["lang"] or "both"
	for err in language.lang_errors(cap_lang, cap_ar, cap_en):
		raise StudioValidationError(err, field="lang")
	fixed = language.reconcile_caption(
		(row or None),
		{"caption": caption, "caption_ar": cap_ar, "caption_en": cap_en, "lang": cap_lang},
		keep_lang="lang" in given,
	)
	caption = fixed.get("caption", caption)
	cap_ar, cap_en, cap_lang = fixed.get("caption_ar", cap_ar), fixed.get("caption_en", cap_en), fixed.get("lang", cap_lang)
	values = {
		"studio_piece": piece_name or None,
		"studio_version": version_name or None,
		"studio_channel": channel,
		"slot_time": slot,
		"posting_mode": mode,
		"assignee": assignee,
		"assignee_team": team,
		"moment": moment,
		"moment_offset_days": offset,
		"caption": caption,
		"caption_ar": cap_ar or None,
		"caption_en": cap_en or None,
		"lang": cap_lang,
		"caption_ready": 0 if derived.caption_problems(caption) else 1,
	}
	if "post_how" in given:
		values["post_how"] = _text(given["post_how"], "post_how", MAX_NOTE)
	if "note" in given:
		values["studio_note"] = _text(given["note"], "note", MAX_NOTE)
	title = (row or {}).get("title") or (piece or {}).get("title") or f"{channel} {day}"
	values["title"] = title
	if piece and (creating or given.get("piece_id")):
		doc_piece = frappe.db.get_value("Studio Piece", piece_name, ["persona", "situation"], as_dict=True) or {}
		values["persona"], values["situation"] = doc_piece.get("persona"), doc_piece.get("situation")
	if reopen:
		values["skip_reason"] = None
	# A post the publisher marked Missed, given a new slot in the future, is a new plan: it goes back to Draft (its slot is
	# part of the content hash, so the old approval no longer holds) and waits for Approve again (API_CONTRACT 1.12).
	revive = bool(row) and state == "Failed" and row.get("studio_fail_kind") == "Missed" and slot != cur_slot and slot > load_mod.cairo_now()
	if revive:
		values["last_error"] = None

	proposed = {**(row or {}), **values, "name": post_id or NEW, "status": "Draft" if (reopen or revive) else state}
	warnings = _guard(post_id or NEW, proposed, changed, day)

	if creating:
		doc = frappe.get_doc({"doctype": POST, "status": "Draft", "workflow_state": "Draft", **values})
		doc.insert(ignore_permissions=True)
		name = doc.name
	else:
		name = post_id
		_save(name, values, state="Draft" if (reopen or revive) else None)
	if assignee and assignee != (row or {}).get("assignee"):
		_tell_assigned(assignee, name, title)
	return _result(name, warnings)


def post_set(post_id, given: dict, base_modified=None, *, bot: bool = False) -> dict:
	"""The one ``post_set``. ``bot=True`` is ``service.post_set`` (studio-bot): the same rules and checks, no
	Story-Lead restriction, and a bot never brings a Cancelled post back. Either way the post stays a Draft: the
	only approval is the founder's Approve (``approval`` / ``scheduling.advance``)."""
	return _plan(post_id, given, base_modified, move=False, bot=bot)


def post_move(post_id, slot_time, base_modified=None) -> dict:
	if slot_time is None:
		raise StudioValidationError("Give the new date and time.", field="slot_time")
	return _plan(_need(post_id, "post_id"), {"slot_time": slot_time}, base_modified, move=True)


# ------------------------------------------------------------------ won't post, mark posted, retry


def post_wont_post(post_id, reason) -> dict:
	roles = _roles()
	row = _row(post_id)
	_story_only(roles, row.get("studio_channel"))
	why = _need(reason, "reason", "A reason")
	state = _state(row)
	if state in ("Published", "Cancelled"):
		raise StudioAlreadyDoneError(current=_fresh(post_id))
	if state == "Publishing":
		raise StudioValidationError("This post is being sent right now. Try again in a minute.", field="post_id")
	_save(post_id, {"skip_reason": why[:MAX_NOTE]}, state="Cancelled")
	return _fresh(post_id)


def _link_field(link: str) -> str:
	host = link.lower().split("/")[2] if "://" in link else link.lower()
	return "fb_permalink" if ("facebook." in host or host.startswith("fb.")) else "ig_permalink"


def _story_all_video(version_name) -> bool:
	"""A story version with at least one frame where every frame is a video (the only story the system posts)."""
	if not version_name:
		return False
	from jarz_social.services.studio.publish import story_bake

	frames = story_bake.version_frames(version_name)
	media = sorted({f["media"] for f in frames if f.get("media")})
	if not frames:
		return False
	kinds = {
		k["name"]: k.get("kind")
		for k in frappe.get_all("Studio Media", filters={"name": ["in", media or [""]]}, fields=["name", "kind"], limit_page_length=0) or ()
	}
	return all(f.get("media") and kinds.get(f["media"]) == "video" for f in frames)


def _frame_rows(version_name) -> list[dict]:
	rows = get_all("Studio Version Frame", filters={"parent": version_name, "parenttype": "Studio Version"}, fields=["name", "asset", "status", "reason", "idx"], parent_doctype="Studio Version")
	return sorted(rows, key=lambda r: r.get("idx") or 0)


def post_mark_posted(post_id, link=None) -> dict:
	roles = _roles()
	row = _row(post_id)
	_story_only(roles, row.get("studio_channel"))
	if (row.get("posting_mode") or "By system") != "By hand":
		raise StudioNotPermittedError("The system posts this one by itself. Use Retry if it failed, or match it to the post on the account.")
	state = _state(row)
	if state == "Published":
		raise StudioAlreadyDoneError(current=_fresh(post_id))
	if state in ("Cancelled", "Publishing"):
		_gate("cancelled" if state == "Cancelled" else "publishing", "This post will not go out." if state == "Cancelled" else "This post is being sent right now.")
	url = _text(link, "link", MAX_LINK)
	if url and not url.lower().startswith(("http://", "https://")):
		raise StudioValidationError("The link must start with http:// or https://.", field="link")
	review = frappe.db.get_value("Studio Version", row["studio_version"], "review_outcome") if row.get("studio_version") else None
	errors = post_rules.approval_errors(
		old_state=state, new_state="Published", posting_mode=row.get("posting_mode"), studio_channel=row.get("studio_channel"),
		studio_piece=row.get("studio_piece"), studio_version=row.get("studio_version"), review_outcome=review, posted_how="hand",
	)  # fmt: skip
	if errors:
		raise StudioGateError([problem("not_approved", e) for e in errors], message=errors[0])
	if row.get("studio_channel") == "Story" and row.get("studio_version"):
		open_frames = [f for f in _frame_rows(row["studio_version"]) if (f.get("status") or "") not in ("posted", "skipped")]
		if open_frames:
			_gate("frames_open", "Mark each story frame posted or skipped first.")
	values = {"published_at": load_mod.cairo_now(), "posted_by": _me(), "posted_how": "hand", "skip_reason": None}
	if url:
		values[_link_field(url)] = url
	_save(post_id, values, state="Published")
	lifecycle.on_post_published(post_id)
	return _fresh(post_id)


def post_retry(post_id) -> dict:
	row = _row(post_id)
	state = _state(row)
	if state in ("Scheduled", "Publishing", "Published"):
		raise StudioAlreadyDoneError(current=_fresh(post_id))
	if state != "Failed":
		raise StudioValidationError("Only a post that failed can be tried again.", field="post_id")
	post, facts = lifecycle_facts.load_post_facts(post_id)
	stops = [p for p in approval.publishable({**post, "status": "Scheduled"}, facts) if p["code"] not in ("shadow_mode", "not_scheduled")]
	if stops:
		raise StudioGateError(stops, message=stops[0]["message"])
	frappe.db.set_value(
		POST, post_id,
		{"status": "Scheduled", "workflow_state": "Scheduled", "attempts": 0, "next_attempt_at": None, "publish_lock": None},
	)  # fmt: skip
	return _fresh(post_id)


# ------------------------------------------------------------------ story frames


def frame_set(post_id, position, status, reason=None) -> dict:
	roles = _roles()
	row = _row(post_id)
	if row.get("studio_channel") != "Story":
		raise StudioValidationError("Only a story post has frames.", field="post_id")
	_story_only(roles, "Story")
	if (row.get("posting_mode") or "By system") != "By hand":
		raise StudioNotPermittedError("The system posts this story by itself.")
	if status not in ("posted", "skipped"):
		raise StudioValidationError("A frame is posted or skipped.", field="status")
	why = _text(reason, "reason", 300) if status == "skipped" else None
	if status == "skipped" and not why:
		raise StudioValidationError("Say why this frame will not be posted.", field="reason")
	if not row.get("studio_version"):
		raise StudioValidationError("This story has no frames yet.", field="post_id")
	frames = _frame_rows(row["studio_version"])
	try:
		pos = int(position)
	except (TypeError, ValueError):
		raise StudioValidationError("position must be a number.", field="position") from None
	if not 1 <= pos <= len(frames):
		raise StudioValidationError(f"This story has {len(frames)} frames: pick 1 to {len(frames)}.", field="position")
	state = _state(row)
	if state in ("Published", "Cancelled"):
		raise StudioAlreadyDoneError(current=_fresh(post_id), message="This story is already closed.")
	frame = frames[pos - 1]
	if (frame.get("status") or "") == status and (frame.get("reason") or None) == why:
		raise StudioAlreadyDoneError(current=_fresh(post_id))
	frappe.db.set_value(
		"Studio Version Frame", frame["name"],
		{"status": status, "reason": why, "set_by": actors.person_for_user(), "set_at": load_mod.cairo_now()},
		update_modified=False,
	)  # fmt: skip
	frames[pos - 1] = {**frame, "status": status, "reason": why}
	result, skip_reason = post_rules.story_post_state(frames)
	if result == "Published":
		_save(post_id, {"published_at": load_mod.cairo_now(), "posted_by": _me(), "posted_how": "hand", "skip_reason": None}, state="Published")
		lifecycle.on_post_published(post_id)
	elif result == "Cancelled":
		_save(post_id, {"skip_reason": skip_reason}, state="Cancelled")
	return _fresh(post_id)

