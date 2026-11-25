"""Studio Rating (4.5) and the core Comment for old score-0 votes. Every rating arrives: nothing is merged or dropped
except a vote whose person or item does not exist (13.6), which is listed."""

from __future__ import annotations

from jarz_social.migrate.common import Problems, Ref, cairo_dt, cint, nn, text


def build(src, ctx) -> tuple[list[dict], list[dict]]:
	P = Problems()
	docs = []
	for r in src.rows("votes"):
		item, k = text(r.get("item")), text(r.get("k"))
		lid = f"{item}::{k}"
		if k not in ctx.people:
			P.add("votes", lid, "vote_person_missing", f"person {k!r} is not in people; vote skipped")
			continue
		tgt = ctx.item_target(item)
		if tgt is None:
			P.add("votes", lid, "vote_item_missing", f"item {item!r} does not exist; vote skipped")
			continue
		field, target = tgt
		s = cint(r.get("s"), -1)
		at = cairo_dt(r.get("t"))
		if s == 0:  # an old story-frame comment stored as a vote
			docs.append(
				{
					"doctype": "Comment",
					"legacy_id": lid,
					"comment_type": "Comment",
					"reference_doctype": "Studio Version" if field == "version" else "Studio Asset",
					"reference_name": target,
					"content": f"[{k}] {text(r.get('c'))}",
					"comment_email": "Administrator",
					"creation": at,
					"modified": at,
				}
			)
			continue
		if not 1 <= s <= 5:
			P.add("votes", lid, "vote_score_out_of_range", f"score {r.get('s')!r} is not 1 to 5; vote skipped")
			continue
		d = {
			"doctype": "Studio Rating",
			"legacy_id": lid,
			field: target,
			"person": Ref("Studio Person", k),
			"score": s,
			"comment": nn(text(r.get("c"))),
			"rated_at": at,
		}
		if at:
			d["creation"] = d["modified"] = at
		docs.append(d)
	return docs, P.items
