"""Runs WITHOUT Frappe: ``python -m jarz_social.migrate.plan_cli <export_dir> [--golden DIR] [--legacy-media-prefix P]``.

Applies every transform to the real export and prints the plan: documents per DocType, problems by code (count and
three example legacy ids), the rating checksum of the source, the media copy manifest size, and the stage of every
piece against the recorded old answers (``golden/<date>/pieces/*.json``).
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from collections import Counter, defaultdict

from jarz_social.migrate import checks, media_keys, preflight, transform
from jarz_social.migrate.common import Ref
from jarz_social.migrate.source import Export, source_counts
from jarz_social.services.studio import post_rules, stage_rules

DUMMY_PREFIX = "review/legacy-0000000000000000"
# Problems that are facts about the source, not defects: they explain themselves in their message.
INFO_CODES = {"media_shared", "asset_extra_media", "item_label_on_asset", "item_no_media", "used_extras_carried", "used_paid_no_ad", "used_story_on_version", "post_missed_at_export"}


def golden_dir_for(export_dir: str) -> str:
	d = os.path.abspath(export_dir)
	return os.path.join(os.path.dirname(os.path.dirname(d)), "golden", os.path.basename(d))


def compare_golden(built, golden: str) -> dict:
	"""Stage (and a few counts) of each imported piece against the recorded old answer."""
	pieces = {d["legacy_id"]: d for d in built.by_group.get("pieces", [])}
	versions = Counter(v["piece"].key for v in built.by_group.get("versions", []) if getattr(v.get("piece"), "key", None))
	out = {
		"golden_pieces": 0,
		"stage_agree": 0,
		"stage_differ": [],
		"missing_in_plan": [],
		"extra_checks": Counter(),
		"extra_differ": defaultdict(list),
	}
	for path in sorted(glob.glob(os.path.join(golden, "pieces", "*.json"))):
		try:
			with open(path, encoding="utf-8") as fh:
				g = json.load(fh).get("piece") or {}
		except (OSError, ValueError):
			continue
		pid = g.get("id")
		if not pid:
			continue
		out["golden_pieces"] += 1
		p = pieces.get(pid)
		if p is None:
			out["missing_in_plan"].append(pid)
			continue
		if p["stage"] == g.get("stage"):
			out["stage_agree"] += 1
		else:
			out["stage_differ"].append((pid, g.get("stage"), p["stage"]))
		pairs = {
			"script_lines": (len(g.get("script_lines") or []), len(p.get("script_lines") or [])),
			"flavours": (len(g.get("flavours") or []), len(p.get("flavours") or [])),
			"versions": (len(g.get("versions") or []), versions.get(pid, 0)),
		}
		for k, (a, b) in pairs.items():
			out["extra_checks"][k] += 1
			if a != b:
				out["extra_differ"][k].append((pid, a, b))
	out["extra_checks"] = dict(out["extra_checks"])
	out["extra_differ"] = dict(out["extra_differ"])
	return out


def posted_history(built, golden: str) -> dict:
	"""How many of the old ``st/posted-pieces`` entries became a fact in the new model (migrate/transform/history.py).
	The count is against the recorded answer when it is there, else against the entries rebuilt from the export."""
	rows = built.history
	want = None
	try:
		with open(os.path.join(golden, "st_posted-pieces.json"), encoding="utf-8") as fh:
			want = [(e.get("piece"), e.get("where")) for e in json.load(fh).get("posted", [])]
	except (OSError, ValueError):
		pass
	how = {(r["media_id"], r["where"]): r for r in rows}
	keys = want if want is not None else [(r["media_id"], r["where"]) for r in rows]
	missing = []
	for k in keys:
		r = how.get(k)
		if r is None:
			missing.append({"media_id": k[0], "where": k[1], "reason": "no entry in the rebuilt list"})
		elif r["how"] == "not carried":
			missing.append({"media_id": k[0], "where": k[1], "reason": r["reason"]})
	return {
		"total": len(keys),
		"carried": len(keys) - len(missing),
		"by": dict(Counter(r["how"] for r in rows)),
		"not_carried": missing,
		"against": "the recorded old answer" if want is not None else "the export",
	}


def derived_stages(kept: dict[str, list[dict]], ctx) -> dict:
	"""Every kept piece's stage against what ``stage_rules.derive_stage`` says from the same facts (the rule the site's
	post-import verify applies). Pieces at To edit are not re-derived: moving them on needs the gate's whole world, which only
	the site has (its verify covers them)."""
	from jarz_social.migrate.transform import versions as tv

	vers: dict[str, list[dict]] = {}
	for v in kept.get("Studio Version", []):
		vers.setdefault(v["piece"].key, []).append(v)
	vdoc = {v["legacy_id"]: v for v in kept.get("Studio Version", [])}
	posts: dict[str, list[dict]] = {}
	for p in kept.get("Social Post", []):
		if isinstance(p.get("studio_piece"), Ref):
			posts.setdefault(p["studio_piece"].key, []).append(p)
	read72 = {r["social_post"].key for r in kept.get("Post Results", []) if r.get("age_bucket") == "72h"}
	shots: dict[str, list[dict]] = {}
	for s in kept.get("Studio Shot", []):
		for row in s.get("pieces") or []:
			shots.setdefault(row["piece"].key, []).append({"archived": s.get("archived"), "done": s.get("done")})
	differ, checked = [], 0
	for pc in kept.get("Studio Piece", []):
		if pc.get("archived") or pc.get("parked"):
			continue
		pid = pc["legacy_id"]
		cur = f"task:{pid[5:]}" if pid.startswith("task:") and pid in vdoc else tv.current_version(ctx, pid)
		v = vdoc.get(cur) if cur and pc["stage"] != "To edit" else None
		ver = {"name": cur, "is_current": 1, "review_outcome": v.get("review_outcome") or ""} if v else None
		facts = {
			"version": ver,
			"any_approved": any(x.get("review_outcome") == "Approved" for x in vers.get(pid, [])),
			"posts": [
				{"name": p["legacy_id"], "status": p["status"], "slot_time": p.get("slot_time"), "posting_mode": p.get("posting_mode"),
				 "studio_fail_kind": p.get("studio_fail_kind"), "studio_version": p["studio_version"].key if isinstance(p.get("studio_version"), Ref) else None, "has_72h": any(
					 r["social_post"].key == p["legacy_id"] for r in kept.get("Post Results", []) if r["social_post"].key in read72)}
				for p in posts.get(pid, [])
			],
			"shots": shots.get(pid, []),
			"lenient_hand": True,  # the importer's plan: a hand post with a slot counts in Draft (it is stamped after the load)
		}  # fmt: skip
		checked += 1
		new = stage_rules.derive_stage({**pc, "stage": pc["stage"]}, facts)
		if new != pc["stage"]:
			differ.append((pid, pc["stage"], new))
	return {"checked": checked, "disagree": differ}


def link_kinds(kept: dict[str, list[dict]]) -> list[dict]:
	"""Links in the documents to something that will not exist, by kind. Empty is the goal: the importer leaves such a link
	empty and lists it, so every entry here is a decision about the source (expected) or a defect."""
	alive = {(dt, str(d["legacy_id"])) for dt, ds in kept.items() for d in ds}
	counts: dict[tuple, int] = {}
	example: dict[tuple, str] = {}
	for dt, ds in kept.items():
		for d in ds:
			for k, v in preflight._refs(d):
				if (v.doctype, v.key) not in alive:
					key = (dt, k, v.doctype)
					counts[key] = counts.get(key, 0) + 1
					example.setdefault(key, f"{d['legacy_id']} -> {v.key}")
	return [{"kind": f"{a}.{b} -> {c}", "count": n, "example": example[(a, b, c)]} for (a, b, c), n in sorted(counts.items(), key=lambda kv: -kv[1])]


def import_approvals(kept: dict[str, list[dict]]) -> dict:
	"""The posts the importer's post-import pass will stamp as approved, by old id: ``posts`` are the system-posted ones
	(``post_rules.imported_approval_wanted``), ``hand`` the hand-posted ones (``post_rules.imported_hand_ready_wanted``),
	the two predicates the pass uses on the site."""
	vdoc = {v["legacy_id"]: v for v in kept.get("Studio Version", [])}
	stage = {p["legacy_id"]: p for p in kept.get("Studio Piece", [])}
	ids, hand = [], []
	for p in kept.get("Social Post", []):
		ver, pc = p.get("studio_version"), p.get("studio_piece")
		vkey, pkey = getattr(ver, "key", None), getattr(pc, "key", None)
		v, pdoc = vdoc.get(vkey) or {}, stage.get(pkey) or {}
		facts = dict(
			status=p.get("status"), posting_mode=p.get("posting_mode"), studio_channel=p.get("studio_channel"),
			studio_version=vkey, version_name=v.get("legacy_id"), review_outcome=v.get("review_outcome"),
			is_current=True, piece_stage=pdoc.get("stage"), parked=pdoc.get("parked"), archived=pdoc.get("archived"),
		)  # fmt: skip
		if post_rules.imported_approval_wanted(**facts):
			ids.append(p["legacy_id"])
		elif post_rules.imported_hand_ready_wanted(**facts):
			hand.append(p["legacy_id"])
	return {"count": len(ids), "posts": sorted(ids), "hand_count": len(hand), "hand": sorted(hand)}


def plan(export_dir: str, golden: str | None = None, prefix: str = DUMMY_PREFIX) -> dict:
	src = Export(export_dir)
	built = transform.build_all(src, prefix)
	pf = preflight.run(built.docs(), None)
	by_dt: dict[str, list[dict]] = {}
	for d in pf.kept:
		by_dt.setdefault(d["doctype"], []).append(d)
	probs = defaultdict(list)
	for p in built.problems:
		probs[p["code"]].append(p)
	ratings = by_dt.get("Studio Rating", [])
	media = by_dt.get("Studio Media", [])
	pieces = by_dt.get("Studio Piece", [])
	return {
		"source_rows": source_counts(src),
		"documents": {dt: len(ds) for dt, ds in by_dt.items()},
		"children": {
			"Studio Script Line": sum(len(p.get("script_lines", [])) for p in pieces),
			"Studio Piece Flavour": sum(len(p.get("flavours", [])) for p in pieces),
			"Studio Version Media": sum(len(v.get("media", [])) for v in by_dt.get("Studio Version", [])),
			"Studio Version Frame": sum(len(v.get("frames", [])) for v in by_dt.get("Studio Version", [])),
			"Studio Rule Value": sum(len(r.get("dated_values", [])) for r in by_dt.get("Studio Rule", [])),
		},
		"problems": {
			code: {
				"count": len(v),
				"info": code in INFO_CODES,
				"examples": [f"{x['table']}:{x['legacy_id']}" for x in v[:3]],
				"message": v[0]["message"],
			}
			for code, v in sorted(probs.items(), key=lambda kv: -len(kv[1]))
		},
		"rating_checksum_source": checks.source_ratings(src),
		"rating_checksum_plan": checks.rating_checksum((d["person"].key, d["score"]) for d in ratings),
		"import_approvals": import_approvals(by_dt),
		"pieces_by_stage": dict(Counter(p["stage"] for p in pieces if not p.get("archived"))),
		"media": {
			"documents": len(media),
			"on_s3": sum(1 for m in media if m["storage"] == "s3"),
			"review_server": sum(1 for m in media if m["storage"] == "review_server"),
			"copy_manifest": len(transform.media.copy_manifest(media)),
		},
		"would_fail": len(pf.rejected),
		"left_out": {f"{dt}: {code}": {"count": len(v), "examples": [x["legacy_id"] for x in v[:3]], "message": v[0]["message"]} for (dt, code), v in pf.by_reason().items()},
		"audit": preflight.audit_totals(),
		"stage_check": derived_stages(by_dt, built.ctx),
		"unresolved_links": link_kinds(by_dt),
		"golden": compare_golden(built, golden or golden_dir_for(export_dir)),
		"posted_history": posted_history(built, golden or golden_dir_for(export_dir)),
		"not_imported": {t: why for t, why in transform.NOT_IMPORTED.items() if t in src.table_names()},
		"export_read_errors": src.errors,
	}


def render(p: dict) -> str:
	L = ["JARZ STUDIO IMPORT PLAN (no site touched)", "", "Documents per DocType"]
	for dt, n in p["documents"].items():
		L.append(f"  {dt:28s} {n:>6}")
	L.append("Child rows")
	for dt, n in p["children"].items():
		L.append(f"  {dt:28s} {n:>6}")
	L += ["", "Problems by code (info = a fact about the source, not a defect)"]
	for code, v in p["problems"].items():
		L.append(f"  {code:32s} {v['count']:>5} {'info' if v['info'] else '    '}  e.g. {', '.join(v['examples'])}")
		L.append(f"      {v['message'][:140]}")
	rs, rp = p["rating_checksum_source"], p["rating_checksum_plan"]
	L += ["", f"Rating checksum  source: count {rs['count']} sum {rs['sum']}   plan: count {rp['count']} sum {rp['sum']}"]
	L.append("  per rater (source) " + ", ".join(f"{k} {v}" for k, v in rs["per_rater"].items()))
	L.append("  per rater (plan)   " + ", ".join(f"{k} {v}" for k, v in rp["per_rater"].items()))
	L += ["", "Pieces by stage (not archived): " + ", ".join(f"{k} {v}" for k, v in p["pieces_by_stage"].items())]
	ia = p["import_approvals"]
	L.append(f"Posts stamped as approved by the import (the old Studio had them approved and planned): {ia['count']}: {', '.join(ia['posts'])}")
	L.append(f"Hand posts imported Scheduled and stamped (the old Studio had them planned on a scheduled piece): {ia['hand_count']}: {', '.join(ia['hand'])}")
	m = p["media"]
	L.append(
		f"Media: {m['documents']} documents, {m['on_s3']} on S3, {m['review_server']} on the review server "
		f"(copy manifest {m['copy_manifest']})"
	)
	g = p["golden"]
	L += ["", f"Stage agreement with the recorded old answers: {g['stage_agree']} of {g['golden_pieces']}"]
	for x in g["stage_differ"][:10]:
		L.append(f"  DIFFERS {x}")
	for x in g["missing_in_plan"][:10]:
		L.append(f"  MISSING {x}")
	for k, v in g["extra_differ"].items():
		L.append(f"  {k}: {len(v)} of {g['extra_checks'].get(k)} differ, e.g. {v[:3]}")
	L += ["", f"Pre-flight (the audited controller rules, pure): {p['would_fail']} rows would fail; audit {p['audit']}"]
	for k, v in p["left_out"].items():
		L.append(f"  LEFT OUT {k}: {v['count']} e.g. {', '.join(v['examples'])}: {v['message'][:100]}")
	sc = p["stage_check"]
	L.append(f"Stage check (stage_rules.derive_stage on the plan): {len(sc['disagree'])} disagreements of {sc['checked']} pieces checked")
	for x in sc["disagree"][:10]:
		L.append(f"  DISAGREES {x}")
	L.append(f"Links to something that will not exist: {sum(x['count'] for x in p['unresolved_links'])}")
	for x in p["unresolved_links"]:
		L.append(f"  {x['count']:>5} {x['kind']} e.g. {x['example']}")
	unpaid = p["problems"].get("used_paid_no_ad", {}).get("count", 0)
	L.append("item `used` fully carried" if not unpaid else f"item `used` NOT fully carried: {unpaid} paid uses with no home")
	h = p["posted_history"]
	L += ["", f"posted history: {h['carried']} of {h['total']} carried (against {h['against']}; "
	      + ", ".join(f"{k} {v}" for k, v in h["by"].items()) + ")"]
	for x in h["not_carried"]:
		L.append(f"  NOT CARRIED {x['media_id']} ({x['where']}): {x['reason']}")
	L += ["", "Tables not imported"]
	for t, why in p["not_imported"].items():
		L.append(f"  {t:18s} {why}")
	if p["export_read_errors"]:
		L += ["", "Read errors: " + "; ".join(p["export_read_errors"][:5])]
	return "\n".join(L)


def main(argv=None) -> int:
	ap = argparse.ArgumentParser(description="Plan the Jarz Studio import from a SQLite export (no Frappe, no site).")
	ap.add_argument("export_dir")
	ap.add_argument("--golden", help="golden/<date> folder (default: next to the export's parent)")
	ap.add_argument("--legacy-media-prefix", default=DUMMY_PREFIX, help="review/legacy-<16 hex>; a dummy is fine for planning")
	ap.add_argument("--json", action="store_true", help="print the plan as JSON")
	a = ap.parse_args(argv)
	try:
		media_keys.check_prefix(a.legacy_media_prefix)
	except ValueError as e:
		print(str(e), file=sys.stderr)
		return 2
	p = plan(a.export_dir, a.golden, a.legacy_media_prefix)
	out = json.dumps(p, ensure_ascii=False, indent=1, default=str) if a.json else render(p)
	if hasattr(sys.stdout, "reconfigure"):
		sys.stdout.reconfigure(encoding="utf-8")
	print(out)
	return 0


if __name__ == "__main__":
	sys.exit(main())
