"""Logic behind the ``results`` endpoint group (API_CONTRACT 3.13): the Sunday scorecard, 72-hour reads and the
by-piece and by-group views.

Reads come from ``Post Results`` (a person files the 72h one), ad numbers from ``Social Ad Daily``: nothing about
an ad is ever typed. The small query functions at the top are the only place those tables are read.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import frappe

from jarz_social.services.studio import actor, lookups, paging, results_rules
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio import scorecard as scorecard_rules
from jarz_social.services.studio.common import blank, to_date
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioNotFoundError,
	StudioNotPermittedError,
	StudioValidationError,
)
from jarz_social.services.studio.load import Loader
from jarz_social.services.studio.staleness import check_stale
from jarz_social.services.studio.timefmt import now_iso, parse_dt
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import results as wire

GROUPS = ("format", "persona", "situation", "layer", "flavour", "series")
SORTS = ("views", "hold3", "recent")
FORMAT_LABELS = {
	"reel": "Reels",
	"trial": "Trial reels",
	"static": "Statics",
	"carousel": "Carousels",
	"story": "Stories",
}
NONE_KEY, NONE_LABEL = "none", "Not set"

POST_FIELDS = [
	"name", "title", "status", "slot_time", "studio_piece", "studio_version", "studio_channel", "posting_mode",
	"assignee", "assignee_team", "moment", "caption_ready", "published_at", "ig_permalink", "fb_permalink",
	"modified", "reach", "views", "shares", "saves", "likes", "comments_count", "avg_watch_time_ms", "skip_rate",
	"shares_per_reach",
]  # fmt: skip
RESULT_FIELDS = [
	"name", "social_post", "pulled_at", "age_bucket", "reach", "views", "shares", "saves", "likes", "comments_count",
	"avg_watch_time_ms", "total_watch_time_ms", "skip_rate", "shares_per_reach", "fb_reach", "fb_views", "hold3_pct",
	"sends", "reel_len_s", "entered_by", "source",
]  # fmt: skip
AD_FIELDS = ["name", "ad_name", "piece", "round", "social_ad", "state", "archived"]
READ_DEFAULT_OFFSET = 3


def _roles() -> list[str]:
	return actor.user_roles()


def _now() -> datetime:
	return parse_dt(now_iso())


def _today() -> date:
	return rule_service.today_cairo()


def _manager(roles) -> bool:
	return actor.is_founder(roles) or "Studio Marketing Lead" in set(roles or ())


# ---- small queries over Post Results and Social Ad Daily -------------------------------------


def published_posts(date_from=None, date_to=None, piece_names=None) -> list[dict]:
	"""Published Social Posts of a Studio piece with a slot in the window, oldest slot first."""
	filters = [["status", "=", "Published"], ["studio_piece", "is", "set"]]
	if date_from:
		filters.append(["slot_time", ">=", datetime.combine(date_from, datetime.min.time())])
	if date_to:
		filters.append(["slot_time", "<", datetime.combine(date_to + timedelta(days=1), datetime.min.time())])
	if piece_names is not None:
		filters.append(["studio_piece", "in", list(piece_names)])
	return frappe.get_all(
		"Social Post",
		filters=filters,
		fields=POST_FIELDS,
		order_by="slot_time asc, name asc",
		limit_page_length=0,
	)


def read_rows(post_names) -> dict:
	"""``{post: Post Results row}`` of the filed 72-hour reads."""
	post_names = sorted({p for p in post_names if p})
	if not post_names:
		return {}
	rows = frappe.get_all(
		"Post Results",
		filters=[["social_post", "in", post_names], ["age_bucket", "=", "72h"]],
		fields=RESULT_FIELDS,
		order_by="pulled_at desc",
		limit_page_length=0,
	)
	out = {}
	for r in rows:
		out.setdefault(r["social_post"], r)
	return out


def ad_rows(piece_names) -> list[dict]:
	"""The live Studio Ad rows of the pieces."""
	piece_names = sorted({p for p in piece_names if p})
	if not piece_names:
		return []
	return frappe.get_all(
		"Studio Ad",
		filters=[["piece", "in", piece_names], ["archived", "=", 0]],
		fields=AD_FIELDS,
		order_by="name asc",
		limit_page_length=0,
	)


def ad_totals(date_from=None, date_to=None, social_ads=None) -> dict:
	"""``{social_ad: {spend, purchases}}`` summed from Social Ad Daily over the window."""
	filters = []
	if date_from:
		filters.append(["date", ">=", date_from])
	if date_to:
		filters.append(["date", "<=", date_to])
	if social_ads is not None:
		social_ads = sorted({a for a in social_ads if a})
		if not social_ads:
			return {}
		filters.append(["social_ad", "in", social_ads])
	rows = frappe.get_all(
		"Social Ad Daily", filters=filters, fields=["social_ad", "spend", "purchases"], limit_page_length=0
	)
	out: dict = {}
	for r in rows:
		if not r.get("social_ad"):
			continue
		t = out.setdefault(r["social_ad"], {"spend": 0.0, "purchases": 0})
		t["spend"] += float(r.get("spend") or 0)
		t["purchases"] += int(r.get("purchases") or 0)
	return out


def _read_offset() -> int:
	try:
		return int(rule_service.get_rule("read_72h_offset"))
	except Exception:
		return READ_DEFAULT_OFFSET


def _slot_date(post) -> date | None:
	return to_date(post.get("slot_time"))


def _read_wire(post, row, offset, today) -> dict:
	slot = _slot_date(post)
	opens = results_rules.read_opens_on(slot, offset) if slot else None
	due = bool(opens and today >= opens and post.get("status") == "Published")
	return wire.read(post["name"], post.get("studio_piece") or "", row, opens, due)


# ---- scorecard -------------------------------------------------------------------------------


def _rule_line(spec):
	line = spec[4]
	if line is None or isinstance(line, float):
		return line
	try:
		return float(rule_service.get_rule(line))
	except Exception:
		return None


def _scorecard_row(week_start) -> dict:
	fields = wire.SCORECARD_FIELDS
	if week_start:
		rows = frappe.get_all(
			"Studio Scorecard", filters={"week_start": week_start}, fields=list(fields), limit_page_length=1
		)
	else:
		rows = frappe.get_all(
			"Studio Scorecard", fields=list(fields), order_by="week_start desc", limit_page_length=1
		)
	if not rows:
		raise StudioNotFoundError("There is no scorecard for that week yet.")
	return rows[0]


def _scorecard_wire(row) -> dict:
	lines = frappe.get_all(
		"Studio Scorecard Line",
		filters={"parent": row["name"], "parenttype": "Studio Scorecard"},
		fields=["label", "value", "source", "added_by", "at", "idx"],
		parent_doctype="Studio Scorecard",
		order_by="idx asc",
		limit_page_length=0,
	)
	people = lookups.person_refs([ln.get("added_by") for ln in lines] + [row.get("reviewed_by")])
	built = [wire.scorecard_line(ln, people.get(ln.get("added_by"))) for ln in lines]
	rule_lines = {spec[0]: _rule_line(spec) for spec in wire.NUMBERS}
	return wire.scorecard(row, built, rule_lines, people.get(row.get("reviewed_by")), _roles())


def scorecard(week_start=None) -> dict:
	return _scorecard_wire(_scorecard_row(week_start))


def scorecard_note(week_start, review_notes, actions_agreed, line, mark_reviewed, base_modified=None) -> dict:
	if week_start is None:
		raise StudioValidationError("week_start is needed.", field="week_start")
	problem = scorecard_rules.check_week(week_start)
	if problem:
		raise StudioValidationError(problem, field="week_start")
	row = _scorecard_row(week_start)
	if all(v is None for v in (review_notes, actions_agreed, line)) and not mark_reviewed:
		raise StudioValidationError("Add a review note, an agreed action, a line, or mark the week reviewed.")
	if line is not None:
		if not isinstance(line, dict) or blank(line.get("label")):
			raise StudioValidationError("A line needs a label and a value.", field="line")
		if blank(line.get("value")):
			raise StudioValidationError("A line needs a label and a value.", field="line")
	roles = _roles()
	changed = set()
	if review_notes is not None:
		changed.add("review_notes")
	if actions_agreed is not None:
		changed.add("actions_agreed")
	if mark_reviewed:
		changed |= {"status", "reviewed_by", "reviewed_at"}
	if line is not None:
		changed.add("lines")
	if scorecard_rules.disallowed_changes(changed, roles):
		raise StudioNotPermittedError(
			"Only the founder and the marketing lead can write the review. Add a line of your own instead."
		)
	me = actor.person_for_user()
	if mark_reviewed:
		message = scorecard_rules.check_review_actor(row.get("status"), "Reviewed", roles)
		if message:
			raise StudioNotPermittedError(message)
		if blank(me) and row.get("status") != "Reviewed":
			raise StudioValidationError(
				"Your login is not linked to a person in Studio, so the review cannot be signed.",
				field="mark_reviewed",
			)
	check_stale(row.get("modified"), base_modified, lambda: _scorecard_wire(row))
	doc = frappe.get_doc("Studio Scorecard", row["name"])
	if review_notes is not None:
		doc.review_notes = None if blank(review_notes) else str(review_notes).strip()
	if actions_agreed is not None:
		doc.actions_agreed = None if blank(actions_agreed) else str(actions_agreed).strip()
	if line is not None:
		doc.append(
			"lines",
			{
				"label": str(line["label"]).strip(),
				"value": str(line["value"]).strip(),
				"source": "person",
				"added_by": me,
				"at": _now(),
			},
		)
	if mark_reviewed and row.get("status") != "Reviewed":
		doc.status = "Reviewed"
		doc.reviewed_by = me
		doc.reviewed_at = _now()
	doc.save(ignore_permissions=True)
	return _scorecard_wire(_scorecard_row(week_start))


# ---- read_set --------------------------------------------------------------------------------

_HAND_FIELDS = (
	"hold3_pct", "views", "reach", "sends", "shares", "likes", "comments_count", "saves", "avg_watch_s", "reel_len_s",
)  # fmt: skip
_PREFILL = (
	"reach",
	"views",
	"shares",
	"saves",
	"likes",
	"comments_count",
	"avg_watch_time_ms",
	"skip_rate",
	"shares_per_reach",
)


def _rule_error(message: str):
	"""The contract error for one message of ``results_72h_errors``."""
	if "already has" in message:
		return None
	field = "post_id"
	if "opens on" in message:
		field = "bucket"
	elif "3-second" in message:
		field = "hold3_pct"
	return StudioValidationError(message, field=field)


def read_set(post_id, bucket, sent) -> dict:
	"""File the 72-hour read of a post. Numbers the API already holds on the post are carried over; the person adds the rest."""
	if blank(post_id):
		raise StudioValidationError("post_id is needed.", field="post_id")
	bucket = (bucket or "72h").strip()
	if bucket != "72h":
		raise StudioValidationError("Only the 72-hour read is filed by hand.", field="bucket")
	posts = frappe.get_all(
		"Social Post", filters={"name": str(post_id).strip()}, fields=POST_FIELDS, limit_page_length=1
	)
	if not posts:
		raise StudioNotFoundError()
	post = posts[0]
	existing = read_rows([post["name"]]).get(post["name"])
	offset = _read_offset()
	today = _today()
	values = {k: post.get(k) for k in _PREFILL}
	for key in (
		"hold3_pct",
		"views",
		"reach",
		"sends",
		"shares",
		"likes",
		"comments_count",
		"saves",
		"reel_len_s",
	):
		if sent.get(key) is not None:
			values[key] = sent[key]
	if sent.get("avg_watch_s") is not None:
		values["avg_watch_time_ms"] = int(round(float(sent["avg_watch_s"]) * 1000))
	errors = results_rules.results_72h_errors(
		age_bucket="72h",
		post_status=post.get("status"),
		hold3_pct=values.get("hold3_pct"),
		slot_date=_slot_date(post),
		today=today,
		other_72h_rows=1 if existing else 0,
		offset_days=offset,
	)
	for message in errors:
		refusal = _rule_error(message)
		if refusal is not None:
			raise refusal
	if errors:
		raise StudioAlreadyDoneError(_read_wire(post, existing, offset, today))
	me = actor.person_for_user()
	for key in ("hold3_pct", "reel_len_s"):
		if values.get(key) is not None:
			values[key] = float(values[key])
	doc = frappe.get_doc(
		{
			"doctype": "Post Results",
			"social_post": post["name"],
			"age_bucket": "72h",
			"pulled_at": _now(),
			"source": "hand",
			"entered_by": me or frappe.session.user,
			**{k: v for k, v in values.items() if v is not None},
		}
	)
	doc.insert(ignore_permissions=True)
	return _read_wire(post, read_rows([post["name"]]).get(post["name"]), offset, today)


# ---- by_piece and summary --------------------------------------------------------------------


def _piece_rows(names, filters=None) -> dict:
	names = sorted({n for n in names if n})
	if not names:
		return {}
	rows = frappe.get_all(
		"Studio Piece",
		filters=[["name", "in", names], *(filters or [])],
		fields=piece_wire.PIECE_FIELDS,
		limit_page_length=0,
	)
	return {r["name"]: r for r in rows}


def _summaries(pieces, loader) -> dict:
	"""``{piece name: PieceSummary}``: the content group's serializer (``Loader.piece_summaries``)."""
	rows = list(pieces)
	return {r["name"]: w for r, w in zip(rows, loader.piece_summaries(rows), strict=True)}


def _post_wires(posts, loader) -> dict:
	"""``{post name: PostSummary}``: the content group's serializer (``Loader.post_summaries``)."""
	rows = list(posts)
	return {r["name"]: w for r, w in zip(rows, loader.post_summaries(rows), strict=True)}


def _best(reads, key):
	values = [r[key] for r in reads if r.get(key) is not None]
	return max(values) if values else None


def by_piece(date_from, date_to, fmt, persona, layer, sort, limit, after) -> dict:
	sort = (sort or "recent").strip().lower()
	if sort not in SORTS:
		raise StudioValidationError("sort must be views, hold3 or recent.", field="sort")
	n = paging.clamp_limit(limit)
	rule_service.preload()
	roles = _roles()
	posts = published_posts(date_from, date_to)
	extra = [
		[k, "=", v] for k, v in (("format", fmt), ("persona", persona), ("layer", layer)) if not blank(v)
	]
	piece_rows = _piece_rows([p["studio_piece"] for p in posts], extra)
	posts = [p for p in posts if p["studio_piece"] in piece_rows]
	results = read_rows([p["name"] for p in posts])
	offset, today = _read_offset(), _today()
	entries = {}
	for p in posts:
		e = entries.setdefault(p["studio_piece"], {"posts": [], "reads": [], "latest": ""})
		e["posts"].append(p)
		e["reads"].append(_read_wire(p, results.get(p["name"]), offset, today))
		e["latest"] = max(e["latest"], str(p.get("slot_time") or ""))
	for e in entries.values():
		filed = [r for r in e["reads"] if r["filed"]]
		e["best_views"], e["best_hold3"] = _best(filed, "views"), _best(filed, "hold3_pct")

	def order(name):
		e = entries[name]
		if sort == "views":
			return (e["best_views"] is None, -(e["best_views"] or 0), name)
		if sort == "hold3":
			return (e["best_hold3"] is None, -(e["best_hold3"] or 0), name)
		return (0, e["latest"], name)

	names = sorted(entries, key=order, reverse=(sort == "recent"))
	start = 0
	if after:
		value, last = paging.decode_cursor(after)
		start = names.index(last) + 1 if last in names else _int_or_zero(value) + 1
	page = names[start : start + n]
	more = start + n < len(names)
	nxt = paging.encode_cursor(start + len(page) - 1, page[-1]) if more and page else None
	page_posts = [p for name in page for p in entries[name]["posts"]]
	loader = Loader(roles=roles, memo=True)  # one loader for both: people, files and verdicts are read once
	loader.seed_bulk("Studio Piece", piece_wire.PIECE_FIELDS, [piece_rows[name] for name in page])
	summaries = _summaries([piece_rows[name] for name in page], loader)
	post_wires = _post_wires(page_posts, loader)
	ads = ad_rows(page)
	rounds = lookups.bulk("Studio Round", [a.get("round") for a in ads], ["name", "round_code"])
	ads_by = {}
	for a in ads:
		code = (rounds.get(a.get("round")) or {}).get("round_code")
		ads_by.setdefault(a["piece"], []).append(wire.ad_brief(a, code))
	items = [
		wire.piece_result(
			summaries[name],
			[post_wires[p["name"]] for p in entries[name]["posts"]],
			entries[name]["reads"],
			ads_by.get(name, []),
			entries[name]["best_views"],
			entries[name]["best_hold3"],
		)
		for name in page
	]
	return {"items": items, "next": nxt}


def _int_or_zero(value) -> int:
	try:
		return int(value)
	except (TypeError, ValueError):
		return 0


def _group_keys(piece, group_by, flavour_names) -> list[tuple[str, str]]:
	"""The ``(key, label)`` groups one piece belongs to."""
	if group_by == "flavour":
		return flavour_names.get(piece["name"]) or [(NONE_KEY, NONE_LABEL)]
	value = piece.get(group_by)
	if blank(value):
		return [(NONE_KEY, NONE_LABEL)]
	label = FORMAT_LABELS.get(value, value) if group_by == "format" else value
	return [(str(value), label)]


def summary(date_from, date_to, group_by) -> dict:
	if date_from is None:
		raise StudioValidationError("from is needed.", field="from")
	if date_to is None:
		raise StudioValidationError("to is needed.", field="to")
	if date_to < date_from:
		raise StudioValidationError("to must not be before from.", field="to")
	if group_by not in GROUPS:
		raise StudioValidationError("group_by must be one of: " + ", ".join(GROUPS) + ".", field="group_by")
	posts = published_posts(date_from, date_to)
	totals = ad_totals(date_from, date_to)
	all_ads = [a for a in _ads_of_social(totals)]
	piece_names = {p["studio_piece"] for p in posts} | {a["piece"] for a in all_ads if a.get("piece")}
	pieces = _piece_rows(piece_names)
	results = read_rows([p["name"] for p in posts])
	flavour_names = {}
	if group_by == "flavour":
		links = (
			frappe.get_all(
				"Studio Piece Flavour",
				filters={"parent": ["in", sorted(pieces)], "parenttype": "Studio Piece"},
				fields=["parent", "flavour"],
				parent_doctype="Studio Piece",
				limit_page_length=0,
			)
			if pieces
			else []
		)
		flavours = lookups.bulk(
			"Studio Flavour", [ln["flavour"] for ln in links], ["name", "flavour_id", "flavour_name"]
		)
		for ln in links:
			f = flavours.get(ln["flavour"])
			if f:
				flavour_names.setdefault(ln["parent"], []).append(
					(f.get("flavour_id") or f["name"], f.get("flavour_name") or f["name"])
				)
	groups: dict = {}

	def group(key, label):
		return groups.setdefault(
			key,
			{
				"label": label,
				"pieces": set(),
				"posts": 0,
				"reads": [],
				"ads": 0,
				"spend": 0.0,
				"purchases": 0,
			},
		)

	for piece in pieces.values():
		for key, label in _group_keys(piece, group_by, flavour_names):
			group(key, label)["pieces"].add(piece["name"])
	for p in posts:
		piece = pieces.get(p["studio_piece"])
		if not piece:
			continue
		for key, label in _group_keys(piece, group_by, flavour_names):
			g = group(key, label)
			g["posts"] += 1
			row = results.get(p["name"])
			if row is not None:
				g["reads"].append(row)
	for a in all_ads:
		piece = pieces.get(a.get("piece"))
		if not piece:
			continue
		t = totals.get(a.get("social_ad"), {"spend": 0.0, "purchases": 0})
		for key, label in _group_keys(piece, group_by, flavour_names):
			g = group(key, label)
			g["ads"] += 1
			g["spend"] += t["spend"]
			g["purchases"] += t["purchases"]
	built = []
	for key, g in groups.items():
		views = [float(r["views"]) for r in g["reads"] if r.get("views") is not None]
		holds = [float(r["hold3_pct"]) for r in g["reads"] if r.get("hold3_pct") is not None]
		built.append(
			wire.result_group(
				key,
				g["label"],
				len(g["pieces"]),
				g["posts"],
				len(g["reads"]),
				round(sum(views) / len(views), 1) if views else None,
				round(sum(holds) / len(holds), 1) if holds else None,
				g["ads"],
				g["spend"],
				g["purchases"],
			)
		)
	built.sort(key=lambda x: (-x["pieces"], x["key"]))
	return wire.result_summary(date_from, date_to, group_by, built)


def _ads_of_social(totals) -> list[dict]:
	"""The Studio Ads whose Social Ad spent in the window."""
	if not totals:
		return []
	return frappe.get_all(
		"Studio Ad",
		filters=[["social_ad", "in", sorted(totals)], ["archived", "=", 0]],
		fields=AD_FIELDS,
		limit_page_length=0,
	)
