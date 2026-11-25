"""The pre-flight: the audited controller rules, applied as pure checks BEFORE anything is inserted.

``run(docs)`` takes the built documents (``transform.Built.docs()``) and answers which would be inserted and which
would not, with the legacy id and the reason. The importer inserts only the kept ones, so it never learns that a row is
bad from an exception, and ``plan_cli`` (no Frappe) predicts what a real run will see.

Policy (Abdelrahman, 25 Nov 2026): history is imported as it happened. Under the import flag a controller skips rules
about WHO did something, required notes and reasons, channel/format posting rules and "may only happen now" rules.
Structural integrity is kept: a child with no parent and a link with no target are NOT inserted and are listed.

``AUDIT`` is the table of every controller check of every DocType the importer writes and what happens to it under the
import (``skipped`` = the controller honours ``flags.importing()``; ``pre-filtered`` = checked here, the row is left out
and listed; ``enforced`` = left to the database / Frappe, nothing in the data can trip it). ``migrate/README.md`` shows it.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Callable

try:  # the rule modules import frappe at the top; the plan CLI runs on a PC without it (the rule functions used are pure)
	import frappe  # noqa: F401
except ImportError:  # pragma: no cover - only outside the bench
	from jarz_social.tests import _frappe_stub

	_frappe_stub.install()

from jarz_social.migrate.common import Ref, blank, text
from jarz_social.migrate.transform import DOCTYPE_ORDER
from jarz_social.services.studio import (
	actual_rules, assets, content, gate_checks, paid, readings, references, reports, settings_checks, shoot, verdicts, versions,
)  # fmt: skip
from jarz_social.services.studio import ratings as rating_rules
from jarz_social.services.studio import post_rules

SKIPPED, PRE, ENFORCED = "skipped", "pre-filtered", "enforced"

# (DocType, check, policy). One row per check the controller (or a rule function it calls) makes.
AUDIT: list[tuple[str, str, str]] = [
	("Studio Person", "key is a slug / never changes", PRE),
	("Studio Person", "event toggles are JSON of booleans", PRE),
	("Studio Person", "one login belongs to one person", PRE),
	("Studio Person", "at least one enabled Founder remains", SKIPPED),
	("Studio Person", "Frappe roles synced to the login", SKIPPED),
	("Studio Flavour", "id is a slug, status is one of four, dates in order", PRE),
	("Studio Flavour", "live with a future 'Out from' date is refused", SKIPPED),
	("Studio Claim", "id is a slug, status and keywords valid", PRE),
	("Studio Rule", "dated rows: founder only, date order, no gaps (whole check)", SKIPPED),
	("Studio Moment", "kind valid; launch has a flavour and a date; one launch per flavour; Hero end after start", PRE),
	("Studio Moment", "pinned-to loop / pinned to itself", PRE),
	("Studio Media", "kind, storage, source valid; s3 needs its key; CDN base", PRE),
	("Studio Media", "kind and write-once fields never change", SKIPPED),
	("Studio Piece", "stage is one of nine", PRE),
	("Studio Piece", "stage cannot be typed in", SKIPPED),
	("Studio Piece", "format against use (reel + Paid only ...)", SKIPPED),
	("Studio Piece", "awareness level 1 to 5", PRE),
	("Studio Piece", "no flavour listed twice", PRE),
	("Studio Piece", "parked by/at need a parked reason", PRE),
	("Studio Piece", "gate waiver only on In review or later", PRE),
	("Studio Piece", "launch is a root launch moment", PRE),
	("Studio Piece", "flavour dates against planned posts", SKIPPED),
	("Studio Asset", "customer content needs a consent record; Given needs who, date, scope, proof", PRE),
	("Studio Asset", "only the team writes consent", SKIPPED),
	("Studio Version", "belongs to a piece (parent)", PRE),
	("Studio Version", "frames only on a story version; a story holds frames, not files", PRE),
	("Studio Version", "kind matches the piece format", SKIPPED),
	("Studio Version", "an asset fits a story frame (kind)", SKIPPED),
	("Studio Version", "carousel needs 2 files, story needs a frame", SKIPPED),
	("Studio Version", "Story Lead writes story versions only", SKIPPED),
	("Studio Version", "added from To shoot on", SKIPPED),
	("Studio Version", "review outcome value valid", PRE),
	("Studio Version", "only the Founder reviews; Fix needs a reason; published lock", SKIPPED),
	("Studio Version", "locked version cannot change", SKIPPED),
	("Studio Version", "customer content placed with consent", PRE),
	("Studio Rating", "exactly one of version / asset; the target exists (parent)", PRE),
	("Studio Rating", "score 1 to 5", PRE),
	("Studio Rating", "one rating per person and target", PRE),
	("Studio Rating", "your own rating only; the target is open to rate", SKIPPED),
	("Studio Verdict", "phase, label, scores in range, confidence", PRE),
	("Studio Verdict", "piece exists (parent); the version belongs to the piece", PRE),
	("Studio Verdict", "a final verdict names its version", SKIPPED),
	("Studio Verdict", "a FIX verdict says what to fix", SKIPPED),
	("Studio Verdict", "never edited", SKIPPED),
	("Studio Gate Check", "kind and key valid; hash is 12 hex; piece exists (parent)", PRE),
	("Studio Gate Check", "a failing check needs detail", SKIPPED),
	("Studio Gate Check", "never edited", SKIPPED),
	("Studio Creative Reading", "exactly one target; JSON lists; label; one reading per target", PRE),
	("Studio Competitor", "group and status valid", PRE),
	("Studio Competitor", "removing needs a reason", SKIPPED),
	("Studio Reference", "ranges, metrics JSON, made-as rows name one target", PRE),
	("Studio Reference", "Remade needs a made-as row", SKIPPED),
	("Studio Reference", "Dropped needs a note; only staff drop", SKIPPED),
	("Studio Shoot", "status valid; Ready needs a date", PRE),
	("Studio Shoot", "every shot has a brief when Ready", SKIPPED),
	("Studio Shoot", "only the Founder changes the share token", SKIPPED),
	("Studio Shot", "belongs to a shoot (parent); pieces listed once, each named", PRE),
	("Studio Shot", "ticking needs a Studio Person for the login", SKIPPED),
	("Studio Ref Link", "exactly one of shot / piece (the target exists); grade valid; one link per target", PRE),
	("Studio Ref Link", "a graded link needs 'judged by'", SKIPPED),
	("Studio Task", "kind todo / prep; prep needs a shoot; not both done and skipped", PRE),
	("Studio Round", "needs a code and a launch date", PRE),
	("Studio Ad", "queued needs a version and no round; one active ad per version", PRE),
	("Studio Ad", "a state needs a round with a date", SKIPPED),
	("Studio Ad", "version belongs to the piece", PRE),
	("Studio Actual", "a matched actual names its post; an ignored one has none", PRE),
	("Studio Report", "date, kind, https link, data is JSON", PRE),
	("Studio Decision", "question, status and every option label present and valid; a pick lies inside the options", PRE),
	("Studio Decision", "2 to 4 options (an old decision may have none)", SKIPPED),
	("Studio Decision", "answer rules: who answers, the pick, frozen fields once answered", SKIPPED),
	("Social Post", "channel set; the version belongs to the piece", PRE),
	("Social Post", "channel fits the piece format and use (TikTok, trial reel)", SKIPPED),
	("Social Post", "Checked / Scheduled / Published need an Approved version", SKIPPED),
	("Social Post", "a hand post needs a poster, never Claude (the importer clears team claude on a hand post)", PRE),
	("Social Post", "a cancelled post says why", SKIPPED),
	("Social Post", "pre-flight media checks; send back to Draft on change", ENFORCED),
	("Social Post", "lifecycle hooks, approver mail", SKIPPED),
	("Post Results", "belongs to a post (parent)", PRE),
	("Post Results", "72h read: post published, date window, one per post", SKIPPED),
	("Publish Log", "belongs to a post (parent)", PRE),
]  # fmt: skip

# Parent / target links: a document whose link is dead is not inserted (a child with no parent).
PARENTS = {
	"Studio Version": ("piece",), "Studio Verdict": ("piece",), "Studio Gate Check": ("piece",), "Studio Shot": ("shoot",),
	"Post Results": ("social_post",), "Publish Log": ("social_post",), "Studio Ref Link": ("reference",),
}  # fmt: skip
NATURAL_UNIQUE = {
	"Studio Rule": "rule_key", "Studio Flavour": "flavour_id", "Studio Claim": "claim_id", "Studio Competitor": "competitor_key",
	"Studio Person": "person_key", "Studio Reference": "reference_id", "Studio Round": "round_code", "Studio Ad": "ad_name",
	"Studio Media": "s3_key",
}  # fmt: skip
KINDS = {"reel": "video", "trial": "video", "static": "static", "carousel": "carousel", "story": "story"}

_PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def audit_totals() -> dict[str, int]:
	out = {SKIPPED: 0, PRE: 0, ENFORCED: 0}
	for _dt, _c, pol in AUDIT:
		out[pol] += 1
	out["total"] = len(AUDIT)
	return out


def _doctype_json(dt: str) -> dict | None:
	slug = dt.lower().replace(" ", "_")
	for mod in ("jarz_studio", "jarz_social"):
		p = os.path.join(_PKG, mod, "doctype", slug, f"{slug}.json")
		if os.path.exists(p):
			with open(p, encoding="utf-8") as fh:
				return json.load(fh)
	return None


_META: dict[str, dict] = {}
_CTX: dict[str, Any] = {}


def _frappe_core(dt: str, d: dict, live) -> list[tuple[str, str]]:
	"""What Frappe itself refuses on insert: a required field empty, a Select value off its list, a Data over 140."""
	meta = _META.get(dt)
	if meta is None:
		j = _doctype_json(dt) or {"fields": []}
		meta = _META[dt] = {f["fieldname"]: f for f in j["fields"]}
	out = []
	for name, f in meta.items():
		if f.get("fieldtype") == "Table" and f.get("options") and isinstance(d.get(name), list):
			for row in d[name]:
				if isinstance(row, dict):
					out += _frappe_core(f["options"], {k: (None if isinstance(v, Ref) and not live(v) else v) for k, v in row.items()}, live)
		ft, v = f.get("fieldtype"), d.get(name)
		if f.get("reqd") and ft not in ("Table", "Check", "Section Break", "Column Break") and not f.get("default") and blank(v) and v != 0:
			out.append(("required_empty", f"{f.get('label') or name} is required"))
		if blank(v) or isinstance(v, (Ref, list)):
			continue
		if ft == "Select" and f.get("options"):
			opts = [o for o in f["options"].split("\n")]
			if str(v) not in opts and not (str(v) == "" and "" in opts):
				out.append(("select_invalid", f"{f.get('label') or name}: {v!r} is not one of the options"))
		if ft == "Data" and isinstance(v, str) and len(v) > 140 and not f.get("length"):
			out.append(("data_too_long", f"{f.get('label') or name} is {len(v)} characters (140 is the limit)"))
	return out


@dataclass
class Result:
	kept: list[dict] = field(default_factory=list)
	rejected: list[dict] = field(default_factory=list)  # {doctype, legacy_id, code, message}
	skipped_checks: int = 0

	def by_reason(self) -> dict[tuple[str, str], list[dict]]:
		out: dict[tuple[str, str], list[dict]] = {}
		for r in self.rejected:
			out.setdefault((r["doctype"], r["code"]), []).append(r)
		return out


def _refs(d: dict):
	for k, v in d.items():
		if isinstance(v, Ref):
			yield k, v
		elif isinstance(v, list):
			for row in v:
				if isinstance(row, dict):
					for ck, cv in row.items():
						if isinstance(cv, Ref):
							yield f"{k}[].{ck}", cv


def _flat_verdict(d: dict) -> dict:
	out = {k: v for k, v in d.items() if not isinstance(v, (list, Ref))}
	out["piece"] = d["piece"].key if isinstance(d.get("piece"), Ref) else d.get("piece")
	out["version"] = d["version"].key if isinstance(d.get("version"), Ref) else d.get("version")
	out["fixes"] = tuple(r.get("fix") or "" for r in d.get("fixes") or [])
	return out


def run(docs: list[dict], cdn_base: str | None = None) -> Result:
	"""Apply every pure check in write order. A document that fails is left out; what depended on it follows."""
	res = Result()
	alive: set[tuple[str, str]] = set()
	by_dt: dict[str, list[dict]] = {}
	for d in docs:
		by_dt.setdefault(d["doctype"], []).append(d)
	piece_fmt = {p["legacy_id"]: p for p in by_dt.get("Studio Piece", [])}
	asset_by_id = {a["legacy_id"]: a for a in by_dt.get("Studio Asset", [])}
	customer_by_media: dict[str, list[dict]] = {}
	for a in by_dt.get("Studio Asset", []):
		if a.get("kind") == assets.CUSTOMER and isinstance(a.get("media"), Ref):
			customer_by_media.setdefault(a["media"].key, []).append(a)
	_CTX["assets"], _CTX["customer"] = asset_by_id, customer_by_media
	moments = {m["legacy_id"]: m for m in by_dt.get("Studio Moment", [])}
	version_piece: dict[str, str] = {}
	seen_unique: dict[tuple[str, str], set] = {}
	seen_names: set[tuple[str, str]] = set()
	launches: dict[str, list[str]] = {}
	for m in moments.values():
		if m.get("kind") == "launch" and not m.get("archived") and isinstance(m.get("flavour"), Ref):
			launches.setdefault(m["flavour"].key, []).append(m["legacy_id"])
	active_ads: dict[str, int] = {}

	def reject(d, code, msg):
		res.rejected.append({"doctype": d["doctype"], "legacy_id": str(d.get("legacy_id")), "code": code, "message": msg})

	def live(r: Any) -> bool:
		return isinstance(r, Ref) and (r.doctype, r.key) in alive

	rank = {dt: i for i, dt in enumerate(DOCTYPE_ORDER)}
	for dt in sorted(by_dt, key=lambda x: rank.get(x, 99)):
		for d in by_dt[dt]:
			errs: list[tuple[str, str]] = []
			if dt == "Comment":
				res.kept.append(d)
				continue
			# structure first: a parent or a target that is not coming
			for f in PARENTS.get(dt, ()):
				if not live(d.get(f)):
					errs.append(("parent_missing", f"{f} {getattr(d.get(f), 'key', None)} is not imported; a {dt} needs it"))
			errs += _frappe_core(dt, {k: (None if isinstance(v, Ref) and not live(v) else v) for k, v in d.items()}, live)
			errs += _checks(dt, d, live, piece_fmt, moments, launches, version_piece, seen_names, active_ads, cdn_base)
			nat = NATURAL_UNIQUE.get(dt)
			if nat and not blank(d.get(nat)):
				bucket = seen_unique.setdefault((dt, nat), set())
				if d[nat] in bucket:
					errs.append(("duplicate_key", f"{nat} {d[nat]!r} appears twice in the export"))
				bucket.add(d[nat])
			if errs:
				for code, msg in errs[:3]:
					reject(d, code, msg)
					break
				continue
			alive.add((dt, str(d["legacy_id"])))
			if dt == "Studio Version":
				version_piece[d["legacy_id"]] = d["piece"].key
			res.kept.append(d)
	return res


def _checks(dt, d, live, piece_fmt, moments, launches, version_piece, seen_names, active_ads, cdn_base) -> list[tuple[str, str]]:
	out: list[tuple[str, str]] = []

	def add(code, errs):
		out.extend((code, e) for e in errs)

	if dt == "Studio Person":
		add("person_key", settings_checks.check_person_key(d.get("person_key")))
		add("person_json", settings_checks.check_person_json(d.get("event_toggles_json")))
	elif dt == "Studio Flavour":
		add("flavour", settings_checks.check_flavour(d.get("flavour_id"), d.get("status"), d.get("available_from"), d.get("available_to"), None, True))
	elif dt == "Studio Claim":
		add("claim", settings_checks.check_claim(d.get("claim_id"), d.get("status"), d.get("keywords_json")))
	elif dt == "Studio Moment":
		others = [x for x in launches.get(d["flavour"].key if isinstance(d.get("flavour"), Ref) else "", []) if x != d["legacy_id"]]
		first = min(launches.get(d["flavour"].key, []) or [d["legacy_id"]]) if isinstance(d.get("flavour"), Ref) else d["legacy_id"]
		# only the later launches of a flavour trip "at most one launch": the first is kept
		others = [] if d["legacy_id"] == first else [first]
		add("moment", settings_checks.check_moment(d.get("kind"), d.get("effective_date") or d.get("date"), d.get("end_date"), d.get("flavour"), others, bool(d.get("archived"))))
		if isinstance(d.get("parent_moment"), Ref) and d["parent_moment"].key == d["legacy_id"]:
			out.append(("moment_loop", "a moment cannot be pinned to itself"))
	elif dt == "Studio Media":
		add("media", media_errors(d, cdn_base))
	elif dt == "Studio Piece":
		add("piece", content.stage_value_errors(d.get("stage")))
		add("piece", content.conflicts_of(d.get("format"), d.get("use"), True))
		add("piece", content.level_errors(d.get("level")))
		add("piece", content.duplicate_flavours([r["flavour"].key if isinstance(r.get("flavour"), Ref) else r.get("flavour") for r in d.get("flavours") or []]))
		add("piece", content.parked_errors(d.get("parked"), d.get("parked_by"), d.get("parked_at")))
		add("piece", content.waiver_errors(d.get("stage"), d.get("legacy_gate_waived"), 0, True))
		if isinstance(d.get("launch"), Ref):
			m = moments.get(d["launch"].key)
			if m is not None:
				add("piece", content.launch_errors(m.get("kind"), m["parent_moment"].key if isinstance(m.get("parent_moment"), Ref) else None))
	elif dt == "Studio Asset":
		add("asset", assets.consent_errors(d))
	elif dt == "Studio Version":
		fmt = (piece_fmt.get(d["piece"].key) or {}).get("format") if isinstance(d.get("piece"), Ref) else None
		add("version", versions.kind_errors(fmt, d.get("kind"), len(d.get("media") or []), len(d.get("frames") or []), True))
		add("version", versions.review_change_errors(None, d, [], False, True))
		use = (piece_fmt.get(d["piece"].key) or {}).get("use") if isinstance(d.get("piece"), Ref) else None
		for row in d.get("media") or []:
			for a in _CTX["customer"].get(row["media"].key if isinstance(row.get("media"), Ref) else "", []):
				add("version_consent", assets.placement_errors(a, in_frame=False, piece_use=use, importing=True))
		for row in d.get("frames") or []:
			a = _CTX["assets"].get(row["asset"].key if isinstance(row.get("asset"), Ref) else "")
			if a is not None:
				add("version_consent", assets.placement_errors(a, in_frame=True, piece_use=use, importing=True))
	elif dt == "Studio Rating":
		add("rating", rating_rules.target_errors(d["version"].key if live(d.get("version")) else None, d["asset"].key if live(d.get("asset")) else None))
		add("rating", rating_rules.score_errors(d.get("score")))
		tgt = d["version"].key if live(d.get("version")) else (d["asset"].key if live(d.get("asset")) else None)
		per = d["person"].key if isinstance(d.get("person"), Ref) else d.get("person")
		if tgt and per:
			key = ("rating", f"{tgt}::{per}")
			if key in seen_names:
				out.append(("duplicate_rating", f"{per} rated {tgt} twice"))
			seen_names.add(key)
	elif dt == "Studio Verdict":
		flat = _flat_verdict(d)
		vk = flat.get("version")
		vpiece = version_piece.get(vk) if vk else None
		if vk and vpiece is None and not live(d.get("version")):
			flat["version"] = None
		add("verdict", verdicts.verdict_errors(flat, version_piece.get(flat["version"]) if flat.get("version") else None, True))
	elif dt == "Studio Gate Check":
		add("gate_check", gate_checks.gate_check_errors(d, True))
	elif dt == "Studio Creative Reading":
		add("reading", readings.reading_errors({**d, "version": d["version"].key if live(d.get("version")) else None, "asset": d["asset"].key if live(d.get("asset")) else None}))
		tgt = d["version"].key if live(d.get("version")) else None
		if tgt:
			key = ("reading", tgt)
			if key in seen_names:
				out.append(("duplicate_reading", f"{tgt} has two readings"))
			seen_names.add(key)
	elif dt == "Studio Competitor":
		add("competitor", references.competitor_errors(d.get("competitor_group"), d.get("market"), d.get("competitor_status"), d.get("removed_why"), True))
	elif dt == "Studio Reference":
		add("reference", references.ranges_errors(d))
		add("reference", references.metrics_errors(d.get("metrics_json")))
		made = [{k: (None if isinstance(v, Ref) and not live(v) else (v.key if isinstance(v, Ref) else v)) for k, v in r.items()} for r in d.get("made") or []]
		add("reference", references.made_rows_errors(made))
		made_n = len([r for r in made if r.get("version") or r.get("asset")])
		_s, errs = references.status_check(d.get("status"), made_n, len(d.get("notes") or []), None, (), True, True)
		add("reference", [m for m, _p in errs])
	elif dt == "Studio Shoot":
		add("shoot", shoot.shoot_errors(d.get("status"), d.get("shoot_date")))
	elif dt == "Studio Shot":
		add("shot", shoot.shot_pieces_errors([{"piece": r["piece"].key if isinstance(r.get("piece"), Ref) else r.get("piece")} for r in d.get("pieces") or []]))
	elif dt == "Studio Ref Link":
		view = {"shot": d["shot"].key if live(d.get("shot")) else None, "piece": d["piece"].key if live(d.get("piece")) else None, "grade": d.get("grade"), "judged_by": d.get("judged_by")}
		add("ref_link", shoot.ref_link_errors(view, True))
		key = ("reflink", f"{d['reference'].key if isinstance(d.get('reference'), Ref) else ''}|{view['shot']}|{view['piece']}")
		if key in seen_names:
			out.append(("duplicate_ref_link", "this reference is already linked there"))
		seen_names.add(key)
	elif dt == "Studio Task":
		add("task", shoot.task_errors({**d, "shoot": d["shoot"].key if live(d.get("shoot")) else None}))
	elif dt == "Studio Round":
		add("round", paid.round_errors(d.get("round_code"), d.get("launch_date")))
	elif dt == "Studio Ad":
		add("ad", paid.queue_errors(d.get("state"), d["version"].key if live(d.get("version")) else None, d["round"].key if live(d.get("round")) else None))
		vk = d["version"].key if live(d.get("version")) else None
		if vk and (d.get("state") or "") in paid.ACTIVE_STATES:
			if active_ads.get(vk):
				out.append(("one_active_ad", "this version already has an ad that is queued or running"))
			active_ads[vk] = active_ads.get(vk, 0) + 1
		if live(d.get("version")) and live(d.get("piece")) and version_piece.get(d["version"].key) != d["piece"].key:
			out.append(("ad_version_piece", "the version does not belong to the piece"))
	elif dt == "Studio Actual":
		add("actual", actual_rules.match_errors(d.get("match") or "", d["post"].key if live(d.get("post")) else None))
	elif dt == "Studio Decision":
		n = len(d.get("options") or [])
		picked = d.get("picked_idx")
		if picked and not 1 <= int(picked) <= n:
			out.append(("pick_outside_options", f"the pick {picked} is not one of the {n} options"))
		if d.get("status") == "Open" and (picked or d.get("answered_at")):
			out.append(("open_with_answer", "an Open decision carries a pick or an answer time"))
	elif dt == "Studio Report":
		add("report", reports.evaluate({"report_date": d.get("report_date"), "report_kind": d.get("report_kind"), "url": d.get("url"), "data_json": d.get("data_json")}))
	elif dt == "Social Post":
		piece = d["studio_piece"].key if live(d.get("studio_piece")) else None
		ver = d["studio_version"].key if live(d.get("studio_version")) else None
		err = post_rules.channel_required_error(piece, ver, d.get("studio_channel"))
		if err:
			out.append(("post_channel", err))
		err = post_rules.version_link_error(piece, ver, version_piece.get(ver) if ver else None)
		if err:
			out.append(("post_version_piece", err))
		for err in post_rules.hand_posting_errors(d.get("assignee_team"), d.get("posting_mode")):
			out.append(("post_hand_poster", err))
	return out


def media_errors(d: dict, cdn_base: str | None) -> list[str]:
	from jarz_social.services.studio import media

	return media.media_errors(d, cdn_base)
