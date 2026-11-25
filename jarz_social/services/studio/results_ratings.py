"""``results.ratings`` (API_CONTRACT 3.13): the team's rating roll-up, ported from the old Results page.

Old source: ``sections/results/index.tsx`` + ``lib.ts`` + ``library/lib.ts voteStats``. The definitions, as the old
code has them (no rule in the Studio rule table covers them, so they are fixed here and returned in ``thresholds``):

* open pieces: the current version of a piece, open to rate, not hidden, the piece past Script and not archived
  (``derived.is_rateable_version``, the same set ``inbox.to_rate`` offers);
* ``required``: the people with ``must_rate``; ``min_ratings`` = max(1, min(3, number of required people));
* Ready to run: ``n >= min_ratings`` and average 4 or more, best first (more ratings first on a tie);
* Drop or rework: ``n >= min_ratings`` and average under 3, worst first;
* Team is split: ``n >= 2`` and spread (population sd) 1.2 or more, widest first;
* Team progress: each person, required ones first, and how many open pieces they rated (``rated``) and still have
  to rate (``left``);
* the ratings count and the comments are over every version, not only the open ones (as the old page counted).

The old "Voted before" block is not carried (a one-time migration view). Assets are not part of this roll-up.
One read of every version rating, one of the open versions, their pieces and the people; the summaries of the
pieces shown go through ``Loader.piece_summaries``.
"""

from __future__ import annotations

from jarz_social.services.studio import derived
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.lookups import bulk
from jarz_social.services.studio.ratings import rating_stats
from jarz_social.services.studio.timefmt import iso_dt
from jarz_social.services.studio.wire import piece as piece_wire

READY_AVG, DROP_AVG, SPLIT_SD, SPLIT_MIN_N = 4.0, 3.0, 1.2, 2
LIST_CAP, COMMENT_CAP = 25, 60
PERSON_FIELDS = ["person_key", "full_name", "must_rate", "enabled", "studio_role", "sort_order"]


def thresholds(required: int) -> dict:
	return {
		"ready_avg": READY_AVG,
		"drop_avg": DROP_AVG,
		"split_sd": SPLIT_SD,
		"split_min_n": SPLIT_MIN_N,
		"min_ratings": max(1, min(3, required)),
	}


def _team() -> tuple[list[dict], list[str]]:
	"""The people who rate (enabled, not a moderator), required ones first, each group in sort order; and the keys of
	the required ones."""
	rows = [
		r
		for r in get_all("Studio Person", fields=PERSON_FIELDS)
		if r.get("enabled", 1) and r.get("studio_role") != "Moderator"
	]
	rows.sort(key=lambda r: (0 if r.get("must_rate") else 1, r.get("sort_order") or 0, str(r.get("person_key"))))
	return rows, [r["person_key"] for r in rows if r.get("must_rate")]


def _open_versions() -> list[dict]:
	versions = get_all(
		"Studio Version",
		filters={"is_current": 1, "rating_open": 1, "hidden": ["!=", 1]},
		fields=["name", "piece", "is_current", "rating_open", "hidden"],
	)
	pieces = bulk("Studio Piece", [v["piece"] for v in versions], ["stage", "archived"])
	return [
		v
		for v in versions
		if (p := pieces.get(v["piece"])) and not p.get("archived") and derived.is_rateable_version(v, p.get("stage"))
	]


def _scored(score) -> int | None:
	try:
		n = int(score)
	except (TypeError, ValueError):
		return None
	return n if 1 <= n <= 5 else None


def compute() -> dict:
	"""The roll-up as plain data (version names, no wire)."""
	team, required = _team()
	open_names = {v["name"] for v in _open_versions()}
	rows = [
		r
		for r in get_all(
			"Studio Rating",
			filters={"version": ["is", "set"]},
			fields=["version", "person", "score", "comment", "rated_at"],
		)
		if _scored(r.get("score")) is not None
	]
	by_version: dict[str, list[dict]] = {}
	rated_by_person: dict[str, set[str]] = {}
	for r in rows:
		by_version.setdefault(r["version"], []).append(r)
		if r["version"] in open_names:
			rated_by_person.setdefault(r["person"], set()).add(r["version"])
	stats = {n: rating_stats(r["score"] for r in by_version.get(n, ())) for n in open_names}
	missing = {n: [k for k in required if n not in rated_by_person.get(k, ())] for n in open_names}
	floor = thresholds(len(required))["min_ratings"]
	scored = [n for n in sorted(open_names) if stats[n]["n"] > 0]
	ready = sorted(
		(n for n in scored if stats[n]["n"] >= floor and stats[n]["avg"] >= READY_AVG),
		key=lambda n: (-stats[n]["avg"], -stats[n]["n"], n),
	)
	split = sorted(
		(n for n in scored if stats[n]["n"] >= SPLIT_MIN_N and stats[n]["sd"] >= SPLIT_SD),
		key=lambda n: (-stats[n]["sd"], n),
	)
	drop = sorted(
		(n for n in scored if stats[n]["n"] >= floor and stats[n]["avg"] < DROP_AVG),
		key=lambda n: (stats[n]["avg"], n),
	)
	comments = sorted(
		(r for r in rows if str(r.get("comment") or "").strip()),
		key=lambda r: (str(r.get("rated_at") or ""), r["version"], r["person"]),
		reverse=True,
	)
	return {
		"required": required,
		"open": sorted(open_names),
		"fully": sum(1 for n in open_names if not missing[n]),
		"ratings": len(rows),
		"comments": comments,
		"ready": ready,
		"split": split,
		"drop": drop,
		"stats": stats,
		"missing": missing,
		"progress": [
			{
				"key": t["person_key"],
				"required": bool(t.get("must_rate")),
				"rated": len(rated_by_person.get(t["person_key"], ())),
			}
			for t in team
		],
	}


def ratings() -> dict:
	"""``RatingsRollup``."""
	data = compute()
	loader = Loader(memo=True)
	shown = {k: data[k][:LIST_CAP] for k in ("ready", "split", "drop")}
	latest = data["comments"][:COMMENT_CAP]
	version_names = sorted({n for names in shown.values() for n in names} | {r["version"] for r in latest})
	versions = bulk("Studio Version", version_names, ["piece"])
	piece_rows = bulk("Studio Piece", [v.get("piece") for v in versions.values()], piece_wire.PIECE_FIELDS)
	summaries = {w["id"]: w for w in loader.piece_summaries([piece_rows[n] for n in sorted(piece_rows)])}

	def summary(version):
		return summaries.get((versions.get(version) or {}).get("piece"))

	def rated(version):
		st = data["stats"][version]
		return {
			"piece": summary(version),
			"version_id": version,
			"n": st["n"],
			"avg": round(st["avg"], 2),
			"sd": round(st["sd"], 2),
			"waiting": loader.people.refs(data["missing"][version]),
		}

	def keep(names):
		return [x for x in (rated(n) for n in names) if x["piece"] is not None]

	total = len(data["open"])
	comments = [
		{
			"piece": summary(r["version"]),
			"version_id": r["version"],
			"person": loader.people.key(r["person"]),
			"score": _scored(r["score"]),
			"comment": str(r["comment"]).strip(),
			"at": iso_dt(r.get("rated_at")),
		}
		for r in latest
	]
	return {
		"open_count": total,
		"fully_rated": data["fully"],
		"required_count": len(data["required"]),
		"ratings_count": data["ratings"],
		"comments_count": len(data["comments"]),
		"thresholds": thresholds(len(data["required"])),
		"counts": {
			"ready_to_run": len(data["ready"]),
			"team_split": len(data["split"]),
			"drop_or_rework": len(data["drop"]),
		},
		"ready_to_run": keep(shown["ready"]),
		"team_split": keep(shown["split"]),
		"drop_or_rework": keep(shown["drop"]),
		"progress": [
			{
				"person": loader.people.key(p["key"]),
				"required": p["required"],
				"rated": p["rated"],
				"left": max(0, total - p["rated"]),
				"total": total,
			}
			for p in data["progress"]
		],
		"latest_comments": [c for c in comments if c["piece"] is not None],
	}
