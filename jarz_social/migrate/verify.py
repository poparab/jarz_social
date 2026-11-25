"""After the import: compare the export with what is on the site. Read-only.

    from jarz_social.migrate import verify
    r = verify.report("/path/to/export/2026-11-25")
    print(r["text"]); assert r["ok"]

Everything is counted through ``frappe.get_all`` / ``frappe.db.count`` (no SQL), so it also runs on the test stub.
"""

from __future__ import annotations

from collections import Counter

import frappe

from jarz_social.migrate import checks, preflight, transform
from jarz_social.migrate.common import Problems
from jarz_social.migrate.source import Export, source_counts

ALL = 0  # limit_page_length = 0 means no limit


def _rows(doctype: str, fields: list[str], filters=None) -> list:
	return frappe.get_all(doctype, filters=filters, fields=fields, limit_page_length=ALL)


# Publish Log also holds the running site's own Meta call logs (ads sync, health checks), which exist on production
# before the import: only its imported rows (legacy_id set) are the import's documents. A Social Post made in the app
# is still a surplus.
LIVE_WRITTEN = ("Publish Log",)


def _count(doctype: str) -> int:
	if doctype in LIVE_WRITTEN:
		return int(frappe.db.count(doctype, {"legacy_id": ["is", "set"]}))
	return int(frappe.db.count(doctype))


def site_numbers() -> dict:
	"""Everything counted on the site, as plain numbers."""
	n: dict = {"documents": {dt: _count(dt) for dt in transform.DOCTYPE_ORDER if dt != "Comment"}}
	ratings = _rows("Studio Rating", ["name", "person", "score", "version", "asset"])
	keys = {p["name"]: p["person_key"] for p in _rows("Studio Person", ["name", "person_key"])}
	n["rating_checksum"] = checks.rating_checksum((keys.get(r["person"], r["person"]), r["score"]) for r in ratings)
	pieces = _rows("Studio Piece", ["name", "stage", "archived"])
	n["pieces_by_stage"] = dict(Counter(p["stage"] for p in pieces if not p.get("archived")))
	posts = _rows("Social Post", ["name", "status", "studio_channel", "legacy_id", "studio_piece"], {"legacy_id": ["is", "set"]})
	n["posts_by_status"] = dict(Counter(p["status"] for p in posts))
	n["posts_by_channel"] = dict(Counter(p["studio_channel"] or "" for p in posts))
	versions = _rows("Studio Version", ["name", "piece"])
	per_piece = Counter(v["piece"] for v in versions)
	n["versions_per_piece"] = {"pieces_with_versions": len(per_piece), "max": max(per_piece.values(), default=0),
	                           "distribution": dict(sorted(Counter(per_piece.values()).items()))}  # fmt: skip
	n["media_by_storage"] = dict(Counter(m["storage"] for m in _rows("Studio Media", ["storage"])))
	piece_names = {p["name"] for p in pieces}
	version_names = {v["name"] for v in versions}
	asset_names = {a["name"] for a in _rows("Studio Asset", ["name"])}
	media_names = {m["name"] for m in _rows("Studio Media", ["name"])}
	orphans = {
		"version without piece": sum(1 for v in versions if not v["piece"] or v["piece"] not in piece_names),
		"rating without version or asset": sum(
			1 for r in ratings if not ((r.get("version") in version_names) or (r.get("asset") in asset_names))
		),
		"verdict without piece": sum(1 for v in _rows("Studio Verdict", ["piece"]) if v["piece"] not in piece_names),
		"gate check without piece": sum(1 for v in _rows("Studio Gate Check", ["piece"]) if v["piece"] not in piece_names),
		"post pointing at a missing piece": sum(1 for p in posts if p.get("studio_piece") and p["studio_piece"] not in piece_names),
		"version file row pointing at a missing media": sum(
			1 for r in _rows("Studio Version Media", ["media"]) if r["media"] not in media_names
		),
	}
	n["orphans"] = orphans
	n["rule_keys"] = {r["rule_key"] for r in _rows("Studio Rule", ["rule_key"])}
	n["history"] = site_history()
	return n


def site_history() -> dict:
	"""Facts the posted history leaves on the site, by legacy id: a Published post (imported or historic), a Used asset."""
	posts = {p["legacy_id"] for p in _rows("Social Post", ["legacy_id"], {"legacy_id": ["is", "set"], "status": "Published"})}
	assets = {str(a["legacy_id"]).split("#")[0] for a in _rows("Studio Asset", ["legacy_id"], {"legacy_id": ["is", "set"], "status": "Used"})}
	return {"posts": posts, "assets": assets}


def rules_expected(kept_rules: list[dict]) -> dict:
	"""The rule keys the site should hold: the union of the app's seed and the old data (a key in both counts once)."""
	from jarz_social.services.studio import rules as rule_seed

	seed = {r["rule_key"] for r in rule_seed.load_seed()}
	old = {d["rule_key"] for d in kept_rules}
	return {"seed": len(seed), "old": len(old), "only_in_old": len(old - seed), "union": seed | old}


def posted_history(built, export_dir: str, site_hist: dict) -> dict:
	"""``N of T carried``: T and the plan's carried count from the old posted list (as ``plan_cli``), N what the site holds."""
	from jarz_social.migrate import plan_cli

	plan = plan_cli.posted_history(built, plan_cli.golden_dir_for(export_dir))
	found = 0
	for r in built.history:
		if r["how"] in ("post", "historic post"):
			found += r["ref"] in site_hist["posts"]
		elif r["how"] == "asset used":
			found += r["ref"] in site_hist["assets"]
	return {"total": plan["total"], "planned": plan["carried"], "on_site": found, "against": plan["against"]}


def second_run_would_change(export_dir: str, legacy_media_prefix: str | None, seed_dir: str | None) -> dict:
	"""A dry run of the importer on what is on the site now: how many documents a second run would create or update
	(it rolls back, so nothing stays written). ``n`` is None when the run is refused (Live mode, no media prefix)."""
	from jarz_social.migrate import import_sqlite

	try:
		rep = import_sqlite.run(export_dir, dry_run=True, legacy_media_prefix=legacy_media_prefix, seed_dir=seed_dir)
	except import_sqlite.ImportRefused as e:
		return {"n": None, "why": str(e), "by_doctype": {}}
	by = {dt: v["created"] + v["updated"] for dt, v in rep["per_doctype"].items() if v["created"] + v["updated"]}
	return {"n": sum(by.values()), "why": None, "by_doctype": by}


def stale_imported_rows(export_dir: str, legacy_media_prefix: str | None, seed_dir: str | None) -> dict:
	"""Site rows an earlier run created that the current plan no longer holds (what ``prune`` looks at). Read-only.
	``n`` is None when the plan cannot be built (no media prefix)."""
	from jarz_social.migrate import import_sqlite, prune

	try:
		_built, pf = import_sqlite.plan(export_dir, legacy_media_prefix, None, seed_dir)
	except import_sqlite.ImportRefused as e:
		return {"n": None, "why": str(e), "by_doctype": {}}
	by = prune.stale_counts(pf.kept, bool(seed_dir))
	return {"n": sum(by.values()), "why": None, "by_doctype": dict(sorted(by.items()))}


def _failing(checks_: dict) -> list[str]:
	return [k for k, v in checks_.items() if not v]


def report(export_dir: str, legacy_media_prefix: str | None = None, seed_dir: str | None = None, second_run: bool = True) -> dict:
	"""Compare the export (and, when ``seed_dir`` is given, the seed files) with the site.

	``out["verdict"]`` is the one line ``PASS`` or ``FAIL: <the failing checks>``. Without ``seed_dir`` the reports and
	decisions are not compared (the note says so). With ``second_run`` (default) a dry importer run says how many
	documents a second run would change; it must be 0."""
	from jarz_social.migrate import import_seed

	src = Export(export_dir)
	built = transform.build_all(src, legacy_media_prefix)
	kept: dict[str, list[dict]] = {}
	for d in preflight.run(built.docs(), None).kept:  # what the importer inserts: rows it leaves out are not expected
		kept.setdefault(d["doctype"], []).append(d)
	exp = {dt: len(ds) for dt, ds in kept.items() if dt != "Comment"}
	rules_exp = rules_expected(kept.get("Studio Rule", []))
	exp["Studio Rule"] = len(rules_exp["union"])
	seed_note = None
	if seed_dir:
		seed_kept = import_seed.plan(import_seed.seed_docs(seed_dir, src.rows("refnote"), Problems()))["kept"]
		for dt in ("Studio Report", "Studio Decision"):
			exp[dt] = sum(1 for d in seed_kept if d["doctype"] == dt)
	else:
		seed_note = "no seed_dir given: Studio Report and Studio Decision are not compared"
	site = site_numbers()
	stale_info = stale_imported_rows(export_dir, legacy_media_prefix, seed_dir)
	rows_cmp = []
	for dt in transform.DOCTYPE_ORDER:
		if dt == "Comment":
			continue
		skipped = seed_dir is None and dt in ("Studio Report", "Studio Decision")
		want, have = None if skipped else exp.get(dt, 0), site["documents"].get(dt, 0)
		extra = stale_info["by_doctype"].get(dt, 0)
		# a surplus that is exactly the stale imported rows is explained, not a mystery (the stale check below still fails)
		explained = not skipped and want != have and extra > 0 and have - want == extra
		rows_cmp.append({"doctype": dt, "expected": want, "on_site": have, "skipped": skipped, "stale": extra, "explained": explained})
	src_sum = checks.source_ratings(src)  # every old vote as stored
	plan_sum = checks.rating_checksum((d["person"].key, d["score"]) for d in kept.get("Studio Rating", []))
	site_sum = site["rating_checksum"]
	by_stage_exp = Counter(p["stage"] for p in kept.get("Studio Piece", []) if not p.get("archived"))
	exp_posts = Counter(d["status"] for d in kept.get("Social Post", []))
	exp_chan = Counter(d["studio_channel"] for d in kept.get("Social Post", []))
	hist = posted_history(built, export_dir, site["history"])
	checks_ = {
		# Studio Rule is compared by key (next check); Report and Decision come from the seed files
		"documents match the plan": all(r["skipped"] or r["expected"] == r["on_site"] or r["explained"] for r in rows_cmp),
		"rule keys are the app seed plus the old data": site["rule_keys"] == rules_exp["union"],
		# the plan holds every vote with a score of 1 to 5 whose person and item exist; the rest are listed problems
		# (on the real export the plan equals the source: 1,310 ratings)
		"rating checksum equals the source": {k: plan_sum[k] for k in ("count", "sum", "per_rater")}
		== {k: site_sum[k] for k in ("count", "sum", "per_rater")},
		"pieces per stage equal the plan": dict(by_stage_exp) == site["pieces_by_stage"],
		"posts per status equal the plan": dict(exp_posts) == site["posts_by_status"],
		"posts per channel equal the plan": dict(exp_chan) == site["posts_by_channel"],
		"posted history is carried": hist["on_site"] == hist["planned"],
		"no orphans": not any(site["orphans"].values()),
	}
	if stale_info["n"] is not None:
		checks_["no stale imported rows"] = stale_info["n"] == 0
	again = second_run_would_change(export_dir, legacy_media_prefix, seed_dir) if second_run else {"n": None, "why": "not asked", "by_doctype": {}}
	if again["n"] is not None:
		checks_["a second run would change nothing"] = again["n"] == 0
	failing = _failing(checks_)
	out = {
		"ok": not failing,
		"verdict": "PASS" if not failing else "FAIL: " + ", ".join(failing),
		"checks": checks_,
		"source_rows": source_counts(src),
		"documents": rows_cmp,
		"seed_note": seed_note,
		"rules": {"seed": rules_exp["seed"], "old": rules_exp["old"], "only_in_old": rules_exp["only_in_old"], "expected": len(rules_exp["union"]), "on_site": len(site["rule_keys"])},
		"posted_history": hist,
		"second_run": again,
		"stale_imported_rows": stale_info,
		"rating_checksum": {"source": src_sum, "plan": plan_sum, "site": site_sum},
		"pieces_by_stage": {"expected": dict(by_stage_exp), "site": site["pieces_by_stage"]},
		"posts_by_status": {"expected": dict(exp_posts), "site": site["posts_by_status"]},
		"posts_by_channel": {"expected": dict(exp_chan), "site": site["posts_by_channel"]},
		"versions_per_piece": site["versions_per_piece"],
		"media_by_storage": site["media_by_storage"],
		"orphans": site["orphans"],
		"problems": built.problems,
	}
	out["text"] = render(out)
	return out


def render(r: dict) -> str:
	L = [f"IMPORT VERIFICATION: {'ALL CHECKS PASS' if r['ok'] else 'CHECKS FAILED'}"]
	for k, v in r["checks"].items():
		L.append(f"  [{'ok' if v else 'FAIL'}] {k}")
	L += ["", "Documents (plan vs site)"]
	for x in r["documents"]:
		if x["skipped"]:
			L.append(f"  {x['doctype']:28s} {'-':>6} {x['on_site']:>6}   (not compared)")
			continue
		flag = "" if x["expected"] == x["on_site"] else (f"   <-- differs: {x['stale']} stale imported rows (run prune)" if x.get("explained") else "   <-- differs")
		L.append(f"  {x['doctype']:28s} {x['expected']:>6} {x['on_site']:>6}{flag}")
	if r.get("seed_note"):
		L.append("  " + r["seed_note"])
	ru, h = r["rules"], r["posted_history"]
	L += ["", f"Rules: the app's seed {ru['seed']} + {ru['only_in_old']} only in the old data (old data holds {ru['old']}) = {ru['expected']} expected, {ru['on_site']} on the site"]
	L += [f"posted history: {h['on_site']} of {h['total']} carried (the plan carries {h['planned']}; against {h['against']})"]
	again = r["second_run"]
	if again["n"] is None:
		L.append(f"second run would change: not checked ({again['why']})")
	else:
		L.append(f"second run would change: {again['n']} documents" + (f" ({again['by_doctype']})" if again["n"] else ""))
	st = r["stale_imported_rows"]
	if st["n"] is None:
		L.append(f"stale imported rows: not checked ({st['why']})")
	else:
		L.append(f"stale imported rows: {st['n']}" + (" (run prune)" if st["n"] else "") + (f" {st['by_doctype']}" if st["n"] else ""))
	rs, ss = r["rating_checksum"]["source"], r["rating_checksum"]["site"]
	ps = r["rating_checksum"]["plan"]
	L += ["", f"Ratings  source: {rs['count']} rows, sum {rs['sum']}   plan: {ps['count']} / {ps['sum']}   site: {ss['count']} rows, sum {ss['sum']}"]
	L.append("  per rater source " + ", ".join(f"{k} {v}" for k, v in rs["per_rater"].items()))
	L.append("  per rater site   " + ", ".join(f"{k} {v}" for k, v in ss["per_rater"].items()))
	L += ["", "Pieces per stage  plan: " + str(r["pieces_by_stage"]["expected"]), "                  site: " + str(r["pieces_by_stage"]["site"])]
	L += ["Posts per status  plan: " + str(r["posts_by_status"]["expected"]), "                  site: " + str(r["posts_by_status"]["site"])]
	L += ["Posts per channel plan: " + str(r["posts_by_channel"]["expected"]), "                  site: " + str(r["posts_by_channel"]["site"])]
	L += ["Versions per piece: " + str(r["versions_per_piece"]), "Media by storage: " + str(r["media_by_storage"])]
	L += ["", "Orphans"] + [f"  {k}: {v}" for k, v in r["orphans"].items()]
	by = Counter(p["code"] for p in r["problems"])
	L += ["", f"Problems from the transforms: {len(r['problems'])}"] + [f"  {k}: {v}" for k, v in by.most_common()]
	L += ["", r["verdict"]]
	return "\n".join(L)
