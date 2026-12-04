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

from jarz_social.services.studio_assistant import schema as sc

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

	def __init__(self, message: str, field: str | None = None):
		super().__init__(message)
		self.field = field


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


def parse_date(value: Any, today: str, warnings: list[str] | None = None, what: str = "التاريخ") -> str | None:
	"""``YYYY-MM-DD`` when it is a real date within a day before today and a year after, else None (with a warning)."""
	raw = str(value or "").translate(_DIGITS).strip()
	if not raw:
		return None
	try:
		day = date.fromisoformat(raw[:10])
		base = date.fromisoformat(today)
	except ValueError:
		if warnings is not None:
			warnings.append(f"{what} مش واضح، اختاره بنفسك")
		return None
	if day < base - timedelta(days=1) or day > base + timedelta(days=400):
		if warnings is not None:
			warnings.append(f"{what} ({day.isoformat()}) بعيد عن النهارده، راجعه")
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
			warnings.append(f"النكهة «{raw}» مش في القايمة، ضيفها بنفسك")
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
		asks.append(f"تقصد أنهي {what}: " + " ولا ".join(f"«{_name_of(c)}»" for c in candidates) + "؟")
	else:
		warnings.append(f"مالقيتش {what} «{str(said).strip()[:60]}» في القايمة")
	return None


def _person(said: Any, ctx: dict[str, Any], warnings: list[str], asks: list[str], where: str) -> str | None:
	said = str(said or "").strip()
	key, cands = match_person(said, ctx)
	if said and not key:
		names = [p["name"] for p in ctx.get("people") or [] if p["key"] in cands]
		if names:
			asks.append(f"{where}: تقصد مين: " + " ولا ".join(names) + "؟")
		else:
			warnings.append(f"{where}: مالقيتش «{said[:40]}» في الفريق")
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
		asks.append("إيه فكرة الريلز بالظبط؟")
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
		warnings.append(f"أول {sc.MAX_TASKS} مهام بس اتحطوا، ابعت الباقي في رسالة تانية")
		raw = raw[: sc.MAX_TASKS]
	tasks = []
	for n, t in enumerate(raw, 1):
		text = long_text_of(t.get("text"), 400)
		if not text:
			continue
		piece = _pick(t.get("piece"), ctx.get("pieces") or [], ("title", "title_ar"), warnings, asks, "البيس")
		shoot = _pick(t.get("shoot"), ctx.get("shoots") or [], ("title",), warnings, asks, "التصوير")
		tasks.append(
			{
				"text": text,
				"assignee": _person(t.get("assignee"), ctx, warnings, asks, f"المهمة {n}"),
				"due": parse_date(t.get("due"), ctx["today"], warnings, f"ميعاد المهمة {n}"),
				"due_time": parse_time(t.get("due_time")),
				"piece_id": piece["id"] if piece else None,
				"shoot_id": shoot["id"] if shoot else None,
			}
		)
	if not tasks:
		asks.append("إيه المهمة بالظبط؟")
	return _out("task", {"tasks": tasks}, warnings, asks, act)


def build_task_done(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	said = act.get("task") or act.get("title") or act.get("body")
	task = _pick(said, ctx.get("tasks") or [], ("text",), warnings, asks, "المهمة")
	if not task and not asks and not warnings:
		asks.append("أنهي مهمة خلصتها؟")
	draft = {
		"task_id": task["id"] if task else None,
		"task_text": task["text"] if task else None,
		"skipped": bool(act.get("skipped")),
	}
	return _out("task_done", draft, warnings, asks, act)


def build_shoot(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	assignee = _person(act.get("person"), ctx, warnings, asks, "التصوير")
	raw = [s for s in act.get("shots") or [] if isinstance(s, dict)]
	if len(raw) > sc.MAX_SHOTS:
		warnings.append(f"أول {sc.MAX_SHOTS} لقطة بس اتحطوا")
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
		"shoot_date": parse_date(act.get("date"), ctx["today"], warnings, "ميعاد التصوير"),
		"shoot_time": parse_time(act.get("time")),
		"place": long_text_of(act.get("place"), 300),
		"people": long_text_of(act.get("people"), 300),
		"kit": long_text_of(act.get("kit"), 500),
		"notes": long_text_of(act.get("notes") or act.get("body"), 1500),
		"assignee": assignee,
		"shots": shots,
	}
	if not draft["title"]:
		asks.append("اسم التصوير إيه؟")
	return _out("shoot", draft, warnings, asks, act)


def build_shot_note(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	shot = _pick(act.get("shot"), ctx.get("shots") or [], ("what", "setup"), warnings, asks, "اللقطة")
	note = long_text_of(act.get("body") or act.get("notes"), 1500)
	shoot = next((s for s in ctx.get("shoots") or [] if shot and s["id"] == shot["shoot"]), None)
	if not shot and not asks and not warnings:
		asks.append("الملاحظة على أنهي لقطة؟")
	if not note:
		asks.append("الملاحظة نفسها إيه؟")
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
	piece = _pick(act.get("piece"), ctx.get("pieces") or [], ("title", "title_ar"), warnings, asks, "البيس")
	body = long_text_of(act.get("body"), 1500)
	if not piece and not asks and not warnings:
		asks.append("التعليق على أنهي بيس؟")
	if not body:
		asks.append("التعليق نفسه إيه؟")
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
		warnings.append("البيس ده لسه ملوش نسخة نعلّق عليها")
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
		asks.append("ابعت اللينك أو الصورة اللي عايز تحفظها.")
	return _out("reference", draft, warnings, asks, act)


BUILDERS = {
	"idea": build_idea,
	"task": build_task,
	"task_done": build_task_done,
	"shoot": build_shoot,
	"shot_note": build_shot_note,
	"comment": build_comment,
	"reference": build_reference,
}

NEEDS_REVIEW_AR = "فيه حاجات محتاجة تراجعها قبل التأكيد"
DEFAULT_SAY = {
	"idea": "جهزت الفكرة، راجعها وأكد",
	"task": "جهزت المهام، راجعها وأكد",
	"task_done": "جهزت إنك خلصت المهمة، أكد",
	"shoot": "جهزت التصوير، راجعه وأكد",
	"shot_note": "جهزت الملاحظة على اللقطة، أكد",
	"comment": "جهزت التعليق، راجعه وأكد",
	"reference": "جهزت المرجع، راجعه وأكد",
}


def honest_say(out: dict[str, Any]) -> str | None:
	"""A spoken line that never claims more than the draft holds: the question, or the review note, when something is missing."""
	if out.get("ask_back"):
		return out["ask_back"]
	if out.get("warnings"):
		return NEEDS_REVIEW_AR
	return out.get("say") or DEFAULT_SAY.get(out["kind"])


def unsupported(act: dict[str, Any], reason: str | None = None) -> dict[str, Any]:
	line = reason or text_of(act.get("say"), 300) or "ده مش حاجة المساعد بيعملها دلوقتي، اعملها من التطبيق."
	return {**_out("unsupported", None, [], [], act), "answer": line, "say": line}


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
	acts = sc.action_items(raw)[: sc.MAX_ACTIONS]
	if not acts:
		return [unsupported({}, "مفهمتش المطلوب، قولها تاني بشكل تاني.")]
	outs: list[dict[str, Any]] = []
	for act in acts:
		kind = forced_kind or str(act.get("kind") or "unsupported")
		if kind not in sc.ALL_KINDS:
			kind = "unsupported"
		if kind != "unsupported" and not allowed.get(kind):
			outs.append(unsupported(act, "ده مش متاح لحسابك."))
		elif kind in BUILDERS:
			out = BUILDERS[kind](act, ctx, has_image)
			out["say"] = honest_say(out)
			outs.append(out)
		elif kind == "ask":
			question = text_of(act.get("question"), 600) or text_of(ctx.get("input_text"), 600)
			outs.append({**_out("ask", None, [], [], act), "ask_question": question})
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
		raise DraftInvalid("الشخص ده مش في الفريق أو متوقف.", field)
	return key


def _clean(value: Any, limit: int, field: str, need: bool = False, long: bool = False) -> str | None:
	out = (long_text_of if long else text_of)(value, limit)
	if need and not out:
		raise DraftInvalid("املا الخانة دي قبل التأكيد.", field)
	return out


def _date_ok(value: Any, field: str) -> str | None:
	raw = str(value or "").strip()
	if not raw:
		return None
	try:
		day = date.fromisoformat(raw[:10])
		base = date.fromisoformat(str(frappe.utils.nowdate())[:10])
	except ValueError:
		raise DraftInvalid("التاريخ مش صح.", field) from None
	if day < base - timedelta(days=1) or day > base + timedelta(days=400):
		raise DraftInvalid("التاريخ بعيد عن النهارده (من امبارح لحد 400 يوم قدام).", field)
	return day.isoformat()


def _time_ok(value: Any, field: str) -> str | None:
	raw = str(value or "").strip()
	if not raw:
		return None
	got = parse_time(raw)
	if not got:
		raise DraftInvalid("الوقت مش صح (مثلا 14:30).", field)
	return got


def step(endpoint: str, label: str, **kwargs: Any) -> dict[str, Any]:
	return {"endpoint": endpoint, "label": label, "kwargs": kwargs, "bind": {}}


def plan(kind: str, data: Any) -> list[dict[str, Any]]:
	"""The ordered Studio calls that post this draft, every id re-checked against the database.

	A step may carry ``bind={"shoot_id": 0}``: the id of step 0's result is put into that argument when it runs.
	Raises :class:`DraftInvalid` (nothing was posted) when the draft is incomplete.
	"""
	if not isinstance(data, dict):
		raise DraftInvalid("المسودة مش صحيحة.")
	if kind == "idea":
		title = _clean(data.get("title") or data.get("title_ar"), 200, "title", need=True)
		fmt = str(data.get("format") or "").strip().lower() or None
		if fmt and fmt not in sc.FORMATS:
			raise DraftInvalid("نوع الفكرة مش صح.", "format")
		flavours = [str(f) for f in data.get("flavour_ids") or [] if f]
		bad = [f for f in flavours if not _exists("Studio Flavour", f)]
		if bad:
			raise DraftInvalid("نكهة مش موجودة: " + ", ".join(bad), "flavour_ids")
		ref = str(data.get("source_reference_id") or "").strip() or None
		if ref and not _exists("Studio Reference", ref):
			raise DraftInvalid("المرجع ده مش موجود.", "source_reference_id")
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
			raise DraftInvalid("مفيش مهام تتبعت.", "tasks")
		if len(tasks) > sc.MAX_TASKS:
			raise DraftInvalid(f"أقصى عدد مهام {sc.MAX_TASKS} في المرة.", "tasks")
		out = []
		for t in tasks:
			text = _clean(t.get("text"), 400, "tasks", need=True, long=True)
			piece = str(t.get("piece_id") or "").strip() or None
			shoot = str(t.get("shoot_id") or "").strip() or None
			if piece and not _exists("Studio Piece", piece):
				raise DraftInvalid("البيس ده مش موجود.", "tasks")
			if shoot and not _exists("Studio Shoot", shoot):
				raise DraftInvalid("التصوير ده مش موجود.", "tasks")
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
			raise DraftInvalid("اختار المهمة اللي خلصتها.", "task_id")
		skipped = bool(data.get("skipped"))
		return [step("today.task_tick", task, task_id=task, done=None if skipped else True, skipped=True if skipped else None)]
	if kind == "shoot":
		title = _clean(data.get("title"), 200, "title", need=True)
		shots = [s for s in data.get("shots") or [] if isinstance(s, dict)]
		if len(shots) > sc.MAX_SHOTS:
			raise DraftInvalid(f"أقصى عدد لقطات {sc.MAX_SHOTS} في المرة.", "shots")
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
				raise DraftInvalid("طول اللقطة لازم يكون رقم.", "shots") from None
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
			raise DraftInvalid("اختار اللقطة.", "shot_id")
		note = _clean(data.get("note"), 1500, "note", need=True, long=True)
		return [step("shoots.shot_note", note, shot_id=shot, note=note)]
	if kind == "comment":
		piece = str(data.get("piece_id") or "").strip()
		if not piece or not _exists("Studio Piece", piece):
			raise DraftInvalid("اختار البيس.", "piece_id")
		version = frappe.db.get_value("Studio Piece", piece, "current_version")
		if not version:
			raise DraftInvalid("البيس ده لسه ملوش نسخة نعلّق عليها.", "piece_id")
		body = _clean(data.get("body"), 1500, "body", need=True, long=True)
		try:
			frame = int(float(data.get("frame") or 0))
		except (TypeError, ValueError):
			raise DraftInvalid("رقم الفريم لازم يكون رقم.", "frame") from None
		return [step("versions.comment", body, version_id=version, body=body, frame=frame if frame > 0 else None)]
	if kind == "reference":
		url = str(data.get("url") or "").strip() or None
		if url and not re.match(r"^https?://\S+$", url, re.I):
			raise DraftInvalid("اللينك لازم يبدأ بـ http.", "url")
		image = str(data.get("image_media_id") or "").strip() or None
		text = _clean(data.get("text"), 1500, "text", long=True)
		if not (url or image or text):
			raise DraftInvalid("حط لينك أو صورة أو نص للمرجع.", "url")
		title = _clean(data.get("title"), 200, "title", need=True)
		mtype = str(data.get("media_type") or "").strip().lower() or None
		if mtype and mtype not in sc.MEDIA_TYPES:
			raise DraftInvalid("نوع الميديا مش صح.", "media_type")
		stype = str(data.get("src_type") or "").strip().lower() or src_type_for(url)
		if stype not in sc.SRC_TYPES:
			raise DraftInvalid("مصدر المرجع مش صح.", "src_type")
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
	raise DraftInvalid("مفيش حاجة تتأكد في الطلب ده.")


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
