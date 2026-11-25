"""Reports and decisions into Studio Report / Studio Decision (DATA_MODEL 9.1, 9.2).

Two sources, both private and both read here, never copied anywhere else:

* ``<seed_dir>/reports.json`` and ``<seed_dir>/decisions.json``, the one-off collection of the Artifact page index
  (shapes: ``scripts/studio-rebuild/seed/seed_report.md``);
* the ``refnote`` table of the SQLite export (the three weekly "what's working now" summaries and ``winrates``), which
  DATA_MODEL 9.2 turns into reports: ``title`` and ``text`` become ``summary``, ``by`` becomes ``created_by``,
  ``created`` becomes ``report_date``, ``winrates`` rows become ``data_json``.

Idempotent by ``legacy_id`` (a re-run changes nothing), never notifies (the import flag is set by ``import_sqlite``
for the whole write), and never answers a decision as anyone: ``answered_by`` stays empty (the pages hold no person id),
``answered_at`` is the stored time.

The mapping below was written from ``seed_report.md`` and DATA_MODEL; a key the seed spells another way is listed in
``problems`` instead of being guessed (``ALIASES`` names every spelling accepted), so the first dry run on the real
files shows what to adjust before a real run.
"""

from __future__ import annotations

import json
import os
from typing import Any, Iterable

from jarz_social.migrate.common import Problems, ref

KINDS = (
	"Ads read", "Plan", "Study", "Retro", "Competitor daily", "Reference intake", "Weekly working-now", "Sunday review", "Other",
)
KIND_WORDS = (  # (word in the title or stored kind, report_kind); first hit wins
	("working now", "Weekly working-now"), ("working-now", "Weekly working-now"), ("sunday", "Sunday review"),
	("competitor", "Competitor daily"), ("reference", "Reference intake"), ("ads read", "Ads read"), ("read", "Ads read"),
	("retro", "Retro"), ("study", "Study"), ("plan", "Plan"),
)  # fmt: skip
ALIASES = {
	"id": ("legacy_id", "id", "artifact_id", "url_id"),
	"title": ("title", "name"),
	"kind": ("report_kind", "kind", "type"),
	"date": ("report_date", "date", "updated", "created"),
	"summary": ("summary", "text", "description", "topic"),
	"url": ("url", "link"),
	"by": ("created_by", "by", "made_by"),
	"status": ("status",),
	"question": ("question", "title", "text"),
	"context": ("context", "why"),
	"options": ("options",),
	"picked": ("picked_idx", "picked"),
	"picked_label": ("picked_label", "pick_label"),
	"note": ("pick_note", "note"),
	"answered_at": ("answered_at", "picked_at", "ts", "updated"),
	"report": ("report", "report_legacy_id", "artifact", "page"),
	"raised_by": ("raised_by", "by"),
}


def _first(row: dict, name: str) -> Any:
	for key in ALIASES[name]:
		if row.get(key) not in (None, ""):
			return row[key]
	return None


def _text(v) -> str | None:
	s = "" if v is None else str(v).strip()
	return s or None


def _day(v) -> str | None:
	s = _text(v)
	return s[:10] if s else None


def _stamp(v) -> str | None:
	"""``2026-11-20T09:15:30.123Z`` to ``2026-11-20 09:15:30`` (Cairo wall time is not guessed: the stored UTC clock)."""
	s = _text(v)
	if not s:
		return None
	return s.replace("T", " ")[:19]


def report_kind(row: dict) -> str:
	stored = _text(_first(row, "kind"))
	if stored in KINDS:
		return stored
	hay = f"{_text(row.get('title')) or ''} {stored or ''}".lower()
	return next((k for w, k in KIND_WORDS if w in hay), "Other")


# ------------------------------------------------------------------ reports


def report_doc(row: dict, P: Problems) -> dict | None:
	legacy = _text(_first(row, "id"))
	title = _text(_first(row, "title"))
	day = _day(_first(row, "date"))
	if not (legacy and title):
		P.add("reports", legacy or "?", "report_incomplete", "a report needs an id and a title; skipped")
		return None
	if not day:
		P.add("reports", legacy, "report_date_missing", "no date on the page; skipped (report_date is required)")
		return None
	url = _text(_first(row, "url"))
	if url and not url.lower().startswith("https://"):
		P.add("reports", legacy, "report_url_not_https", f"{url!r} is not https; link left empty")
		url = None
	data = row.get("data") if row.get("data") is not None else row.get("data_json")
	return {
		"doctype": "Studio Report",
		"legacy_id": f"seed:{legacy}",
		"title": title,
		"report_kind": report_kind(row),
		"report_date": day,
		"summary": _text(_first(row, "summary")),
		"url": url,
		"created_by": _text(_first(row, "by")) or "claude",
		"data_json": data if isinstance(data, str) or data is None else json.dumps(data, ensure_ascii=False),
		"archived": 1 if (_text(row.get("status")) or "").lower() == "superseded" else 0,
	}


def refnote_docs(rows: Iterable[dict], P: Problems) -> list[dict]:
	"""The 4 ``refnote`` rows of the export as reports: three weekly summaries and ``winrates`` (data_json)."""
	out = []
	for r in rows:
		body = r.get("body")
		if isinstance(body, str):
			try:
				body = json.loads(body)
			except ValueError:
				P.add("refnote", r.get("id"), "refnote_not_json", "body is not JSON; skipped")
				continue
		body = body if isinstance(body, dict) else {}
		rid = _text(r.get("id")) or _text(body.get("id"))
		day = _day(body.get("created") or r.get("created"))
		title = _text(body.get("title")) or (rid or "")
		if not (rid and day):
			P.add("refnote", rid or "?", "refnote_incomplete", "no id or no date; skipped")
			continue
		winrates = body.get("winrates") if body.get("winrates") is not None else body.get("rows")
		out.append(
			{
				"doctype": "Studio Report",
				"legacy_id": f"refnote:{rid}",
				"title": title,
				"report_kind": "Weekly working-now" if winrates is None else "Other",
				"report_date": day,
				"summary": _text(body.get("text")),
				"url": None,
				"created_by": _text(body.get("by")) or "claude",
				"data_json": None if winrates is None else json.dumps(winrates, ensure_ascii=False),
				"archived": 0,
			}
		)
	return out


# ------------------------------------------------------------------ decisions

VIEWS = ("claude", "neon", "both")


def _option(o: Any) -> dict | None:
	if isinstance(o, str):
		o = {"label": o}
	if not isinstance(o, dict) or not _text(o.get("label")):
		return None
	view = (_text(o.get("raised_by_view") or o.get("view")) or "").lower()
	return {
		"_key": _text(o.get("key")),
		"label": _text(o["label"]),
		"pros": _text(o.get("pros")),
		"cons": _text(o.get("cons")),
		"main_risk": _text(o.get("main_risk") or o.get("risk")),
		"when_right": _text(o.get("when_right")),
		"recommended": 1 if o.get("recommended") else 0,
		"raised_by_view": view if view in VIEWS else None,
	}


def _picked_idx(row: dict, options: list[dict], P: Problems, legacy: str) -> int | None:
	"""1-based. The seed stores a key or a 0-based index; a label that matches an option is used first."""
	label = _text(_first(row, "picked_label"))
	if label:
		for i, o in enumerate(options, 1):
			if o["label"].strip().lower() == label.strip().lower():
				return i
	raw = _first(row, "picked")
	if raw is None:
		return None
	for i, o in enumerate(options, 1):  # the page's own option key (the seed stores the key of the pick)
		if o.get("_key") and o["_key"] == str(raw).strip():
			return i
	if str(raw).isdigit() and 1 <= int(raw) <= len(options):
		return int(raw)
	if len(str(raw)) == 1 and str(raw).isalpha() and 0 <= ord(str(raw).upper()) - 65 < len(options):
		return ord(str(raw).upper()) - 64  # a letter key: A is the first option
	P.add("decisions", legacy, "pick_not_mapped", f"stored pick {raw!r} matches no option; the answer is kept in the note")
	return None


def decision_doc(row: dict, P: Problems) -> dict | None:
	legacy = _text(row.get("legacy_id")) or _text(row.get("id"))
	question = _text(_first(row, "question"))
	context = _text(_first(row, "context"))
	if not question and legacy and context:
		# a page that stored a pick but no question text: its description is the only words it has (kept, and said)
		P.add("decisions", legacy, "question_from_context", "no question text on the page; its description is used as the question")
		question, context = context, None
	if not (legacy and question):
		P.add("decisions", legacy or "?", "decision_incomplete", "a decision needs an id and a question; skipped")
		return None
	options = [o for o in (_option(x) for x in row.get("options") or []) if o]
	idx = _picked_idx(row, options, P, legacy) if options else None
	note = _text(_first(row, "note"))
	if options and _first(row, "picked") is not None and idx is None:
		note = " ".join(x for x in (f"Stored pick: {_first(row, 'picked')}.", note) if x)
	answered = (_text(row.get("status")) or "").lower() == "answered" or _first(row, "picked") is not None or bool(_text(_first(row, "picked_label")))
	answer_text = None
	if not options:
		P.add("decisions", legacy, "decision_without_options", "no options on the page; kept as a text question, its answer (if any) is stored as text")
		if answered:
			answer_text = _text(_first(row, "picked_label")) or _text(_first(row, "picked"))
	elif not 2 <= len(options) <= 4:
		P.add("decisions", legacy, "option_count", f"{len(options)} options (a new decision has 2 to 4); kept as stored")
	rec_key = _text(row.get("recommended"))  # the page names the recommended option by its key
	if rec_key and not any(o["recommended"] for o in options):
		for o in options:
			if o["_key"] == rec_key:
				o["recommended"] = 1
				break
	rec = [i for i, o in enumerate(options) if o["recommended"]]
	for i in rec[1:]:
		options[i]["recommended"] = 0  # at most one recommended
	for o in options:
		o.pop("_key", None)
	return {
		"doctype": "Studio Decision",
		"legacy_id": f"seed:{legacy}",
		"dedupe_key": f"seed:{legacy}",
		"question": question,
		"context": context,
		"answer_kind": "Option" if options else "Text",
		"status": "Answered" if answered else "Open",
		"raised_by": _text(_first(row, "raised_by")) or "claude",
		"report": ref("Studio Report", f"seed:{_text(_first(row, 'report'))}") if _text(_first(row, "report")) else None,
		"options": options,
		"picked_idx": idx,
		"pick_note": note,
		"answer_text": answer_text,
		"answered_at": _stamp(_first(row, "answered_at")) if answered else None,
		"waiting_since": _stamp(row.get("waiting_since") or row.get("created") or _first(row, "answered_at")),
	}


# ------------------------------------------------------------------ the whole seed


def _load(seed_dir: str, name: str, P: Problems) -> list[dict]:
	path = os.path.join(seed_dir, name)
	if not os.path.exists(path):
		P.add(name, "-", "seed_file_missing", f"{name} is not in {seed_dir}")
		return []
	with open(path, encoding="utf-8") as fh:
		data = json.load(fh)
	rows = data if isinstance(data, list) else list((data or {}).get("items") or (data or {}).get("rows") or [])
	return [r for r in rows if isinstance(r, dict)]


def seed_docs(seed_dir: str | None, refnotes: Iterable[dict] = (), P: Problems | None = None) -> list[dict]:
	"""Reports (seed, then refnote) before decisions, so a decision's ``report`` link resolves."""
	P = P or Problems()
	reports: list[dict] = []
	decisions: list[dict] = []
	if seed_dir:
		reports += [d for d in (report_doc(r, P) for r in _load(seed_dir, "reports.json", P)) if d]
		decisions += [d for d in (decision_doc(r, P) for r in _load(seed_dir, "decisions.json", P)) if d]
	reports += refnote_docs(refnotes, P)
	seen: set[str] = set()
	out = []
	for d in reports + decisions:
		if d["legacy_id"] in seen:
			P.add(d["doctype"], d["legacy_id"], "duplicate_id", "the same id twice in the seed; the first one is kept")
			continue
		seen.add(d["legacy_id"])
		out.append(d)
	return out


def plan(docs: list[dict], existing: dict[str, set[str]] | None = None) -> dict:
	"""What a real run does with ``docs``, from the pure pre-flight alone (no database write).

	``existing``: ``{DocType: legacy ids already on the site}`` (empty = a fresh site). A kept document whose
	legacy id is on the site is ``update`` (the importer rewrites only what differs, so it may change nothing); the
	others are ``create``; a document the pre-flight leaves out is ``refuse`` with its reason. ``notes`` counts what is
	kept but unusual, so a dry run shows it before the real one.
	"""
	from jarz_social.migrate import preflight

	existing = existing or {}  # "update" below means "exists": the importer rewrites it only when it differs
	pf = preflight.run(docs, None)
	per: dict[str, dict[str, int]] = {}
	for d in pf.kept:
		row = per.setdefault(d["doctype"], {"create": 0, "update": 0, "refuse": 0})
		row["update" if str(d["legacy_id"]) in existing.get(d["doctype"], ()) else "create"] += 1
	for r in pf.rejected:
		per.setdefault(r["doctype"], {"create": 0, "update": 0, "refuse": 0})["refuse"] += 1
	decisions = [d for d in pf.kept if d["doctype"] == "Studio Decision"]
	notes = {
		"decisions_without_options": sum(1 for d in decisions if not d.get("options")),
		"decisions_with_one_option": sum(1 for d in decisions if len(d.get("options") or []) == 1),
		"decisions_over_4_options": sum(1 for d in decisions if len(d.get("options") or []) > 4),
		"open_text_questions": sum(1 for d in decisions if d.get("answer_kind") == "Text" and d["status"] == "Open"),
	}
	return {"per_doctype": per, "refused": pf.rejected, "notes": notes, "kept": pf.kept}


def against_executed(predicted: dict, executed: dict) -> dict:
	"""Per DocType: what was predicted (``create``; ``exists`` = the rows already on the site) next to what the run did
	(``create``; ``exists`` = updated + skipped; ``rewritten`` = the ones it really changed) and whether the two agree. A
	second run that agrees says ``rewritten`` 0."""
	out = {}
	for dt, p in predicted.items():
		e = executed.get(dt) or {}
		made, rewritten, left = e.get("created", 0), e.get("updated", 0), e.get("skipped", 0)
		out[dt] = {
			"predicted": {"create": p["create"], "exists": p["update"], "refuse": p["refuse"]},
			"executed": {"create": made, "exists": rewritten + left, "rewritten": rewritten, "failed": e.get("failed", 0)},
			"agree": (p["create"], p["update"]) == (made, rewritten + left),
		}
	return out


def _existing(docs: list[dict]) -> dict[str, set[str]]:
	import frappe

	out: dict[str, set[str]] = {}
	for dt in sorted({d["doctype"] for d in docs}):
		out[dt] = {str(r["legacy_id"]) for r in frappe.get_all(dt, filters={"legacy_id": ["is", "set"]}, fields=["legacy_id"], limit_page_length=0)}
	return out


def run(seed_dir: str | None = None, export_dir: str | None = None, dry_run: bool = True, force_live: bool = False) -> dict:
	"""Write the seed reports and decisions (and the export's ``refnote`` rows when ``export_dir`` is given).

	Everything goes through the pre-flight first: a row it refuses is listed (``refused``, with the reason) and never
	inserted, so no exception is needed to find bad data. ``predicted`` is what the real run does (create / update /
	refuse per DocType, from the pure pre-flight and the legacy ids on the site); a dry run also executes the writes
	and rolls them back, and its ``per_doctype`` must agree with ``predicted``. Re-running after a partial run
	updates the rows that exist (by ``legacy_id``) and adds the missing ones.
	"""
	from jarz_social.migrate import import_sqlite
	from jarz_social.migrate.source import Export

	P = Problems()
	refnotes = Export(export_dir).rows("refnote") if export_dir else []
	docs = seed_docs(seed_dir, refnotes, P)
	pl = plan(docs, _existing(docs))
	out = import_sqlite.apply_docs(pl["kept"], dry_run=dry_run, force_live=force_live)
	out["problems"] = P.items
	out["predicted"] = {"per_doctype": pl["per_doctype"], "notes": pl["notes"], "against_executed": against_executed(pl["per_doctype"], out["per_doctype"])}
	out["refused"] = pl["refused"]
	return out
