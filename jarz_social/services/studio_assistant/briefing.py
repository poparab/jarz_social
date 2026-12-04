"""The Studio briefing: fixed sections read from the Studio's own endpoints, no model involved.

``kind="day"`` (the morning brief) lists, for the person's role: posts today, what waits on them (to approve / decisions /
ideas / to rate), shoots today, tasks overdue and due today, and last week's best piece. A creator gets their own work
first (posts, shoots, tasks, then what waits); the lead and the founder get what waits on them in the same order the
screen has always had. ``kind="week"`` is the Sunday review: the week's posts by status, its best pieces, the team's
ratings and next week's plan. A section the person's role may not read is left out, never an error. Every number comes
from an endpoint, as the person, and every line is worded in the reply language (``lines``).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from jarz_social.services.studio_assistant.lines import T

MAX_ROWS = 8
KINDS = ("day", "week")


def _s(value: Any, limit: int = 70) -> str:
	return " ".join(str(value or "").split())[:limit]


def _section(title: str, rows: list[dict[str, str]], empty: str) -> dict[str, Any]:
	return {"title": title, "rows": rows or [{"label": empty, "value": ""}], "count": len(rows)}


def _hhmm(value: Any) -> str:
	text = str(value or "")
	return text[11:16] if len(text) >= 16 and text[10] in "T " else ""


def _read(registry: Any, endpoint: str, **kwargs: Any) -> Any:
	"""The endpoint's result as the person, or None when it is not theirs to read or it failed."""
	if not registry.allowed(endpoint):
		return None
	try:
		result, error = registry.call(endpoint, **kwargs)
	except Exception:
		return None
	return None if error else result


def _is_lead(registry: Any) -> bool:
	"""The lead and the founder (the shoots endpoint's own gate): they see what waits on them first."""
	return registry.allowed("shoots.create")


def build(registry: Any, today: str, me_key: str | None, lang: str | None = None, kind: str = "day") -> dict[str, Any]:
	"""``{"date", "kind", "lang", "sections": [...], "say"}`` for the person, worded in ``lang``."""
	from jarz_social.services.studio_assistant import lines

	lines.use(lang)
	if kind == "week":
		return _week(registry, today, me_key, lines.current())
	return _day(registry, today, me_key, lines.current())


def _posts_today(registry: Any, today: str) -> dict[str, Any] | None:
	posts = _read(registry, "calendar.range", from_date=today, to_date=today)
	if posts is None:
		return None
	rows = [
		{"label": _s((p.get("piece") or {}).get("title") or p.get("title")), "value": f"{_s(p.get('channel'), 24)} {_hhmm(p.get('slot_time'))}".strip()}
		for p in (posts.get("posts") or [])[:MAX_ROWS]
	]
	return _section(T("b_posts_today"), rows, T("b_none_posts_today"))


def _waits(registry: Any) -> dict[str, Any] | None:
	counts = _read(registry, "inbox.counts")
	if counts is None:
		return None
	names = (("to_approve", "b_to_approve"), ("decisions", "b_decisions"), ("ideas", "b_ideas"), ("to_rate", "b_to_rate"))
	rows = [{"label": T(label), "value": str(int(counts.get(key) or 0))} for key, label in names if int(counts.get(key) or 0) > 0]
	return _section(T("b_waits"), rows, T("b_none_waits"))


def _shoots_today(registry: Any, today: str) -> dict[str, Any] | None:
	shoots = _read(registry, "shoots.list", from_date=today, to_date=today)
	if shoots is None:
		return None
	rows = [
		{"label": _s(s.get("title")), "value": " ".join(x for x in (_s(s.get("shoot_time"), 5), _s(s.get("place"), 30)) if x)}
		for s in (shoots.get("items") or [])[:MAX_ROWS]
	]
	return _section(T("b_shoots_today"), rows, T("b_none_shoots_today"))


def _tasks(registry: Any, today: str, me_key: str | None) -> list[dict[str, Any]]:
	"""Overdue and due-today sections from one read (the person's own tasks when they are a person)."""
	tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
	args: dict[str, Any] = {"status": "open", "due_before": tomorrow, "limit": MAX_ROWS * 2}
	if me_key:
		args["assignee"] = me_key
	tasks = _read(registry, "today.tasks", **args)
	if tasks is None:
		return []
	items = tasks.get("items") or []
	late = [t for t in items if str(t.get("due") or "")[:10] < today]
	now = [t for t in items if str(t.get("due") or "")[:10] == today]
	out = [_section(T("b_overdue"), [{"label": _s(t.get("text")), "value": str(t.get("due") or "")} for t in late[:MAX_ROWS]], T("b_none_overdue"))]
	if now:
		out.append(_section(T("b_tasks_today"), [{"label": _s(t.get("text")), "value": str(t.get("due_time") or "")[:5]} for t in now[:MAX_ROWS]], T("b_none_tasks_today")))
	return out


def _best_last_week(registry: Any, day: date) -> dict[str, Any] | None:
	monday = day - timedelta(days=day.weekday() + 7)
	best = _read(registry, "results.by_piece", from_date=monday.isoformat(), to_date=(monday + timedelta(days=6)).isoformat(), sort="views", limit=1)
	if best is None:
		return None
	items = best.get("items") or []
	rows = []
	if items:
		it = items[0]
		views = it.get("best_views")
		rows = [{"label": _s((it.get("piece") or {}).get("title")), "value": T("b_views", n=f"{int(views):,}") if views else ""}]
	return _section(T("b_best_last_week"), rows, T("b_none_best"))


def _say(sections: list[dict[str, Any]], key_busy: str, key_empty: str) -> str:
	busy = [f"{s['title']}: {s['count']}" for s in sections if s["count"]]
	return T(key_busy) + T("list_sep").join(busy) if busy else T(key_empty)


def _day(registry: Any, today: str, me_key: str | None, lang: str) -> dict[str, Any]:
	day = date.fromisoformat(today)
	lead = _is_lead(registry)
	posts, waits, shoots = _posts_today(registry, today), _waits(registry), _shoots_today(registry, today)
	tasks = _tasks(registry, today, me_key)
	best = _best_last_week(registry, day)
	order = [posts, waits, shoots, *tasks, best] if lead else [posts, shoots, *tasks, waits, best]
	sections = [s for s in order if s is not None]
	return {"date": today, "kind": "day", "lang": lang, "sections": sections, "say": _say(sections, "b_say_day", "b_say_day_empty")}


def _week(registry: Any, today: str, me_key: str | None, lang: str) -> dict[str, Any]:
	"""The Sunday review: the week of ``today`` (Monday to Sunday) and the plan of the week after."""
	day = date.fromisoformat(today)
	monday = day - timedelta(days=day.weekday())
	sunday = monday + timedelta(days=6)
	following = monday + timedelta(days=7)
	sections: list[dict[str, Any]] = []

	posts = _read(registry, "calendar.range", from_date=monday.isoformat(), to_date=sunday.isoformat())
	if posts is not None:
		by_status: dict[str, int] = {}
		for p in posts.get("posts") or []:
			by_status[str(p.get("status") or "-")] = by_status.get(str(p.get("status") or "-"), 0) + 1
		rows = [{"label": status, "value": str(n)} for status, n in sorted(by_status.items(), key=lambda kv: -kv[1])]
		sections.append(_section(T("b_week_posts"), rows, T("b_none_week_posts")))

	best = _read(registry, "results.by_piece", from_date=monday.isoformat(), to_date=sunday.isoformat(), sort="views", limit=3)
	if best is not None:
		rows = [
			{"label": _s((it.get("piece") or {}).get("title")), "value": T("b_views", n=f"{int(it['best_views']):,}") if it.get("best_views") else ""}
			for it in (best.get("items") or [])[:3]
		]
		sections.append(_section(T("b_week_results"), rows, T("b_none_best")))

	ratings = _read(registry, "results.ratings")
	if ratings is not None:
		counts = ratings.get("counts") or {}
		names = (("ready_to_run", "b_rate_ready"), ("team_split", "b_rate_split"), ("drop_or_rework", "b_rate_drop"))
		rows = [{"label": T(label), "value": str(int(counts.get(key) or 0))} for key, label in names if int(counts.get(key) or 0) > 0]
		sections.append(_section(T("b_week_ratings"), rows, T("b_none_ratings")))

	plan = _read(registry, "pieces.this_week", week_start=following.isoformat())
	if plan is not None:
		rows = []
		for g in plan.get("groups") or []:
			who = g.get("person") or g.get("team") or T("b_unassigned")
			parts = [f"{len(g.get(k) or [])} {T(label)}" for k, label in (("pieces", "b_n_pieces"), ("posts", "b_n_posts"), ("tasks", "b_n_tasks")) if g.get(k)]
			if parts:
				rows.append({"label": _s(who, 30), "value": ", ".join(parts)})
		sections.append(_section(T("b_next_week"), rows[:MAX_ROWS], T("b_none_next_week")))

	waits = _waits(registry)
	if waits is not None:
		sections.append(waits)
	return {
		"date": today,
		"kind": "week",
		"lang": lang,
		"week_start": monday.isoformat(),
		"week_end": sunday.isoformat(),
		"sections": sections,
		"say": _say(sections, "b_say_week", "b_say_week_empty"),
	}


def as_answer(brief: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
	"""The briefing as one text and the flat ``rows`` the answer card shows (a header row per section)."""
	lines: list[str] = []
	rows: list[dict[str, str]] = []
	for section in brief["sections"]:
		lines.append(section["title"])
		rows.append({"label": section["title"], "value": ""})
		for r in section["rows"]:
			lines.append(f"- {r['label']}" + (f" ({r['value']})" if r["value"] else ""))
			rows.append(r)
	return "\n".join(lines), rows
