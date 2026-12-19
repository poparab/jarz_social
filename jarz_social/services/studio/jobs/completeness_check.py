"""The daily completeness check: which live pieces lack data their stage requires (Studio Requirement rows).

For every piece that is not archived, not parked and not Rejected, it computes what the table requires at the piece's CURRENT
stage (Warn and Block rows both; ``requirements.missing``) and writes warnings for Today (src ``jobs-completeness``; the day's
rows replaced on every run, so the list shrinks as pieces are completed):

* one aggregate signal a day: "N pieces miss required data", with the count per field;
* one advice signal when titles name a delayed launch (never refused anywhere);
* one signal per piece at In review, Approved or Scheduled (those matter most: they are about to go out).

Only reads pieces and writes signals, so it runs in Shadow too. The ``caption`` field is judged only when a row asks for it.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any, Iterable, Mapping

import frappe

from jarz_social.services.studio import blocked_terms, lifecycle_facts, requirements, words
from jarz_social.services.studio.jobs import base

SRC = "jobs-completeness"
PER_PIECE_STAGES = ("In review", "Approved", "Scheduled")
PIECE_FIELDS = [
	"name", "title", "stage", "format", "use", "persona", "situation", "layer", "level", "no_flavour", "title_ar",
	"script_opening", "assignee", "parked", "archived",
]  # fmt: skip


def decide(
	pieces: Iterable[Mapping[str, Any]],
	rows: Iterable[Mapping[str, Any]] | None,
	today: date,
	posts: Mapping[str, list] | None = None,
) -> list[dict]:
	"""Signal rows. ``pieces``: the piece dicts (``flavours`` as names, ``script_lines`` as dicts, ``assignee_name``);
	``posts``: ``{piece name: [post dicts]}`` when a caption row needs them, else None."""
	rows = list(requirements.DEFAULT_ROWS if rows is None else rows)
	per_field: Counter = Counter()
	short = 0
	delayed = 0
	out: list[dict] = []
	for p in sorted(pieces, key=lambda r: str(r.get("name"))):
		if requirements.exempt(p):
			continue
		if blocked_terms.delayed(p.get("title")) or blocked_terms.delayed(p.get("title_ar")):
			delayed += 1
		miss = requirements.missing(p, p.get("stage"), rows, today, None if posts is None else posts.get(p["name"], []))
		if not miss:
			continue
		short += 1
		per_field.update(m["field"] for m in miss)
		if p.get("stage") in PER_PIECE_STAGES:
			out.append(
				{
					"key": f"completeness:{p['name']}",
					"level": "warn",
					"text": words.line(
						"sig.completeness_piece",
						title=p.get("title") or p["name"],
						stage=words.term("stage", p["stage"]),
						fields=words.joined([words.term("reqfield", m["field"]) for m in miss], sep=words.line("sep.comma")),
					),
					"owner": p.get("assignee_name") or "Ali",
					"ids": {"piece": p["name"]},
				}
			)
	if delayed:  # advice only: nothing refuses a delayed-launch title (Carrot is in production)
		out.append(
			{
				"key": "completeness:delayed-titles",
				"level": "warn",
				"text": words.line("sig.title_delayed", n=delayed),
				"owner": "Ali",
				"ids": {"count": delayed},
			}
		)
	if short:
		counts = words.joined(
			[f"{words.term('reqfield', f)} {per_field[f]}" for f in requirements.FIELDS if per_field[f]],
			sep=words.line("sep.comma"),
		)
		out.insert(
			0,
			{
				"key": "completeness:total",
				"level": "warn",
				"text": words.line("sig.completeness_total", n=short, counts=counts),
				"owner": "Ali",
				"ids": {"count": short},
			},
		)
	return out


def load() -> tuple[list[dict], list[dict] | None, dict | None]:
	"""(pieces, requirement rows, posts by piece or None). Rows are the table, or the seed rows when it was never seeded."""
	rows = requirements.rows_or_default()
	pieces = [
		dict(p)
		for p in frappe.get_all(
			"Studio Piece",
			filters={"archived": ["!=", 1], "stage": ["!=", "Rejected"], "parked": ["in", ["", None]]},
			fields=PIECE_FIELDS,
			limit_page_length=0,
		)
	]
	pieces = [p for p in pieces if not requirements.exempt(p)]
	names = [p["name"] for p in pieces] or ["-"]
	for p in pieces:
		p["flavours"], p["script_lines"] = [], []
	by = {p["name"]: p for p in pieces}
	for r in frappe.get_all(
		"Studio Piece Flavour", filters={"parent": ["in", names], "parenttype": "Studio Piece"}, fields=["parent", "flavour"],
		parent_doctype="Studio Piece", limit_page_length=0,
	):  # fmt: skip
		by[r["parent"]]["flavours"].append(r.get("flavour"))
	if any(r.get("field") == "script" and not r.get("archived") for r in rows):
		for r in frappe.get_all(
			"Studio Script Line", filters={"parent": ["in", names], "parenttype": "Studio Piece"}, fields=["parent", "line"],
			parent_doctype="Studio Piece", limit_page_length=0,
		):  # fmt: skip
			by[r["parent"]]["script_lines"].append({"line": r.get("line")})
	people = {
		r["name"]: r.get("full_name")
		for r in frappe.get_all(
			"Studio Person",
			filters={"name": ["in", [p["assignee"] for p in pieces if p.get("assignee")] or ["-"]]},
			fields=["name", "full_name"],
			limit_page_length=0,
		)
	}
	for p in pieces:
		p["assignee_name"] = people.get(p.get("assignee"))
	posts = None
	if any(r.get("field") == "caption" and not r.get("archived") for r in rows):
		posts = lifecycle_facts._posts(names)
	return pieces, rows, posts


def _run(ctx: base.Ctx) -> None:
	pieces, rows, posts = load()
	ctx.count("checked", len(pieces))
	out = decide(pieces, rows, ctx.today, posts)
	ctx.count("flagged", sum(1 for r in out if r["key"] not in ("completeness:total", "completeness:delayed-titles")))
	base.write_signals(SRC, out, ctx.today, ctx)


SPEC = base.JobSpec("completeness_check", "Completeness check", 1440, True, _run, "50 7 * * *")


def run(now=None) -> dict:
	return base.run_job(SPEC, now)
