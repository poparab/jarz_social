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
from jarz_social.migrate.source import Export, source_counts

ALL = 0  # limit_page_length = 0 means no limit


def _rows(doctype: str, fields: list[str], filters=None) -> list:
	return frappe.get_all(doctype, filters=filters, fields=fields, limit_page_length=ALL)


def _count(doctype: str) -> int:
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
	return n


def report(export_dir: str, legacy_media_prefix: str | None = None) -> dict:
	src = Export(export_dir)
	built = transform.build_all(src, legacy_media_prefix)
	kept: dict[str, list[dict]] = {}
	for d in preflight.run(built.docs(), None).kept:  # what the importer inserts: rows it leaves out are not expected
		kept.setdefault(d["doctype"], []).append(d)
	exp = {dt: len(ds) for dt, ds in kept.items() if dt != "Comment"}
	site = site_numbers()
	rows_cmp = []
	for dt in transform.DOCTYPE_ORDER:
		if dt == "Comment":
			continue
		rows_cmp.append({"doctype": dt, "expected": exp.get(dt, 0), "on_site": site["documents"].get(dt, 0)})
	src_sum = checks.source_ratings(src)  # every old vote as stored
	plan_sum = checks.rating_checksum((d["person"].key, d["score"]) for d in kept.get("Studio Rating", []))
	site_sum = site["rating_checksum"]
	by_stage_exp = Counter(p["stage"] for p in kept.get("Studio Piece", []) if not p.get("archived"))
	exp_posts = Counter(d["status"] for d in kept.get("Social Post", []))
	exp_chan = Counter(d["studio_channel"] for d in kept.get("Social Post", []))
	checks_ = {
		"documents match the plan": all(  # the site also holds the rules the app seeds, so Studio Rule may be higher
			(r["on_site"] >= r["expected"]) if r["doctype"] == "Studio Rule" else r["expected"] == r["on_site"] for r in rows_cmp
		),
		# the plan holds every vote with a score of 1 to 5 whose person and item exist; the rest are listed problems
		# (on the real export the plan equals the source: 1,310 ratings)
		"rating checksum equals the source": {k: plan_sum[k] for k in ("count", "sum", "per_rater")}
		== {k: site_sum[k] for k in ("count", "sum", "per_rater")},
		"pieces per stage equal the plan": dict(by_stage_exp) == site["pieces_by_stage"],
		"posts per status equal the plan": dict(exp_posts) == site["posts_by_status"],
		"posts per channel equal the plan": dict(exp_chan) == site["posts_by_channel"],
		"no orphans": not any(site["orphans"].values()),
	}
	out = {
		"ok": all(checks_.values()),
		"checks": checks_,
		"source_rows": source_counts(src),
		"documents": rows_cmp,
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
		flag = "" if x["expected"] == x["on_site"] else "   <-- differs"
		L.append(f"  {x['doctype']:28s} {x['expected']:>6} {x['on_site']:>6}{flag}")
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
	return "\n".join(L)
