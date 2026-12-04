"""From the model's flat actions to editable drafts, and from an edited draft to the Studio calls that post it.

Nothing the model says is trusted: a person, piece, shoot, shot, task or flavour is kept only when it is in the catalog
the server loaded (an id) or is found there by its words; an unknown or ambiguous one is dropped with a warning and a
question. ``plan`` re-validates the (possibly edited) draft against the database at confirm and returns the calls, so the
same rules guard a draft that went through the app's edit form.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlparse

import frappe

from jarz_social.services.studio_assistant import lines
from jarz_social.services.studio_assistant import schema as sc
from jarz_social.services.studio_assistant.lines import T

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_MARKS = re.compile("[ً-ْٰـ]")
_AR_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_SPACES = re.compile(r"\s+")
ME_WORDS = frozenset({"me", "myself", "i", "انا", "ليا", "لي", "عليا", "نفسي", "عندي"})
STOP = frozenset(
	{"the", "a", "an", "of", "for", "to", "and", "ال", "في", "من", "على", "علي", "بتاع", "بتاعه", "بتاعة", "ده", "دي", "ريلز", "بوست", "reel", "post"}
)
#: Arabic spellings of the team's names, for a voice note. The database has English names only; a person's own
#: ``person_key`` / ``full_name`` always works too.
PERSON_ALIASES: dict[str, tuple[str, ...]] = {
	"abdelrahman": ("عبد الرحمن", "عبدالرحمن", "عبده", "عبدو"),
	"ali": ("علي", "على"),
	"reem": ("ريم",),
	"kareem": ("كريم",),
	"asmaa": ("اسماء", "أسماء"),
	"reham": ("ريهام",),
}


class DraftInvalid(Exception):
	"""The edited draft is incomplete or wrong; nothing was posted and the request stays a Draft."""

	def __init__(self, message: str, field: str | None = None, permission: bool = False):
		super().__init__(message)
		self.field = field
		self.permission = permission  # True: not allowed for this role (NOT_PERMITTED), not a bad value


# ---- text helpers --------------------------------------------------------------------------


def fold(value: Any) -> str:
	"""Lower-case, Western digits, no Arabic marks, alef/ya/ta-marbuta folded, single spaces."""
	text = str(value or "").translate(_DIGITS).lower()
	text = _MARKS.sub("", text).translate(_AR_FOLD)
	return _SPACES.sub(" ", re.sub(r"[^\w\s]", " ", text)).strip()


def tokens(value: Any) -> list[str]:
	return [t for t in fold(value).split() if t and t not in STOP]


def text_of(value: Any, limit: int = 500) -> str | None:
	out = " ".join(str(value or "").split())
	return out[:limit] or None


def long_text_of(value: Any, limit: int = 1500) -> str | None:
	out = "\n".join(" ".join(line.split()) for line in str(value or "").strip().splitlines()).strip()
	return out[:limit] or None


def parse_date(value: Any, today: str, warnings: list[str] | None = None, what: str | None = None) -> str | None:
	"""``YYYY-MM-DD`` when it is a real date within a day before today and a year after, else None (with a warning)."""
	raw = str(value or "").translate(_DIGITS).strip()
	if not raw:
		return None
	what = what or T("w_date")
	try:
		day = date.fromisoformat(raw[:10])
		base = date.fromisoformat(today)
	except ValueError:
		if warnings is not None:
			warnings.append(T("date_unclear", what=what))
		return None
	if day < base - timedelta(days=1) or day > base + timedelta(days=400):
		if warnings is not None:
			warnings.append(T("date_far", what=what, day=day.isoformat()))
		return None
	return day.isoformat()


def parse_time(value: Any) -> str | None:
	m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", str(value or "").translate(_DIGITS).strip())
	if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
		return None
	return f"{int(m.group(1)):02d}:{m.group(2)}"


# ---- resolvers (names to catalog ids) ------------------------------------------------------


def match_person(said: Any, ctx: dict[str, Any]) -> tuple[str | None, list[str]]:
	"""``(person key, [])`` when one person matches, ``(None, candidates)`` when several or none do."""
	raw = str(said or "").strip()
	if not raw:
		return None, []
	folded = fold(raw)
	people = ctx.get("people") or []
	if raw in {p["key"] for p in people}:
		return raw, []
	if folded in {fold(w) for w in ME_WORDS}:
		me = ctx.get("me")
		return (me["key"], []) if me else (None, [])
	hits: list[str] = []
	for p in people:
		names = {fold(p["key"]), fold(p["name"]), *(fold(a) for a in PERSON_ALIASES.get(p["key"], ()))}
		words = {w for n in names for w in n.split()}
		said_words = folded.split()
		if folded in names or (said_words and all(w in words for w in said_words)):
			hits.append(p["key"])
	if len(hits) == 1:
		return hits[0], []
	return None, hits


def match_item(
	said: Any, items: list[dict[str, Any]], text_keys: tuple[str, ...]
) -> tuple[str | None, list[dict[str, Any]]]:
	"""Match an id or the words of a piece / shoot / shot / task to the catalog list.

	``(id, [])`` for an exact id or one clear match; ``(None, candidates)`` (at most 3) for an ambiguous one;
	``(None, [])`` when nothing matches.
	"""
	raw = str(said or "").strip()
	if not raw:
		return None, []
	for it in items:
		if raw.lower() == str(it["id"]).lower():
			return it["id"], []
	wanted = set(tokens(raw))
	if not wanted:
		return None, []
	scored: list[tuple[float, dict[str, Any]]] = []
	folded = fold(raw)
	for it in items:
		hay = " ".join(fold(it.get(k)) for k in text_keys)
		score = len(wanted & set(hay.split())) / len(wanted)
		if len(folded) >= 3 and folded in hay:
			score = max(score, 1.0)
		if score >= 0.5:
			scored.append((score, it))
	if not scored:
		return None, []
	scored.sort(key=lambda s: -s[0])
	top = [s for s in scored if s[0] == scored[0][0]]
	if len(top) == 1 and scored[0][0] >= 0.6:
		return top[0][1]["id"], []
	return None, [s[1] for s in scored[:3]]


def match_flavours(said: list[Any], ctx: dict[str, Any], warnings: list[str]) -> list[str]:
	"""Flavour ids from ids or spoken words; the ones that match nothing are dropped with a warning."""
	flavours = ctx.get("flavours") or []
	known = {f["id"] for f in flavours}
	out: list[str] = []
	for item in said or []:
		raw = str(item or "").strip()
		if not raw:
			continue
		hit = raw if raw in known else None
		if not hit:
			folded = fold(raw)
			for f in flavours:
				names = [fold(f["name"]), fold(f["id"]), *(fold(k) for k in re.split(r"[,;|\n]", f.get("keywords") or "") if k.strip())]
				if folded and any(n and (folded == n or (len(folded) >= 3 and (folded in n or n in folded))) for n in names):
					hit = f["id"]
					break
		if hit:
			if hit not in out:
				out.append(hit)
		else:
			warnings.append(T("flavour_unknown", raw=raw))
	return out


def _name_of(item: dict[str, Any]) -> str:
	return str(item.get("title") or item.get("text") or item.get("what") or item.get("id"))


def _pick(
	said: Any,
	items: list[dict[str, Any]],
	keys: tuple[str, ...],
	warnings: list[str],
	asks: list[str],
	what: str,
) -> dict[str, Any] | None:
	"""One catalog item for the words, or None with a warning and a question when it is unknown or ambiguous."""
	if not str(said or "").strip():
		return None
	found, candidates = match_item(said, items, keys)
	if found:
		return next(i for i in items if i["id"] == found)
	if candidates:
		asks.append(T("which_one", what=what, options=T("or").join(f"«{_name_of(c)}»" for c in candidates)))
	else:
		warnings.append(T("not_found_item", what=what, said=str(said).strip()[:60]))
	return None


def _person(said: Any, ctx: dict[str, Any], warnings: list[str], asks: list[str], where: str) -> str | None:
	said = str(said or "").strip()
	key, cands = match_person(said, ctx)
	if said and not key:
		names = [p["name"] for p in ctx.get("people") or [] if p["key"] in cands]
		if names:
			asks.append(T("person_which", where=where, names=T("or").join(names)))
		else:
			warnings.append(T("person_none", where=where, said=said[:40]))
	return key


# ---- drafts per kind -----------------------------------------------------------------------


def _out(kind: str, draft: dict[str, Any] | None, warnings: list[str], asks: list[str], act: dict[str, Any]) -> dict[str, Any]:
	return {
		"kind": kind,
		"draft": draft,
		"answer": None,
		"say": text_of(act.get("say"), 300),
		"warnings": warnings,
		"ask_back": " ".join(asks) or text_of(act.get("ask_back"), 300),
		"rows": [],
		"tools": [],
		"tokens": (0, 0),
		"transcript_note": text_of(act.get("note"), 300),
	}


def build_idea(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	fmt = str(act.get("format") or "").strip().lower()
	draft = {
		"title": text_of(act.get("title"), 200),
		"title_ar": text_of(act.get("title_ar"), 200),
		"hook": long_text_of(act.get("hook"), 500),
		"angle": long_text_of(act.get("angle"), 500),
		"format": fmt if fmt in sc.FORMATS else None,
		"flavour_ids": match_flavours(act.get("flavours") or [], ctx, warnings),
		"source_reference_id": None,
	}
	if not draft["title"] and not draft["title_ar"]:
		asks.append(T("ask_idea"))
	elif not draft["title"]:
		draft["title"] = draft["title_ar"]
	return _out("idea", draft, warnings, asks, act)


def build_task(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	raw = [t for t in act.get("tasks") or [] if isinstance(t, dict)]
	if not raw and (act.get("title") or act.get("body")):
		raw = [
			{
				"text": act.get("title") or act.get("body"),
				"assignee": act.get("person"),
				"due": act.get("date"),
				"due_time": act.get("time"),
				"piece": act.get("piece"),
				"shoot": act.get("shoot"),
			}
		]
	if len(raw) > sc.MAX_TASKS:
		warnings.append(T("tasks_cut", n=sc.MAX_TASKS))
		raw = raw[: sc.MAX_TASKS]
	tasks = []
	for n, t in enumerate(raw, 1):
		text = long_text_of(t.get("text"), 400)
		if not text:
			continue
		piece = _pick(t.get("piece"), ctx.get("pieces") or [], ("title", "title_ar"), warnings, asks, T("w_piece"))
		shoot = _pick(t.get("shoot"), ctx.get("shoots") or [], ("title",), warnings, asks, T("w_shoot"))
		tasks.append(
			{
				"text": text,
				"assignee": _person(t.get("assignee"), ctx, warnings, asks, T("where_task", n=n)),
				"due": parse_date(t.get("due"), ctx["today"], warnings, T("due_task", n=n)),
				"due_time": parse_time(t.get("due_time")),
				"piece_id": piece["id"] if piece else None,
				"shoot_id": shoot["id"] if shoot else None,
			}
		)
	if not tasks:
		asks.append(T("ask_task_text"))
	return _out("task", {"tasks": tasks}, warnings, asks, act)


def build_task_done(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	said = act.get("task") or act.get("title") or act.get("body")
	task = _pick(said, ctx.get("tasks") or [], ("text",), warnings, asks, T("w_task"))
	if not task and not asks and not warnings:
		asks.append(T("ask_task_done"))
	draft = {
		"task_id": task["id"] if task else None,
		"task_text": task["text"] if task else None,
		"skipped": bool(act.get("skipped")),
	}
	return _out("task_done", draft, warnings, asks, act)


def build_shoot(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	assignee = _person(act.get("person"), ctx, warnings, asks, T("w_shoot"))
	raw = [s for s in act.get("shots") or [] if isinstance(s, dict)]
	if len(raw) > sc.MAX_SHOTS:
		warnings.append(T("shots_cut", n=sc.MAX_SHOTS))
		raw = raw[: sc.MAX_SHOTS]
	shots = []
	for s in raw:
		what = long_text_of(s.get("what"), 400)
		if not what:
			continue
		try:
			secs = float(s.get("len_s") or 0)
		except (TypeError, ValueError):
			secs = 0.0
		shots.append({"what": what, "setup": text_of(s.get("setup"), 60), "len_s": secs if 0 < secs <= 600 else None})
	draft = {
		"title": text_of(act.get("title"), 200),
		"shoot_date": parse_date(act.get("date"), ctx["today"], warnings, T("w_shoot_date")),
		"shoot_time": parse_time(act.get("time")),
		"place": long_text_of(act.get("place"), 300),
		"people": long_text_of(act.get("people"), 300),
		"kit": long_text_of(act.get("kit"), 500),
		"notes": long_text_of(act.get("notes") or act.get("body"), 1500),
		"assignee": assignee,
		"shots": shots,
	}
	if not draft["title"]:
		asks.append(T("ask_shoot_name"))
	return _out("shoot", draft, warnings, asks, act)


def build_shot_note(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	shot = _pick(act.get("shot"), ctx.get("shots") or [], ("what", "setup"), warnings, asks, T("w_shot"))
	note = long_text_of(act.get("body") or act.get("notes"), 1500)
	shoot = next((s for s in ctx.get("shoots") or [] if shot and s["id"] == shot["shoot"]), None)
	if not shot and not asks and not warnings:
		asks.append(T("ask_shot_note_where"))
	if not note:
		asks.append(T("ask_note_text"))
	draft = {
		"shot_id": shot["id"] if shot else None,
		"shot_label": shot["what"] if shot else None,
		"shoot_title": shoot["title"] if shoot else None,
		"note": note,
	}
	return _out("shot_note", draft, warnings, asks, act)


def build_comment(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	piece = _pick(act.get("piece"), ctx.get("pieces") or [], ("title", "title_ar"), warnings, asks, T("w_piece"))
	body = long_text_of(act.get("body"), 1500)
	if not piece and not asks and not warnings:
		asks.append(T("ask_comment_piece"))
	if not body:
		asks.append(T("ask_comment_text"))
	try:
		frame = int(float(act.get("frame") or 0))
	except (TypeError, ValueError):
		frame = 0
	draft = {
		"piece_id": piece["id"] if piece else None,
		"piece_title": piece["title"] if piece else None,
		"version_id": (piece or {}).get("current_version") or None,
		"body": body,
		"frame": frame if frame > 0 else None,
	}
	if piece and not draft["version_id"]:
		warnings.append(T("piece_no_version"))
	return _out("comment", draft, warnings, asks, act)


def src_type_for(url: str | None) -> str:
	parts = urlparse(url or "")
	host, path = (parts.netloc or "").lower(), (parts.path or "").lower()
	if "facebook.com" in host and "ads/library" in path:
		return "meta_ad"
	if "instagram.com" in host:
		return "ig_reel" if "/reel" in path else "ig_post"
	return "other"


def build_reference(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	url = str(act.get("url") or "").strip() or None
	if url and not re.match(r"^https?://", url, re.I):
		url = "https://" + url if "." in url and " " not in url else None
	body = long_text_of(act.get("body"), 1500)
	brand = text_of(act.get("brand"), 120)
	title = text_of(act.get("title"), 200)
	if not title and brand:
		title = f"{brand} reference"
	if not title and url:
		title = f"Reference from {urlparse(url).netloc}"
	if not title:
		title = text_of(body, 80)
	if not title and has_image:
		title = "Reference screenshot"
	mtype = str(act.get("media_type") or "").strip().lower()
	draft = {
		"url": url,
		"title": title,
		"brand": brand,
		"text": body,
		"why": long_text_of(act.get("why"), 500),
		"take": long_text_of(act.get("take"), 500),
		"media_type": mtype if mtype in sc.MEDIA_TYPES else None,
		"src_type": src_type_for(url),
		"image_media_id": None,  # the app uploads the screenshot through media.begin_upload and sets this id
		"has_screenshot": bool(has_image),
	}
	if not (url or body or has_image):
		asks.append(T("ask_ref"))
	return _out("reference", draft, warnings, asks, act)


PLANS: dict[str, Any] = {}  # kind -> plan(data, allowed); filled by draft_work / draft_founder / draft_creative below
BUILDERS: dict[str, Any] = {
	"idea": build_idea,
	"task": build_task,
	"task_done": build_task_done,
	"shoot": build_shoot,
	"shot_note": build_shot_note,
	"comment": build_comment,
	"reference": build_reference,
}

NEEDS_REVIEW_AR = "فيه حاجات محتاجة تراجعها قبل التأكيد"  # the Arabic line of ``lines.t("needs_review")``


def default_say(kind: str) -> str | None:
	"""The spoken line of a ready draft of this kind, in the reply language (None for a kind with no line)."""
	return T(f"say_{kind}") if kind in sc.ACTION_KINDS else None


def honest_say(out: dict[str, Any]) -> str | None:
	"""A spoken line that never claims more than the draft holds: the question, or the review note, when something is missing."""
	if out.get("ask_back"):
		return out["ask_back"]
	if out.get("warnings"):
		return T("needs_review")
	return out.get("say") or default_say(out["kind"])


def unsupported(act: dict[str, Any], reason: str | None = None) -> dict[str, Any]:
	line = reason or text_of(act.get("say"), 300) or T("unsupported_default")
	return {**_out("unsupported", None, [], [], act), "answer": line, "say": line}


def only_the_slot_changes(act: dict[str, Any], ctx: dict[str, Any] | None = None) -> bool:
	"""A ``post_plan`` that names an existing post (``target``, or a ``piece`` that is one calendar post's title), says a
	day and/or time and nothing else about it. ``act`` gets that post as its ``target``."""
	said = lambda key: bool(str(act.get(key) or "").strip())  # noqa: E731
	if not (said("date") or said("time")) or any(said(key) for key in ("to", "body", "person")):
		return False
	if not said("target"):
		words = str(act.get("piece") or "").strip().lower()
		hits = [p for p in (ctx or {}).get("posts") or [] if words and words in f"{p.get('title') or ''} {p.get('piece_title') or ''}".lower()]
		if len(hits) != 1:
			return False
		act["target"] = hits[0].get("id") or hits[0].get("title")
		act["piece"] = ""
	elif said("piece"):
		return False
	return not any(str(f.get("value") or "").strip() for f in act.get("fields") or [] if isinstance(f, dict))


WEEKDAYS = {
	0: ("monday", "mon", "الاثنين", "الاتنين", "اثنين", "اتنين"),
	1: ("tuesday", "tue", "tues", "الثلاثاء", "التلات", "ثلاثاء", "تلات"),
	2: ("wednesday", "wed", "الاربعاء", "الاربع", "اربعاء", "اربع"),
	3: ("thursday", "thu", "thur", "thurs", "الخميس", "خميس"),
	4: ("friday", "fri", "الجمعه", "جمعه"),
	5: ("saturday", "sat", "السبت", "سبت"),
	6: ("sunday", "sun", "الاحد", "احد"),
}


def named_weekday(text: Any) -> int | None:
	"""The one weekday (Monday 0) a message names, in English or Arabic ("يوم الخميس الجاي"); None for none or several."""
	words = set(fold(text).split())
	found = {n for n, names in WEEKDAYS.items() if words & {fold(x) for x in names}}
	return found.pop() if len(found) == 1 else None


def next_weekday(today: str, weekday: int) -> str:
	"""The next such day AFTER today (never a past date)."""
	base = date.fromisoformat(today)
	return (base + timedelta(days=(weekday - base.weekday() - 1) % 7 + 1)).isoformat()


def fix_past_dates(act: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
	"""A model-proposed date (``date``, a task's ``due``, a ``due_date`` / ``shoot_date`` field) before today: when the
	message names a weekday it becomes that weekday's next occurrence, otherwise it stays and the card gets a warning."""
	today = str(ctx.get("today") or "")
	try:
		date.fromisoformat(today)
	except ValueError:
		return []
	weekday = named_weekday(ctx.get("input_text"))
	warnings: list[str] = []

	def fixed(value: Any) -> Any:
		raw = str(value or "").translate(_DIGITS).strip()[:10]
		try:
			day = date.fromisoformat(raw)
		except ValueError:
			return value
		if day.isoformat() >= today:
			return value
		if weekday is not None:
			return next_weekday(today, weekday)
		warnings.append(T("date_past", day=day.isoformat()))
		return value

	if act.get("date"):
		act["date"] = fixed(act["date"])
	for t in act.get("tasks") or []:
		if isinstance(t, dict) and t.get("due"):
			t["due"] = fixed(t["due"])
	for f in act.get("fields") or []:
		if isinstance(f, dict) and f.get("name") in ("due_date", "shoot_date") and f.get("value"):
			f["value"] = fixed(f["value"])
	return warnings


def postprocess_all(
	raw: Any,
	ctx: dict[str, Any],
	allowed: dict[str, bool],
	forced_kind: str | None = None,
	has_image: bool = False,
) -> list[dict[str, Any]]:
	"""The model's actions as validated outputs (at most 5). A kind the person may not use becomes ``unsupported``.

	An ``ask`` output carries ``ask_question``; ``core`` answers it through the read-only tool loop.
	"""
	lines.use(ctx.get("lang"))
	acts = sc.action_items(raw)[: sc.MAX_ACTIONS]
	if not acts:
		return [unsupported({}, T("not_understood"))]
	outs: list[dict[str, Any]] = []
	for act in acts:
		kind = forced_kind or str(act.get("kind") or "unsupported")
		if kind not in sc.ALL_KINDS:
			kind = "unsupported"
		if kind == "post_plan" and only_the_slot_changes(act, ctx):
			kind = "post_move"  # a post that exists and only gets a new day / time is a move, not a plan
		if kind != "unsupported" and not allowed.get(kind):
			outs.append(unsupported(act, T("not_yours")))
		elif kind in BUILDERS:
			past = fix_past_dates(act, ctx)
			out = BUILDERS[kind](act, ctx, has_image)
			out["warnings"] = [*out.get("warnings", []), *dict.fromkeys(past)]
			out["say"] = honest_say(out)
			outs.append(out)
		elif kind in ("ask", "study"):
			question = text_of(act.get("question"), 600) or text_of(ctx.get("input_text"), 600)
			outs.append({**_out(kind, None, [], [], act), "ask_question": question})
		elif kind == "briefing":
			outs.append(_out("briefing", None, [], [], act))
		else:
			outs.append(unsupported(act))
	return outs


# ---- confirm: the edited draft -> the calls ------------------------------------------------


def _exists(doctype: str, name: Any) -> bool:
	return bool(name) and bool(frappe.db.exists(doctype, str(name)))


def _person_ok(key: Any, field: str = "assignee") -> str | None:
	key = str(key or "").strip()
	if not key:
		return None
	if not frappe.db.exists("Studio Person", key) or not frappe.db.get_value("Studio Person", key, "enabled"):
		raise DraftInvalid(T("person_off"), field)
	return key


def _clean(value: Any, limit: int, field: str, need: bool = False, long: bool = False) -> str | None:
	out = (long_text_of if long else text_of)(value, limit)
	if need and not out:
		raise DraftInvalid(T("fill_field"), field)
	return out


def _date_ok(value: Any, field: str) -> str | None:
	raw = str(value or "").strip()
	if not raw:
		return None
	try:
		day = date.fromisoformat(raw[:10])
		base = date.fromisoformat(str(frappe.utils.nowdate())[:10])
	except ValueError:
		raise DraftInvalid(T("date_bad"), field) from None
	if day < base - timedelta(days=1) or day > base + timedelta(days=400):
		raise DraftInvalid(T("date_range"), field)
	return day.isoformat()


def _time_ok(value: Any, field: str) -> str | None:
	raw = str(value or "").strip()
	if not raw:
		return None
	got = parse_time(raw)
	if not got:
		raise DraftInvalid(T("time_bad"), field)
	return got


def step(endpoint: str, label: str, **kwargs: Any) -> dict[str, Any]:
	return {"endpoint": endpoint, "label": label, "kwargs": kwargs, "bind": {}}


def plan(kind: str, data: Any, lang: str | None = None, allowed: Any = None) -> list[dict[str, Any]]:
	"""The ordered Studio calls that post this draft, every id re-checked against the database.

	A step may carry ``bind={"shoot_id": 0}``: the id of step 0's result is put into that argument when it runs.
	Raises :class:`DraftInvalid` (nothing was posted) when the draft is incomplete. ``allowed(endpoint)`` is the
	registry's role check, for a kind whose operations have different gates.
	"""
	lines.use(lang)
	if not isinstance(data, dict):
		raise DraftInvalid(T("draft_bad"))
	if kind == "idea":
		title = _clean(data.get("title") or data.get("title_ar"), 200, "title", need=True)
		fmt = str(data.get("format") or "").strip().lower() or None
		if fmt and fmt not in sc.FORMATS:
			raise DraftInvalid(T("idea_format"), "format")
		flavours = [str(f) for f in data.get("flavour_ids") or [] if f]
		bad = [f for f in flavours if not _exists("Studio Flavour", f)]
		if bad:
			raise DraftInvalid(T("flavour_missing", names=", ".join(bad)), "flavour_ids")
		ref = str(data.get("source_reference_id") or "").strip() or None
		if ref and not _exists("Studio Reference", ref):
			raise DraftInvalid(T("ref_missing"), "source_reference_id")
		return [
			step(
				"ideas.propose",
				title,
				title=title,
				title_ar=_clean(data.get("title_ar"), 200, "title_ar"),
				hook=_clean(data.get("hook"), 500, "hook", long=True),
				format=fmt,
				angle=_clean(data.get("angle"), 500, "angle", long=True),
				source_reference_id=ref,
				flavour_ids=flavours,
			)
		]
	if kind == "task":
		tasks = [t for t in data.get("tasks") or [] if isinstance(t, dict)]
		if not tasks:
			raise DraftInvalid(T("no_tasks"), "tasks")
		if len(tasks) > sc.MAX_TASKS:
			raise DraftInvalid(T("tasks_max", n=sc.MAX_TASKS), "tasks")
		out = []
		for t in tasks:
			text = _clean(t.get("text"), 400, "tasks", need=True, long=True)
			piece = str(t.get("piece_id") or "").strip() or None
			shoot = str(t.get("shoot_id") or "").strip() or None
			if piece and not _exists("Studio Piece", piece):
				raise DraftInvalid(T("piece_missing"), "tasks")
			if shoot and not _exists("Studio Shoot", shoot):
				raise DraftInvalid(T("shoot_missing"), "tasks")
			out.append(
				step(
					"today.task_create",
					text,
					text=text,
					assignee=_person_ok(t.get("assignee"), "tasks"),
					due=_date_ok(t.get("due"), "tasks"),
					due_time=_time_ok(t.get("due_time"), "tasks"),
					piece_id=piece,
					shoot_id=shoot,
				)
			)
		return out
	if kind == "task_done":
		task = str(data.get("task_id") or "").strip()
		if not task or not _exists("Studio Task", task):
			raise DraftInvalid(T("pick_task"), "task_id")
		skipped = bool(data.get("skipped"))
		return [step("today.task_tick", task, task_id=task, done=None if skipped else True, skipped=True if skipped else None)]
	if kind == "shoot":
		title = _clean(data.get("title"), 200, "title", need=True)
		shots = [s for s in data.get("shots") or [] if isinstance(s, dict)]
		if len(shots) > sc.MAX_SHOTS:
			raise DraftInvalid(T("shots_max", n=sc.MAX_SHOTS), "shots")
		steps = [
			step(
				"shoots.create",
				title,
				title=title,
				shoot_date=_date_ok(data.get("shoot_date"), "shoot_date"),
				shoot_time=_time_ok(data.get("shoot_time"), "shoot_time"),
				place=_clean(data.get("place"), 300, "place", long=True),
				people=_clean(data.get("people"), 300, "people", long=True),
				kit=_clean(data.get("kit"), 500, "kit", long=True),
				notes=_clean(data.get("notes"), 1500, "notes", long=True),
				assignee=_person_ok(data.get("assignee"), "assignee"),
			)
		]
		for i, s in enumerate(shots, 1):
			what = _clean(s.get("what"), 400, "shots", need=True, long=True)
			try:
				secs = float(s.get("len_s") or 0)
			except (TypeError, ValueError):
				raise DraftInvalid(T("shot_len"), "shots") from None
			kw: dict[str, Any] = {"what": what, "setup": _clean(s.get("setup"), 60, "shots"), "sort_order": float(i)}
			if secs > 0:
				kw["len_s"] = secs
			one = step("shoots.shot_set", what, **kw)
			one["bind"] = {"shoot_id": 0}
			steps.append(one)
		return steps
	if kind == "shot_note":
		shot = str(data.get("shot_id") or "").strip()
		if not shot or not _exists("Studio Shot", shot):
			raise DraftInvalid(T("pick_shot"), "shot_id")
		note = _clean(data.get("note"), 1500, "note", need=True, long=True)
		return [step("shoots.shot_note", note, shot_id=shot, note=note)]
	if kind == "comment":
		piece = str(data.get("piece_id") or "").strip()
		if not piece or not _exists("Studio Piece", piece):
			raise DraftInvalid(T("pick_piece"), "piece_id")
		version = frappe.db.get_value("Studio Piece", piece, "current_version")
		if not version:
			raise DraftInvalid(T("piece_no_version"), "piece_id")
		body = _clean(data.get("body"), 1500, "body", need=True, long=True)
		try:
			frame = int(float(data.get("frame") or 0))
		except (TypeError, ValueError):
			raise DraftInvalid(T("frame_num"), "frame") from None
		return [step("versions.comment", body, version_id=version, body=body, frame=frame if frame > 0 else None)]
	if kind == "reference":
		url = str(data.get("url") or "").strip() or None
		if url and not re.match(r"^https?://\S+$", url, re.I):
			raise DraftInvalid(T("url_http"), "url")
		image = str(data.get("image_media_id") or "").strip() or None
		text = _clean(data.get("text"), 1500, "text", long=True)
		if not (url or image or text):
			raise DraftInvalid(T("ref_need"), "url")
		title = _clean(data.get("title"), 200, "title", need=True)
		mtype = str(data.get("media_type") or "").strip().lower() or None
		if mtype and mtype not in sc.MEDIA_TYPES:
			raise DraftInvalid(T("media_bad"), "media_type")
		stype = str(data.get("src_type") or "").strip().lower() or src_type_for(url)
		if stype not in sc.SRC_TYPES:
			raise DraftInvalid(T("src_bad"), "src_type")
		return [
			step(
				"references.create",
				title,
				title=title,
				brand=_clean(data.get("brand"), 120, "brand"),
				url=url,
				media_type=mtype,
				src_type=stype,
				image_media_id=image,
				text=text,
				why=_clean(data.get("why"), 500, "why", long=True),
				take=_clean(data.get("take"), 500, "take", long=True),
			)
		]
	if kind in PLANS:
		if allowed is None:  # no role check handed in: nothing of phases 2 to 5 posts (deny by default)
			raise DraftInvalid(T("not_allowed"), permission=True)
		return PLANS[kind](data, allowed)
	raise DraftInvalid(T("nothing_to_confirm"))


def result_id(res: Any) -> str | None:
	"""The id of what an endpoint made: its own ``id``, a comment's version, else the first nested ``id``."""
	if not isinstance(res, dict):
		return None
	if res.get("id"):
		return str(res["id"])
	comment = res.get("comment")
	if isinstance(comment, dict) and comment.get("target_id"):
		return str(comment["target_id"])
	for value in res.values():
		if isinstance(value, dict) and value.get("id"):
			return str(value["id"])
	return None


# The kinds of phases 2 to 4 live in their own modules; they register their builders and plans here.
from jarz_social.services.studio_assistant import draft_creative, draft_founder, draft_work

for _module in (draft_work, draft_founder, draft_creative):
	BUILDERS.update(_module.BUILDERS)
	PLANS.update(_module.PLANS)
