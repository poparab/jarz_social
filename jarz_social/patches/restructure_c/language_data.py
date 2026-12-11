"""Restructure C, drop 3: language data (RESTRUCTURE_C_SPEC 4.4 steps A and B).

* Step A, versions: fill ``Studio Version.langs`` from the file rows; give ``variant_group`` and ``lang`` to the pairs of
  versions that are exactly one creative in Arabic and in English (same piece, same legacy group or same title once the
  language marker is taken off, one marked Arabic and one English, created within 10 minutes). Anything else that looks
  like a pair goes to the report "pairs to confirm".
* Step B, post captions: split the stacked ``caption`` into ``caption_ar`` and ``caption_en`` with
  ``language.split_caption`` (accepted only when re-joining gives the original back exactly), fill ``lang``, and copy the
  original into ``caption_legacy`` first. A caption that does not split cleanly stays as it is and is reported under
  "needs a human split".

Nothing is deleted. Only fields that are empty are filled (``langs``, ``variant_group``, ``lang``, the caption parts and
``caption_legacy``); ``caption`` is never written. Writes use ``db.set_value`` without touching ``modified``, so no
controller runs and no post changes state or hash. Safe to run again: filled rows are skipped.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import frappe

from jarz_social.services.studio import language

PAIR_WINDOW = timedelta(minutes=10)
SAMPLE = 30

_AR_WORDS = r"AR|Arabic|Arab|عربي|عربى|العربية|بالعربي|بالعربى"
_EN_WORDS = r"EN|ENG|English|انجليزي|إنجليزي|انجليزى|إنجليزى|الانجليزية|الإنجليزية|بالانجليزي|بالإنجليزي"
_MARK = re.compile(rf"(?<![A-Za-z؀-ۿ])({_AR_WORDS}|{_EN_WORDS})(?![A-Za-z؀-ۿ])", re.IGNORECASE)
_AR_SET = {w.lower() for w in _AR_WORDS.split("|")}


def marker_lang(text) -> str | None:
	"""``ar`` or ``en`` when the text carries exactly one language marker, else None."""
	found = {("ar" if m.group(1).lower() in _AR_SET else "en") for m in _MARK.finditer(str(text or ""))}
	return found.pop() if len(found) == 1 else None


def base_key(text) -> str:
	"""A title or legacy group with the language marker and its brackets taken off, for exact comparison."""
	t = _MARK.sub(" ", str(text or ""))
	t = re.sub(r"[\(\)\[\]\-_/|:,.]+", " ", t)
	return " ".join(t.lower().split())


def _dt(v):
	if isinstance(v, datetime):
		return v
	try:
		return datetime.fromisoformat(str(v).replace("T", " ")[:26])
	except ValueError:
		return None


class Budget:
	"""The most records one run may change (the job's ``batch`` param). ``None`` means no limit. A record that does not fit
	is counted as deferred and picked up by the next run, because filled rows are skipped."""

	def __init__(self, limit=None):
		self.left = None if limit is None else int(limit)
		self.deferred = 0

	def take(self, n: int = 1) -> bool:
		if self.left is None:
			return True
		if self.left >= n:
			self.left -= n
			return True
		self.deferred += n
		return False


def _default_report_path(kind: str) -> str:
	folder = Path(frappe.get_site_path("private", "files"))
	folder.mkdir(parents=True, exist_ok=True)
	return str(folder / f"restructure_c_{kind}_{datetime.now():%Y%m%d_%H%M%S}.json")


# ------------------------------------------------------------------ step A


def step_a_versions(dry_run: bool = True, budget: Budget | None = None, items: list | None = None) -> dict:
	budget = budget or Budget()
	items = [] if items is None else items
	versions = frappe.get_all(
		"Studio Version",
		fields=["name", "piece", "version_no", "title", "legacy_group", "creation", "langs", "lang", "variant_group"],
		limit_page_length=0,
	)
	rows = frappe.get_all(
		"Studio Version Media", filters={"parenttype": "Studio Version"}, fields=["parent", "lang"], parent_doctype="Studio Version", limit_page_length=0
	)
	by_parent: dict[str, list] = defaultdict(list)
	for r in rows:
		by_parent[r["parent"]].append(r.get("lang"))
	out = {
		"versions": len(versions), "langs_to_fill": 0, "langs_already_set": 0, "langs_differ": [],
		"langs_blank_no_language": 0, "groups": [], "pairs_to_confirm": [], "samples": [],
	}
	for v in versions:
		derived = language.langs_of(by_parent.get(v["name"], []))
		if not derived:
			out["langs_blank_no_language"] += 1
		elif not v.get("langs"):
			if not budget.take():
				continue
			out["langs_to_fill"] += 1
			items.append({"id": v["name"], "step": "A", "set": "langs", "to": derived})
			if len(out["samples"]) < SAMPLE:
				out["samples"].append({"version": v["name"], "langs": derived})
			if not dry_run:
				frappe.db.set_value("Studio Version", v["name"], "langs", derived, update_modified=False)
		elif v["langs"] != derived:
			out["langs_differ"].append({"version": v["name"], "stored": v["langs"], "from_files": derived})
		else:
			out["langs_already_set"] += 1

	buckets: dict[tuple, list] = defaultdict(list)
	for v in versions:
		if v.get("variant_group"):
			continue
		key = ("g", v["piece"], base_key(v["legacy_group"])) if (v.get("legacy_group") or "").strip() else ("t", v["piece"], base_key(v["title"]))
		if not key[2]:
			continue
		v = dict(v)
		v["marker"] = marker_lang(v.get("title")) or marker_lang(v.get("legacy_group"))
		buckets[key].append(v)
	for key, members in buckets.items():
		if len(members) < 2 or not any(m["marker"] for m in members):
			continue
		langs = sorted(m["marker"] or "" for m in members)
		times = [t for t in (_dt(m["creation"]) for m in members) if t]
		reason = None
		if langs != ["ar", "en"]:
			reason = "not exactly one Arabic and one English version"
		elif len(times) != 2 or max(times) - min(times) > PAIR_WINDOW:
			reason = "created more than 10 minutes apart"
		else:
			for m in members:
				media_lang = language.langs_of(by_parent.get(m["name"], []))
				if media_lang and media_lang != m["marker"]:
					reason = f"{m['name']} is marked {m['marker']} but its files are {media_lang}"
		if reason:
			out["pairs_to_confirm"].append({"piece": key[1], "versions": [m["name"] for m in members], "reason": reason})
			continue
		if not budget.take(len(members)):
			continue
		group = f"{key[1]}-g{min(int(m['version_no'] or 0) for m in members)}"
		items.extend({"id": m["name"], "step": "A", "set": "variant_group", "to": group} for m in members)
		out["groups"].append({"variant_group": group, "versions": {m["name"]: m["marker"] for m in members}})
		if not dry_run:
			for m in members:
				frappe.db.set_value("Studio Version", m["name"], {"variant_group": group, "lang": m["lang"] or m["marker"]}, update_modified=False)
	out["deferred"] = budget.deferred
	out["groups_count"] = len(out["groups"])
	out["pairs_to_confirm_count"] = len(out["pairs_to_confirm"])
	return out


# ------------------------------------------------------------------ step B


def step_b_captions(dry_run: bool = True, budget: Budget | None = None, items: list | None = None) -> dict:
	budget = budget or Budget()
	items = [] if items is None else items
	posts = frappe.get_all(
		"Social Post",
		fields=["name", "caption", "lang", "caption_ar", "caption_en", "caption_legacy", "studio_channel"],
		limit_page_length=0,
	)
	out = {
		"posts": len(posts), "no_caption": 0, "already_done": 0, "split": 0, "single_ar": 0, "single_en": 0,
		"needs_human": [], "samples": [],
	}
	for p in posts:
		cap = p.get("caption")
		if not (cap or "").strip():
			out["no_caption"] += 1
			continue
		if any((p.get(k) or "").strip() for k in ("caption_ar", "caption_en", "caption_legacy")):
			out["already_done"] += 1
			continue
		s = language.split_caption(cap)
		if s["status"] == "needs_human":
			out["needs_human"].append({"post": p["name"], "reason": s["reason"], "start": cap[:120]})
			continue
		if not budget.take():
			continue
		out[s["status"]] += 1
		items.append({"id": p["name"], "step": "B", "status": s["status"], "lang": s["lang"]})
		if len(out["samples"]) < SAMPLE:
			out["samples"].append({"post": p["name"], "status": s["status"], "lang": s["lang"], "ar": s["ar"][:80], "en": s["en"][:80]})
		if not dry_run:
			# the original goes into caption_legacy in the same write as the parts; ``caption`` itself is never written
			frappe.db.set_value(
				"Social Post", p["name"],
				{"caption_legacy": cap, "caption_ar": s["ar"] or None, "caption_en": s["en"] or None, "lang": s["lang"]},
				update_modified=False,
			)
	out["deferred"] = budget.deferred
	out["needs_human_count"] = len(out["needs_human"])
	done = out["split"] + out["single_ar"] + out["single_en"]
	out["clean_share"] = round(done / max(1, done + out["needs_human_count"]), 3)
	return out


# ------------------------------------------------------------------ entry point


def run_language(dry_run: bool = True, report_path: str | None = None, steps: str = "AB") -> str:
	"""Run steps A and B. ``dry_run`` (the default) writes nothing but the report. Returns the report file path."""
	dry_run = dry_run not in (False, 0, "0", "False", "false", "no")
	report = {"mode": "dry_run" if dry_run else "applied", "at": datetime.now().isoformat(timespec="seconds"), "steps": {}}
	if "A" in steps:
		report["steps"]["A_versions"] = step_a_versions(dry_run)
	if "B" in steps:
		report["steps"]["B_captions"] = step_b_captions(dry_run)
	if not dry_run:
		frappe.db.commit()
	path = report_path or _default_report_path("language")
	Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
	return path


# ------------------------------------------------------------------ the registered data job


JOB_LIST_CAP = 50  # rows of each "to confirm" / "needs a human" list a job run carries (the report file holds them all)


def run_job(dry_run: bool = True, step_a: bool = True, step_b: bool = True, batch: int = 400) -> dict:
	"""The data job ``restructure_c_language`` (services/studio/data_jobs.py): steps A and B as params, at most ``batch``
	records per run (run again for the rest: filled rows are skipped). Returns the job shape: ``counts`` (numbers plus
	the samples and the two lists a person confirms), ``items`` (the records changed or, on a preview, to change) and the
	report file with the full lists. Never commits: the endpoint owns the transaction."""
	budget, items = Budget(batch), []
	report = {"mode": "dry_run" if dry_run else "applied", "at": datetime.now().isoformat(timespec="seconds"), "steps": {}}
	counts: dict = {}
	if step_a:
		a = step_a_versions(dry_run, budget, items)
		report["steps"]["A_versions"] = a
		counts["A_versions"] = {
			"versions": a["versions"], "langs_to_fill": a["langs_to_fill"], "langs_already_set": a["langs_already_set"],
			"langs_blank_no_language": a["langs_blank_no_language"], "langs_differ": len(a["langs_differ"]),
			"groups": a["groups_count"], "pairs_to_confirm": a["pairs_to_confirm_count"], "deferred": a["deferred"],
			"samples": a["samples"][:10], "group_samples": a["groups"][:10],
			"pairs_to_confirm_list": a["pairs_to_confirm"][:JOB_LIST_CAP],
		}
	if step_b:
		b = step_b_captions(dry_run, budget, items)
		report["steps"]["B_captions"] = b
		counts["B_captions"] = {
			"posts": b["posts"], "no_caption": b["no_caption"], "already_done": b["already_done"], "split": b["split"],
			"single_ar": b["single_ar"], "single_en": b["single_en"], "needs_human": b["needs_human_count"],
			"clean_share": b["clean_share"], "deferred": b["deferred"], "samples": b["samples"][:10],
			"needs_a_human_split_list": b["needs_human"][:JOB_LIST_CAP],
		}
	counts["batch"] = batch
	counts["more_to_run"] = budget.deferred > 0
	path = _default_report_path("language")
	Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
	return {"counts": counts, "items": items, "report_file": path}
