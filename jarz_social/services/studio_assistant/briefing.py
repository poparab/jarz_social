"""The Studio briefing: a fixed set of sections read from the Studio's own endpoints, no model involved.

Sections (a section the person's role may not read is left out, never an error): posts today, what waits on them
(to approve / decisions / ideas / to rate), shoots today, their overdue tasks, and last week's best piece. Every number
comes from an endpoint, as the person.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

MAX_ROWS = 8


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


def build(registry: Any, today: str, me_key: str | None) -> dict[str, Any]:
	"""``{"date", "sections": [...], "say"}`` for the person (Arabic labels, digits)."""
	day = date.fromisoformat(today)
	sections: list[dict[str, Any]] = []

	posts = _read(registry, "calendar.range", from_date=today, to_date=today)
	if posts is not None:
		rows = [
			{"label": _s((p.get("piece") or {}).get("title") or p.get("title")), "value": f"{_s(p.get('channel'), 24)} {_hhmm(p.get('slot_time'))}".strip()}
			for p in (posts.get("posts") or [])[:MAX_ROWS]
		]
		sections.append(_section("بوستات النهارده", rows, "مفيش بوستات النهارده"))

	counts = _read(registry, "inbox.counts")
	if counts is not None:
		names = (("to_approve", "مستني موافقتك"), ("decisions", "قرارات مستنياك"), ("ideas", "أفكار جديدة"), ("to_rate", "مستني تقييمك"))
		rows = [{"label": label, "value": str(int(counts.get(key) or 0))} for key, label in names if int(counts.get(key) or 0) > 0]
		sections.append(_section("مستنياك", rows, "مفيش حاجة مستنياك"))

	shoots = _read(registry, "shoots.list", from_date=today, to_date=today)
	if shoots is not None:
		rows = [
			{"label": _s(s.get("title")), "value": " ".join(x for x in (_s(s.get("shoot_time"), 5), _s(s.get("place"), 30)) if x)}
			for s in (shoots.get("items") or [])[:MAX_ROWS]
		]
		sections.append(_section("تصوير النهارده", rows, "مفيش تصوير النهارده"))

	args: dict[str, Any] = {"status": "open", "due_before": today, "limit": MAX_ROWS}
	if me_key:
		args["assignee"] = me_key
	tasks = _read(registry, "today.tasks", **args)
	if tasks is not None:
		rows = [{"label": _s(t.get("text")), "value": str(t.get("due") or "")} for t in (tasks.get("items") or [])[:MAX_ROWS]]
		sections.append(_section("مهام متأخرة", rows, "مفيش مهام متأخرة"))

	monday = day - timedelta(days=day.weekday() + 7)
	best = _read(registry, "results.by_piece", from_date=monday.isoformat(), to_date=(monday + timedelta(days=6)).isoformat(), sort="views", limit=1)
	if best is not None:
		items = best.get("items") or []
		rows = []
		if items:
			it = items[0]
			views = it.get("best_views")
			rows = [{"label": _s((it.get("piece") or {}).get("title")), "value": f"{int(views):,} مشاهدة" if views else ""}]
		sections.append(_section("أحسن حاجة الأسبوع اللي فات", rows, "لسه مفيش قراءات للأسبوع اللي فات"))

	busy = [f"{s['title']}: {s['count']}" for s in sections if s["count"]]
	say = "ملخص النهارده. " + "، ".join(busy) if busy else "مفيش حاجة مستنياك النهارده."
	return {"date": today, "sections": sections, "say": say}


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
