"""Questions: a read-only tool loop over the Studio's own read endpoints.

The model gets a handful of tools; each one calls an existing Studio read endpoint in-process as the person (through
``registry.call``), so every role gate of that endpoint applies unchanged: a tool the person's role may not call is not
offered, and a call the model makes anyway comes back as an error. Nothing here writes. The loop ends after a few
rounds, a wall-clock budget or a token budget, with one last no-tools call to answer from what was found.
"""

from __future__ import annotations

import json
import time
from typing import Any

from jarz_social.services.studio_assistant.lines import T

MAX_ROUNDS = 5
MAX_CALLS_PER_ROUND = 4
WALL_CLOCK_SECONDS = 50.0
CALL_TIMEOUT_SECONDS = 25.0
MAX_INPUT_TOKENS = 60000
MAX_TOKENS = 1500
MAX_RESULT_CHARS = 7000
MAX_LIST = 25
MAX_SUMMARY_TOOLS = 8
#: Bulky or visual keys the model does not need to answer a question; dropped from a tool result.
DROP_KEYS = frozenset(
	{"thumb", "picture", "actions", "thumb_url", "poster_url", "feed_url", "image", "media", "cover", "legacy_id", "needs", "cdn_url", "url_signed"}
)

_S = {"type": "string"}
_DATE = {"type": "string", "description": "YYYY-MM-DD"}
_INT = {"type": "integer"}


def _tool(endpoint: str, description: str, props: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
	return {
		"endpoint": endpoint,
		"description": description,
		"input_schema": {"type": "object", "properties": props, "required": list(required), "additionalProperties": False},
	}


TOOL_DEFS: dict[str, dict[str, Any]] = {
	"today_get": _tool("today.get", "What waits on the speaker today (or on another date): posts, reviews, tasks, shoots.", {"date": _DATE}),
	"today_tasks": _tool(
		"today.tasks",
		"One-off tasks. status open|done|all; assignee is a person key; due_before a date.",
		{"assignee": _S, "status": {"type": "string", "enum": ["open", "done", "all"]}, "due_before": _DATE, "limit": _INT},
	),
	"calendar_range": _tool(
		"calendar.range",
		"Posts (the content calendar) between two dates, with channel, slot time and status.",
		{"from_date": _DATE, "to_date": _DATE, "channel": _S, "status": _S, "assignee": _S},
		("from_date", "to_date"),
	),
	"pieces_list": _tool(
		"pieces.list",
		"Pieces of content. stage is one of Idea, Script, To shoot, To edit, In review, Approved, Scheduled, Posted, Read; q searches the title.",
		{"stage": _S, "assignee": _S, "format": _S, "q": _S, "due_before": _DATE, "limit": _INT},
	),
	"pieces_get": _tool("pieces.get", "One piece in full: stage, assignee, versions, posts.", {"piece_id": _S}, ("piece_id",)),
	"pieces_this_week": _tool("pieces.this_week", "The week's plan of pieces; week_start is a Monday.", {"week_start": _DATE}),
	"shoots_list": _tool(
		"shoots.list", "Shoots between two dates with their status and shot counts.", {"from_date": _DATE, "to_date": _DATE, "status": _S, "include_done": {"type": "boolean"}}
	),
	"results_summary": _tool(
		"results.summary",
		"Results grouped (group_by: format, persona, layer, flavour...) between two dates: views, hold, spend, purchases.",
		{"from_date": _DATE, "to_date": _DATE, "group_by": _S},
	),
	"results_by_piece": _tool(
		"results.by_piece",
		"Results per piece between two dates. sort is views, hold3 or recent. Best post of a week: sort views, limit 3.",
		{"from_date": _DATE, "to_date": _DATE, "sort": {"type": "string", "enum": ["views", "hold3", "recent"]}, "limit": _INT},
	),
	"results_scorecard": _tool(
		"results.scorecard", "The weekly scorecard (the week's lines and their verdicts); week_start is a Monday.", {"week_start": _DATE}
	),
	"inbox_counts": _tool("inbox.counts", "How many things wait on the speaker: to approve, decisions, ideas, to rate, notifications.", {}),
}


def allowed_tools(registry: Any) -> list[str]:
	"""The tools whose endpoint the person's role may call (the same gate as the endpoint itself)."""
	return [n for n, d in TOOL_DEFS.items() if registry.allowed(d["endpoint"])]


# ---- results -------------------------------------------------------------------------------


def slim(value: Any, depth: int = 0) -> Any:
	"""A tool result without the bulky or visual parts, lists cut to 25."""
	if depth > 6:
		return None
	if isinstance(value, dict):
		return {k: slim(v, depth + 1) for k, v in value.items() if k not in DROP_KEYS}
	if isinstance(value, list):
		return [slim(v, depth + 1) for v in value[:MAX_LIST]]
	return value


def cap_result(value: Any) -> str:
	text = json.dumps(slim(value), ensure_ascii=False, default=str)
	return text if len(text) <= MAX_RESULT_CHARS else text[:MAX_RESULT_CHARS] + " ...[cut]"


def run_tool(registry: Any, name: str, args: Any) -> dict[str, Any]:
	"""One tool call. Returns the endpoint's result, or ``{"error": ...}``; never raises."""
	tool = TOOL_DEFS.get(str(name))
	if not tool:
		return {"error": f"unknown tool {name}"}
	if not registry.allowed(tool["endpoint"]):
		return {"error": "not allowed for this person"}
	props = tool["input_schema"]["properties"]
	kwargs = {k: v for k, v in (args if isinstance(args, dict) else {}).items() if k in props and v not in (None, "")}
	if "limit" in kwargs:
		try:
			kwargs["limit"] = max(1, min(int(kwargs["limit"]), MAX_LIST))
		except (TypeError, ValueError):
			kwargs.pop("limit")
	try:
		result, error = registry.call(tool["endpoint"], **kwargs)
	except Exception as exc:  # a tool failing must not end the answer
		return {"error": f"{type(exc).__name__}"}
	if error:
		return {"error": str(error.get("message") or error.get("code") or "failed")[:300]}
	return {"result": result}


def summarize_call(name: str, args: Any, outcome: dict[str, Any]) -> str:
	shown = ", ".join(f"{k}={v}" for k, v in (args or {}).items() if v not in (None, "")) if isinstance(args, dict) else ""
	return f"{name}({shown})" + (" -> error" if outcome.get("error") else "")


# ---- the loop ------------------------------------------------------------------------------


STUDY_PROMPT = (
	"This is a STUDY: the person wants to know what worked. Read the results for the period they name (default: the last "
	"30 days; weeks start on Monday) with results_summary grouped by format, persona and flavour, results_by_piece sorted "
	"by views and by hold3, and results_scorecard when it helps. Give at most 3 findings, each with its numbers and the "
	"pieces behind it, then ONE suggestion for what to make next. Never claim a cause you cannot see in the numbers; say "
	"when there is too little data."
)


def system_prompt(ctx: dict[str, Any], names: list[str], study: bool = False) -> str:
	me = ctx.get("me")
	language = "English" if ctx.get("lang") == "en" else "short, plain Egyptian Arabic"
	return (
		"You answer questions of a member of Jarz Studio (the content team of an Egyptian dessert brand) about their "
		"content calendar, tasks, shoots and results. Use the tools to read the real data; never guess a number, a date "
		"or a name. You only read: you cannot change anything, and you never claim to have done something.\n"
		+ (STUDY_PROMPT if study else "")
		+ f"Today is {ctx['weekday']} {ctx['today']}. The speaker is "
		+ (f"{me['name']} ({me['key']}, {me['role']})" if me else "not linked to a Studio person")
		+ ". Resolve relative dates ('tomorrow', 'بكرة', 'الأسبوع ده', 'الأسبوع اللي فات') from today; weeks start on Monday.\n"
		f"Answer in {language}, numbers as digits, "
		"at most 6 short lines or bullets, naming pieces by their titles. If a tool says it is not allowed, say that this "
		"is not available to the speaker's role. If the data has no answer, say so.\n"
		"Tools available to this person: " + ", ".join(names) + "."
	)


def _bget(block: Any, key: str) -> Any:
	return block.get(key) if isinstance(block, dict) else getattr(block, key, None)


def _block_dict(block: Any) -> dict[str, Any]:
	if isinstance(block, dict):
		return block
	kind = _bget(block, "type")
	if kind == "tool_use":
		return {"type": "tool_use", "id": _bget(block, "id"), "name": _bget(block, "name"), "input": _bget(block, "input") or {}}
	return {"type": "text", "text": str(_bget(block, "text") or "")}


def _client(api_key: str) -> Any:
	import anthropic

	return anthropic.Anthropic(api_key=api_key, timeout=60.0, max_retries=0)


def _create(client: Any, **kwargs: Any) -> Any:
	return client.messages.create(**kwargs)


def first_sentence(text: str, limit: int = 160) -> str:
	text = " ".join(str(text or "").split())
	for sep in ("۔", "؟", "?", ".", "!", "\n"):
		if sep in text[:limit]:
			return text[: text.index(sep) + 1]
	return text[:limit]


def answer(
	registry: Any,
	ctx: dict[str, Any],
	question: str,
	api_key: str,
	model: str,
	history: str | None = None,
	budget: float | None = None,
	study: bool = False,
) -> dict[str, Any]:
	"""Answer one question with the tools the person's role allows. Never raises; a failure is a polite answer."""
	wall = min(WALL_CLOCK_SECONDS, budget) if budget is not None else WALL_CLOCK_SECONDS
	if wall < 8:
		return failed()
	names = allowed_tools(registry)
	if not names:
		return failed(T("ask_not_available"))
	try:
		client = _client(api_key)
	except Exception:
		return failed()
	tools = [{"name": n, "description": TOOL_DEFS[n]["description"], "input_schema": TOOL_DEFS[n]["input_schema"]} for n in names]
	user_text = question
	if history:
		user_text = f"[earlier in this conversation]\n{str(history)[:2500]}\n\n[new question]\n{question}"
	messages: list[dict[str, Any]] = [{"role": "user", "content": user_text}]
	system = system_prompt(ctx, names, study)
	started = time.monotonic()
	used: list[dict[str, str]] = []
	tokens = {"in": 0, "out": 0}
	state = {"text": "", "stop": False}

	def call(allow_tools: bool) -> Any:
		left = wall - (time.monotonic() - started)
		scoped = client
		if hasattr(client, "with_options"):
			try:
				scoped = client.with_options(timeout=max(3.0, min(CALL_TIMEOUT_SECONDS, left)), max_retries=0)
			except Exception:
				scoped = client
		try:
			resp = _create(
				scoped,
				model=model,
				max_tokens=MAX_TOKENS,
				system=system,
				messages=messages,
				tools=tools,
				tool_choice={"type": "auto"} if allow_tools else {"type": "none"},
				extra_body={"output_config": {"effort": "low"}},
			)
		except Exception:
			state["stop"] = True
			return None
		usage = getattr(resp, "usage", None)
		tokens["in"] += int(getattr(usage, "input_tokens", 0) or 0)
		tokens["out"] += int(getattr(usage, "output_tokens", 0) or 0)
		return resp

	def texts(resp: Any) -> str:
		return "\n".join(str(_bget(b, "text") or "") for b in resp.content if _bget(b, "type") == "text").strip()

	finished = False
	for _round in range(MAX_ROUNDS):
		if time.monotonic() - started >= wall or tokens["in"] >= MAX_INPUT_TOKENS:
			break
		resp = call(True)
		if resp is None:
			break
		calls = [b for b in resp.content if _bget(b, "type") == "tool_use"]
		state["text"] = texts(resp) or state["text"]
		if not calls:
			finished = True
			break
		messages.append({"role": "assistant", "content": [_block_dict(b) for b in resp.content]})
		results = []
		for n, b in enumerate(calls):
			name, args = str(_bget(b, "name")), _bget(b, "input") or {}
			if n >= MAX_CALLS_PER_ROUND:
				outcome: dict[str, Any] = {"error": f"too many tool calls in one round (max {MAX_CALLS_PER_ROUND})"}
			else:
				outcome = run_tool(registry, name, args)
			if len(used) < MAX_SUMMARY_TOOLS:
				used.append({"name": name, "summary": summarize_call(name, args, outcome)})
			results.append({"type": "tool_result", "tool_use_id": _bget(b, "id"), "content": cap_result(outcome)})
		messages.append({"role": "user", "content": results})
	if not finished and not state["stop"]:
		nudge = {"type": "text", "text": "Answer now with what you have found."}
		if messages[-1]["role"] == "user" and isinstance(messages[-1]["content"], list):
			messages[-1]["content"].append(nudge)
		else:
			messages.append({"role": "user", "content": [nudge]})
		resp = call(False)
		if resp is not None:
			state["text"] = texts(resp) or state["text"]
	text = state["text"].strip()
	if not text:
		return {**failed(T("ask_no_answer")), "tools": used}
	return {
		"answer": text,
		"say": first_sentence(text),
		"rows": [],
		"tools": used,
		"input_tokens": tokens["in"],
		"output_tokens": tokens["out"],
	}


def failed(text: str | None = None) -> dict[str, Any]:
	text = text or T("ask_failed")
	return {"answer": text, "say": text, "rows": [], "tools": [], "input_tokens": 0, "output_tokens": 0}
