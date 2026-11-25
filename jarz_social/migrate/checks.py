"""Checksums shared by the plan CLI (source side) and ``verify`` (site side). Pure."""

from __future__ import annotations

from collections import Counter
from typing import Iterable


def rating_checksum(rows: Iterable[tuple[str, int]]) -> dict:
	"""``rows`` = (person key, score). Returns count, sum of scores and per-rater counts / sums."""
	n, total = 0, 0
	per, per_sum = Counter(), Counter()
	for person, score in rows:
		n += 1
		total += int(score)
		per[person] += 1
		per_sum[person] += int(score)
	return {"count": n, "sum": total, "per_rater": dict(sorted(per.items())), "per_rater_sum": dict(sorted(per_sum.items()))}


def source_ratings(src) -> dict:
	"""The checksum of the old ``votes`` table (all 1,310 rows, score as stored)."""
	return rating_checksum((r["k"], r["s"]) for r in src.rows("votes"))
