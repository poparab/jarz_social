"""Flavours, claims, rules (with dated values) and moments (3.2 to 3.5)."""

from __future__ import annotations

import json
import os
from typing import Any

from jarz_social.migrate.common import (
	Problems, Ref, blank, cint, date_of, jdump, jload, nn, num, owner_split, ref, stamps, text, time_of, dedupe,
)  # fmt: skip
from jarz_social.migrate.source import Export

# Rule keys of the old veto / timer approval mode: not carried (DATA_MODEL 3.3 and 14). ``veto_revert_pct`` is the
# fifth key of the same family and is dropped with them (DATA_MODEL names four; see the report).
VETO_KEYS = frozenset({"approval_mode", "veto_hours", "veto_keep_pct", "veto_morning_hour", "veto_revert_pct"})

_REGISTRY_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "rule_registry.json")


def load_registry() -> dict[str, dict]:
	try:
		with open(_REGISTRY_PATH, encoding="utf-8") as fh:
			return json.load(fh)
	except (OSError, ValueError):
		return {}


# ------------------------------------------------------------------ flavours


def _keywords(name: str) -> str:
	words = [name]
	for tail in (" Cheesecake", " Cake"):
		if name.endswith(tail) and name[: -len(tail)].strip():
			words.append(name[: -len(tail)].strip())
	return "\n".join(dedupe(words))


def flavours(src: Export, ctx=None) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs = []
	for r in src.rows("flavour"):
		fid = text(r.get("id"))
		if not fid:
			P.add("flavour", None, "flavour_no_id", "a flavour row has no id; skipped")
			continue
		status = text(r.get("status")) or "live"
		if status not in ("live", "paused", "seasonal", "coming"):
			P.add("flavour", fid, "flavour_status_unknown", f"status {status!r} is not one of the four; imported as paused")
			status = "paused"
		d = {
			"doctype": "Studio Flavour",
			"legacy_id": fid,
			"flavour_id": fid,
			"flavour_name": text(r.get("name")) or fid,
			"status": status,
			"available_from": date_of(r.get("available_from")),
			"available_to": date_of(r.get("available_to")),
			"name_keywords": _keywords(text(r.get("name")) or fid),
			"note": nn(text(r.get("note"))),
			"sort_order": cint(r.get("ord")),
			"archived": 1 if cint(r.get("archived")) else 0,
		}
		d.update(stamps(r))
		docs.append(d)
	return docs, P.items


# ------------------------------------------------------------------ claims


def claims(src: Export, ctx=None) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs = []
	for r in src.rows("st_claim"):
		cid = text(r.get("id"))
		if not cid:
			P.add("st_claim", None, "claim_no_id", "a claim row has no id; skipped")
			continue
		status = text(r.get("status"))
		if status not in ("APPROVED", "HOLD", "RETIRED"):
			P.add("st_claim", cid, "claim_status_unknown", f"status {status!r}; imported as HOLD (the safe side)")
			status = "HOLD"
		kws = jload(r.get("keywords"), [])
		docs.append(
			{
				"doctype": "Studio Claim",
				"legacy_id": cid,
				"claim_id": cid,
				"text_en": text(r.get("text_en")) or cid,
				"text_ar": nn(text(r.get("text_ar"))),
				"status": status,
				"keywords_json": jdump(kws if isinstance(kws, list) else []),
			}
		)
	return docs, P.items


# ------------------------------------------------------------------ rules


def rules(src: Export, ctx=None) -> tuple[list[dict], list[dict]]:
	P = Problems()
	registry = load_registry()
	by_key: dict[str, list[dict]] = {}
	for r in src.rows("rule"):
		k = text(r.get("key"))
		if not k:
			P.add("rule", r.get("id"), "rule_no_key", "a rule row has no key; skipped")
			continue
		if k in VETO_KEYS:
			continue  # not carried (veto mode)
		by_key.setdefault(k, []).append(r)
	docs = []
	for k, rows in by_key.items():
		rows = sorted(rows, key=lambda r: cint(r.get("id")))
		values, seen = [], {}
		for r in rows:
			v = num(r.get("value"))
			vf = date_of(r.get("valid_from"))
			if v is None or not vf:
				P.add("rule", r.get("id"), "rule_value_bad", f"{k}: value {r.get('value')!r} / valid_from {r.get('valid_from')!r} unusable; skipped")
				continue
			archived = 1 if cint(r.get("archived")) else 0
			row = {"legacy_id": str(r.get("id")), "valid_from": vf, "value": v, "note": nn(text(r.get("note"))), "archived": archived}
			if not archived and vf in seen:
				seen[vf]["archived"] = 1  # two live rows on one date: the later id wins
				P.add("rule", r.get("id"), "rule_duplicate_date",
				      f"{k} has two live values from {vf}; row {seen[vf]['legacy_id']} is archived, the later one stays")  # fmt: skip
			if not archived:
				seen[vf] = row
			values.append(row)
		reg = registry.get(k)
		live = [x for x in values if not x["archived"]]
		if reg:
			default, unit, meaning, source = reg.get("default"), reg.get("unit"), reg.get("meaning"), reg.get("source")
		else:
			P.add("rule", k, "rule_not_in_registry", "key is not in the rules registry; imported with the key as its meaning")
			default = live[-1]["value"] if live else (values[-1]["value"] if values else 0)
			unit = source = None
			meaning = next((x["note"] for x in values if x["note"]), None) or k
		doc = {
			"doctype": "Studio Rule",
			"legacy_id": k,
			"rule_key": k,
			"unit": nn(unit),
			"meaning": meaning or k,
			"default_value": float(default if default is not None else 0),
			"source": nn(source),
			"dated_values": values,
		}
		doc.update(stamps(rows[0], "created", "updated"))
		last = max((cairo for cairo in (stamps(r).get("modified") for r in rows) if cairo), default=None)
		if last:
			doc["modified"] = last
		docs.append(doc)
	return docs, P.items


# ------------------------------------------------------------------ moments


def moments(src: Export, ctx=None) -> tuple[list[dict], list[dict]]:
	P = Problems()
	people = {r["k"] for r in src.rows("people")}
	flavours_ = {r["id"] for r in src.rows("flavour")}
	rows = {r["id"]: r for r in src.rows("st_moment")}
	launches = {r["moment_id"]: r for r in src.rows("st_launch")}
	eff: dict[str, str | None] = {}

	def effective(mid: str, depth: int = 0) -> str | None:
		if mid in eff:
			return eff[mid]
		r = rows.get(mid)
		if r is None or depth > 10:
			return None
		own = date_of(r.get("date"))
		pid, off = r.get("parent_id"), r.get("offset_days")
		val = own
		if pid in rows and off is not None:
			p = effective(pid, depth + 1)
			if p:
				from datetime import date, timedelta

				val = (date.fromisoformat(p) + timedelta(days=cint(off))).isoformat()
		eff[mid] = val
		return val

	docs = []
	for mid, r in rows.items():
		assignee, _team, problem = owner_split(r.get("owner"), None, people)
		if problem:
			P.add("st_moment", mid, "owner_unknown", problem)
		fid = text(r.get("flavour_id"))
		if fid and fid not in flavours_:
			P.add("st_moment", mid, "flavour_missing", f"flavour {fid} does not exist; link left empty")
			fid = ""
		pid = text(r.get("parent_id"))
		if pid and pid not in rows:
			P.add("st_moment", mid, "parent_missing", f"parent moment {pid} does not exist; link left empty")
			pid = ""
		kind = text(r.get("kind"))
		d: dict[str, Any] = {
			"doctype": "Studio Moment",
			"legacy_id": mid,
			"kind": kind,
			"title": text(r.get("title")) or mid,
			"date": date_of(r.get("date")),
			"end_date": date_of(r.get("end_date")),
			"parent_moment": ref("Studio Moment", pid),
			"offset_days": None if r.get("offset_days") is None else cint(r.get("offset_days")),
			"effective_date": effective(mid),
			"flavour": ref("Studio Flavour", fid),
			"assignee": assignee,
			"note": nn(text(r.get("note"))),
			"meta_json": nn(text(r.get("meta")) if text(r.get("meta")) not in ("", "{}") else None),
			"archived": 1 if cint(r.get("archived")) else 0,
		}
		lc = launches.get(mid)
		if kind == "launch":
			if not fid:
				P.add("st_moment", mid, "launch_no_flavour", "a launch needs a flavour")
			if lc is None:
				P.add("st_moment", mid, "launch_no_state", "no st_launch row; launch stage teasing and label old assumed")
			lc = lc or {}
			lines = jload(lc.get("approved_lines"), [])
			d.update(
				{
					"reveal_time": time_of(lc.get("reveal_time")),
					"launch_stage": text(lc.get("stage")) or "teasing",
					"label": text(lc.get("label")) or "old",
					"name_rule": 1 if cint(lc.get("name_rule"), 1) else 0,
					"approved_lines": [{"line": text(x)} for x in (lines if isinstance(lines, list) else []) if text(x)],
				}
			)
		elif lc is not None:
			P.add("st_launch", mid, "launch_state_on_non_launch", f"moment kind is {kind}, not launch; launch fields dropped")
		d.update(stamps(r))
		docs.append(d)
	for mid in launches:
		if mid not in rows:
			P.add("st_launch", mid, "launch_moment_missing", "st_launch row has no moment; dropped")
	return docs, P.items
