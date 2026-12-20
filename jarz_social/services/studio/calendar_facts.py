"""Loads the facts ``calendar_checks.run_checks`` reads, from the site (DATA_MODEL 11).

``load_check_facts(days, override=...)`` reads the posts of the window, their pieces, readings, the flavours,
launch moments, claims and catalogue prices, and builds the plain ``facts`` dict. ``override`` is how a write
is checked before it is made: ``{post name: row dict}`` replaces or adds that post for this read, ``{name:
None}`` removes it, so "what would this write add" is ``new_problems(run(before), run(after))`` with nothing
written and nothing to roll back.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta

import frappe

from jarz_social.services.studio import calendar_checks as checks
from jarz_social.services.studio import flavours as flavour_service
from jarz_social.services.studio import load
from jarz_social.services.studio import catalog
from jarz_social.services.studio.load import get_all
from jarz_social.services.studio.rules import get_many
from jarz_social.services.studio.lookups import bulk, child_rows
from jarz_social.services.studio.timefmt import hhmm
from jarz_social.services.studio.wire import post as post_wire

LIVE_STATUSES = ("Draft", "Checked", "Scheduled", "Publishing", "Published", "Failed")
POST_COLS = [*post_wire.POST_FIELDS, "moment", "moment_offset_days"]
PIECE_COLS = [
	"name", "title", "title_ar", "format", "use", "series", "launch", "stage", "parked", "archived", "current_version",
	"own_text", "script_opening", "script_screen_ar", "script_screen_en", "ad_copy", "no_flavour",
]  # fmt: skip
MOMENT_COLS = [
	"name", "kind", "title", "parent_moment", "effective_date", "date", "flavour", "reveal_time", "launch_stage",
	"label", "name_rule", "archived",
]  # fmt: skip
BACK_MARGIN_DAYS = 90  # posts older than this before the window are not read (moment-derived dates are near their slot)


# ------------------------------------------------------------------ small helpers


def iso_day(v) -> str:
	if isinstance(v, datetime):
		return v.date().isoformat()
	if isinstance(v, date):
		return v.isoformat()
	return str(v or "")[:10]


def iso_time(v) -> str:
	if isinstance(v, datetime):
		return v.strftime("%H:%M")
	return hhmm(v) or ""


def _json_list(raw) -> list:
	try:
		data = json.loads(raw) if isinstance(raw, str) else raw
	except ValueError:
		return []
	return data if isinstance(data, list) else []


def flavour_keywords(f: dict) -> list[str]:
	"""Words that name a flavour in copy (Arabic included): ``name_keywords`` (one per line or comma), else the
	name and the name without Cheesecake / Cake / Cups / Jar (old ``flavour_kws``)."""
	given = [k.strip() for k in re.split(r"[\n,;]", f.get("name_keywords") or "") if k.strip()]
	if given:
		return given
	n = (f.get("flavour_name") or f.get("name") or "").lower()
	short = re.sub(r"\b(cheesecake|cake|cups|jar)\b", "", n).strip()
	return [x for x in dict.fromkeys([n, short]) if len(x) >= 4]


def rules_for_checks() -> dict:
	return get_many(checks.RULE_KEYS)


# ------------------------------------------------------------------ the pieces of the facts


def _moments() -> tuple[dict, list[dict]]:
	"""(all moments by name, launch dicts)."""
	rows = {r["name"]: r for r in get_all("Studio Moment", fields=MOMENT_COLS)}
	flavours = bulk("Studio Flavour", [r.get("flavour") for r in rows.values()], ["flavour_name"])
	launches = []
	for r in rows.values():
		if r.get("kind") != "launch":
			continue
		stage = r.get("launch_stage") or "teasing"
		launches.append(
			{
				"id": r["name"],
				"date": iso_day(r.get("effective_date") or r.get("date")),
				"reveal_time": iso_time(r.get("reveal_time")),
				"stage": stage,
				"label": r.get("label") or "old",
				"name_rule": True if r.get("name_rule") in (None, "") else bool(r.get("name_rule")),
				"flavour_id": r.get("flavour"),
				"flavour": (flavours.get(r.get("flavour")) or {}).get("flavour_name") or r.get("flavour") or "",
				"title": r.get("title"),
				"archived": 1 if r.get("archived") else 0,
			}
		)
	return rows, launches


def launch_root(moments: dict, name) -> str | None:
	"""The launch a moment belongs to (itself, or the launch it hangs from), by name."""
	seen = set()
	m = moments.get(name) if name else None
	while m and m.get("kind") != "launch" and m.get("parent_moment") and m["name"] not in seen:
		seen.add(m["name"])
		m = moments.get(m["parent_moment"])
	return m["name"] if m and m.get("kind") == "launch" else None


def post_day(row, moments: dict) -> str:
	"""The date of a post: its moment's date plus the offset when pinned, else the slot's own date."""
	m = moments.get(row.get("moment")) if row.get("moment") else None
	if m and row.get("moment_offset_days") not in (None, "") and (m.get("effective_date") or m.get("date")):
		return (
			datetime.strptime(iso_day(m.get("effective_date") or m.get("date")), "%Y-%m-%d")
			+ timedelta(days=int(row["moment_offset_days"]))
		).strftime("%Y-%m-%d")
	return iso_day(row.get("slot_time"))


def _readings(version_names, asset_names) -> dict[str, list[dict]]:
	"""``{version name: [reading dicts]}``: the reading of the version and of each story frame it carries."""
	rows = []
	if version_names:
		rows += get_all(
			"Studio Creative Reading", filters={"version": ["in", sorted(version_names)]},
			fields=["name", "version", "asset", "text_ar", "text_en", "prices_json", "claims_json", "date_words_json", "date_ref", "label", "tease"],
		)  # fmt: skip
	if asset_names:
		rows += get_all(
			"Studio Creative Reading", filters={"asset": ["in", sorted(asset_names)]},
			fields=["name", "version", "asset", "text_ar", "text_en", "prices_json", "claims_json", "date_words_json", "date_ref", "label", "tease"],
		)  # fmt: skip
	if not rows:
		return {}
	refs = frappe.get_all(
		"Studio Flavour Ref",
		filters={"parent": ["in", [r["name"] for r in rows]], "parenttype": "Studio Creative Reading"},
		fields=["parent", "parentfield", "flavour"],
		parent_doctype="Studio Creative Reading",
		limit_page_length=0,
	)
	named: dict[str, list] = {}
	shown: dict[str, list] = {}
	for r in refs:
		(named if r.get("parentfield") == "flavours_named" else shown).setdefault(r["parent"], []).append(r["flavour"])
	out: dict[str, list] = {}
	for r in rows:
		reading = {
			"media": r["name"],
			"asset": r.get("asset"),
			"text_ar": r.get("text_ar") or "",
			"text_en": r.get("text_en") or "",
			"flavours_named": named.get(r["name"], []),
			"flavours_shown": shown.get(r["name"], []),
			"prices": [p for p in _json_list(r.get("prices_json")) if not isinstance(p, bool)],
			"claims": [str(c) for c in _json_list(r.get("claims_json"))],
			"date_words": [str(w) for w in _json_list(r.get("date_words_json"))],
			"date_ref": iso_day(r.get("date_ref")),
			"label": r.get("label") or "",
			"tease": bool(r.get("tease")),
		}
		out.setdefault(r.get("version") or f"asset:{r.get('asset')}", []).append(reading)
	return out


def _apply_override(rows: list[dict], override: dict | None) -> list[dict]:
	if not override:
		return rows
	by_name = {r["name"]: r for r in rows}
	for name, row in override.items():
		if row is None:
			by_name.pop(name, None)
		else:
			by_name[name] = {**by_name.get(name, {}), **row, "name": name}
	return list(by_name.values())


# ------------------------------------------------------------------ the facts


def load_check_facts(days: int = 60, override: dict | None = None, on: date | None = None) -> dict:
	"""The facts for ``calendar_checks.run_checks``. See the module docstring for ``override``."""
	today = on or load.cairo_now().date()
	rules = rules_for_checks()
	back = int(rules["check_back_days"])
	d0, d1 = today - timedelta(days=back), today + timedelta(days=int(days))
	moments, launches = _moments()

	cols = POST_COLS
	rows = get_all(
		"Social Post",
		filters=[
			["studio_channel", "is", "set"],
			["status", "!=", "Cancelled"],
			["slot_time", ">=", (d0 - timedelta(days=BACK_MARGIN_DAYS)).isoformat()],
		],
		fields=cols,
	)
	# a piece In review or later is on the calendar however old its posts are (R9 looks at every post of it)
	review_pieces = get_all(
		"Studio Piece",
		filters=[["archived", "!=", 1], ["stage", "in", list(checks.REVIEW_STAGES)]],
		fields=["name", "title", "stage", "parked", "archived", "campaign"],
	)
	review_names = [p["name"] for p in review_pieces if not p.get("parked")]
	if review_names:
		have = {r["name"] for r in rows}
		rows += [
			r
			for r in get_all(
				"Social Post",
				filters=[["studio_piece", "in", review_names], ["studio_channel", "is", "set"], ["status", "in", list(LIVE_STATUSES)]],
				fields=cols,
			)
			if r["name"] not in have
		]
	rows = _apply_override(rows, override)
	rows = [r for r in rows if r.get("status") != "Cancelled"]

	piece_names = [r.get("studio_piece") for r in rows]
	pieces = bulk("Studio Piece", piece_names, PIECE_COLS)
	piece_flavours = child_rows("Studio Piece Flavour", "Studio Piece", list(pieces), ["flavour"])
	script = child_rows("Studio Script Line", "Studio Piece", list(pieces), ["lang", "line"])
	vnames = {r.get("studio_version") or (pieces.get(r.get("studio_piece")) or {}).get("current_version") for r in rows}
	vnames.discard(None)
	versions = bulk("Studio Version", vnames, ["name", "title", "kind"])
	frames = child_rows("Studio Version Frame", "Studio Version", list(versions), ["asset"])
	assets = {f["asset"] for fs in frames.values() for f in fs if f.get("asset")}
	readings = _readings(set(versions), assets)

	flav_rows = get_all(
		"Studio Flavour", filters=[["archived", "!=", 1]],
		fields=["name", "flavour_name", "status", "available_from", "available_to", "item_code", "name_keywords"],
	)  # fmt: skip
	flavours = {
		f["name"]: {
			"name": f.get("flavour_name") or f["name"],
			"status": f.get("status"),
			"available_from": iso_day(f.get("available_from")),
			"keywords": flavour_keywords(f),
		}
		for f in flav_rows
	}
	claims = []
	for c in get_all("Studio Claim", filters=[["status", "in", ["HOLD", "RETIRED"]]], fields=["name", "claim_id", "status", "text_en", "keywords_json"]):
		claims.append(
			{"id": c.get("claim_id") or c["name"], "status": c["status"], "label": c.get("text_en") or c["name"], "keywords": [str(k) for k in _json_list(c.get("keywords_json"))]}
		)  # fmt: skip

	items = []
	by_piece_dated: dict[str, bool] = {}
	for r in rows:
		piece = pieces.get(r.get("studio_piece")) or {}
		if r.get("studio_piece") and r.get("studio_channel") and r.get("slot_time") and r.get("status") in LIVE_STATUSES:
			by_piece_dated[r["studio_piece"]] = True
		day = post_day(r, moments)
		if not day or not r.get("studio_channel"):
			continue
		channel = r["studio_channel"]
		story = channel == "Story"
		vname = r.get("studio_version") or piece.get("current_version")
		ver = versions.get(vname) or {}
		shows = list(readings.get(vname, []))
		for f in frames.get(vname, []):
			shows += readings.get(f"asset:{f.get('asset')}", [])
		title = r.get("title") or piece.get("title") or r["name"]
		tease = (
			bool(piece and ((piece.get("series") or "").lower() == "tease" or "tease" in (piece.get("name") or "").lower() or "tease" in (piece.get("title") or "").lower()))
			or "tease" in (r.get("title") or "").lower()
		)  # fmt: skip
		root = launch_root(moments, r.get("moment")) or launch_root(moments, piece.get("launch"))
		root_flavour = (moments.get(root) or {}).get("flavour") if root else None
		own_words = [
			piece.get("script_opening"), piece.get("script_screen_ar"), piece.get("script_screen_en"), piece.get("own_text"), piece.get("ad_copy"),
		] + [ln.get("line") for ln in script.get(piece.get("name"), []) if ln.get("lang") in ("ar", "en")]  # fmt: skip
		note = r.get("studio_note")
		if story:
			shown, assoc = ([], [title, note]) if tease else ([title, note], [])
		else:
			shown = []
			assoc = [title, note, piece.get("title"), piece.get("title_ar"), ver.get("title")]
		items.append(
			{
				"kind": "story" if story else "post",
				"post": r["name"],
				"piece": r.get("studio_piece"),
				"date": day,
				"time": iso_time(r.get("slot_time")),
				"channel": channel,
				"status": r.get("status") or "",
				"piece_format": piece.get("format") or "",
				"piece_use": piece.get("use") or "",
				"title": title,
				"pinned": root,
				"pinned_flavour": root_flavour,
				"tease": tease,
				"shown_text": [t for t in shown if t],
				"assoc_text": [t for t in assoc if t],
				"copy_text": [t for t in [title, note, r.get("caption")] + own_words if t],
				"assoc_flavours": [x["flavour"] for x in piece_flavours.get(piece.get("name"), []) if x.get("flavour")],
				"shows": shows,
			}
		)
	facts = {
		"on": today.isoformat(),
		"days": int(days),
		"rules": rules,
		"items": items,
		"flavours": flavours,
		"launches": launches,
		"claims": claims,
		"prices": catalog.live_prices() if any(s.get("prices") for it in items for s in it["shows"]) else [],
		"default_label": "old",
		"pieces": [
			{
				"id": p["name"], "title": p.get("title"), "stage": p.get("stage"), "parked": p.get("parked"),
				"archived": p.get("archived"), "has_dated_post": by_piece_dated.get(p["name"], False),
				"campaign": p.get("campaign"),
			}
			for p in review_pieces
		],
	}  # fmt: skip
	return facts


def run(days: int = 60, override: dict | None = None, on: date | None = None) -> list[dict]:
	return checks.run_checks(load_check_facts(days, override, on))


def rows_for_post(post_name: str, days: int = 60) -> list[dict]:
	"""The check rows that are about one post."""
	return [r for r in run(days) if r.get("post") == post_name]
