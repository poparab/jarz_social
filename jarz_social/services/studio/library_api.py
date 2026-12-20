"""``pieces.library`` (API_CONTRACT 1.14, restructure C 3.5): every finished piece in one list with usage flags.

A piece is in the Library once it has a version at or past review: stage In review, Approved, Scheduled, Posted or Read
(Rejected too, with ``include_rejected``). Paid only pieces are in it (the old organic default hid them). The flags
(posted, scheduled, in_ads, ran_before, ready, not_used) are derived (``usage.py``); a piece can carry several.

The count of each chip is taken with every filter applied except ``flag`` itself, so the chips read "if I pick this one,
this many" whatever chip is on. The read count is flat: one read each of the pieces, posts, versions, ads, then the page.
"""

from __future__ import annotations

from jarz_social.services.studio import content, derived, hide, paging, pieces_api, usage
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.services.studio.load import Loader, get_all
from jarz_social.services.studio.timefmt import iso_date
from jarz_social.services.studio.wire import piece as piece_wire

PIECE = pieces_api.PIECE
STAGES = ("In review", "Approved", "Scheduled", "Posted", "Read")
LANGS = ("ar", "en", "ar+en")  # the ``lang`` filter: equals the current version's ``langs`` (derived from its files)
SWEEP_FIELDS = ["name", "stage", "use", "format", "current_version", "modified", "title", "parked", "ad_decision"]
FLAGS = (*derived.USAGE_KEYS, "refused")  # contract 1.15: ``refused`` is the chip "Refused for ads" (Ali refused the creative)


def _choice(value, allowed, field):
	value = None if blank(value) else str(value).strip()
	if value is not None and value not in allowed:
		raise StudioValidationError(f"{field} must be one of: " + ", ".join(allowed) + ".", field=field)
	return value


def _flavour_names(flavour_id):
	linked = get_all("Studio Piece Flavour", filters={"flavour": flavour_id}, fields=["parent"], parent_doctype=PIECE)
	return sorted({r["parent"] for r in linked}) or ["-"]


def sweep(use=None, format=None, flavour_id=None, q=None, include_rejected=False, hidden=(), lang=None, campaign=None) -> list[dict]:
	"""Light piece rows of the Library, newest change first, with every filter but the usage flag applied."""
	stages = list(STAGES) + ([content.REJECTED] if include_rejected else [])
	filters: dict = {"archived": ["!=", 1], "stage": ["in", stages]}
	if use:
		filters["use"] = use
	if format:
		filters["format"] = format
	elif hidden:
		filters["format"] = ["not in", list(hidden)]
	if flavour_id:
		filters["name"] = ["in", _flavour_names(flavour_id)]
	if campaign:
		filters["campaign"] = str(campaign).strip()
	rows = get_all(PIECE, filters=filters, or_filters=pieces_api._or_filters(q), fields=SWEEP_FIELDS, order_by="modified desc")
	rows = [r for r in rows if r.get("stage") != content.REJECTED or r.get("current_version")]
	if lang:  # the language of the current version's files, as Studio Version.langs derives it
		versions = sorted({r["current_version"] for r in rows if r.get("current_version")})
		langs = {v["name"]: (v.get("langs") or "") for v in get_all("Studio Version", filters={"name": ["in", versions]}, fields=["name", "langs"])} if versions else {}
		rows = [r for r in rows if langs.get(r.get("current_version")) == lang]
	return sorted(rows, key=lambda r: (str(r.get("modified") or ""), r["name"]), reverse=True)


def snapshot(loader: Loader | None = None) -> dict:
	"""``{"all", "posted", ...}``: the Library chip counts with no other filter (``today.get``'s ``library_snapshot``)."""
	loader = loader or Loader(memo=True)
	rows = sweep()
	return counts_of(usage.load(rows, loader), len(rows))


def pipeline_counts(hidden=()) -> dict:
	"""``{stage: count}`` of the Make pipeline: every stage of the path with the number of pieces in it (parked pieces
	counted in the stage they are parked in, archived and Rejected pieces left out). Zero for a stage with none."""
	filters: dict = {"archived": ["!=", 1], "stage": ["!=", content.REJECTED]}
	if hidden:
		filters["format"] = ["not in", list(hidden)]
	out = {stage: 0 for stage in content.STAGES}
	for r in get_all(PIECE, filters=filters, fields=["stage"]):
		if r.get("stage") in out:
			out[r["stage"]] += 1
	return out


def counts_of(found: dict, total: int) -> dict:
	out = {"all": int(total)}
	for key in FLAGS:
		out[key] = sum(1 for v in found.values() if v["flags"][key])
	return out


def _row(summary, got) -> dict:
	return {
		"piece": summary,
		"usage_flags": got["flags"],
		"unused_since": iso_date(got["unused_since"]),
		"posted_at": got["posted_at"],
	}


def library(flag=None, use=None, format=None, flavour_id=None, q=None, after=None, limit=None, include_rejected=False, exclude_format=None, lang=None, campaign=None) -> dict:
	flag = _choice(flag, FLAGS, "flag")
	use = _choice(use, content.USES, "use")
	format = _choice(format, content.FORMATS, "format")
	lang = _choice(lang, LANGS, "lang")
	hidden = hide.parse(exclude_format)
	n = paging.clamp_limit(limit)
	rule_service.preload()
	loader = Loader(memo=True)
	rows = sweep(use, format, flavour_id, q, bool(include_rejected), hidden, lang, campaign)
	found = usage.load(rows, loader)
	counts = counts_of(found, len(rows))
	kept = [r for r in rows if flag is None or found[r["name"]]["flags"][flag]]
	start = 0
	if after:
		at, name = paging.decode_cursor(after)
		start = next((i for i, r in enumerate(kept) if (str(r.get("modified") or ""), r["name"]) < (at, name)), len(kept))
	page = kept[start : start + n]
	nxt = paging.encode_cursor(str(page[-1].get("modified") or ""), page[-1]["name"]) if start + n < len(kept) and page else None
	full = {
		r["name"]: r
		for r in get_all(PIECE, filters={"name": ["in", [r["name"] for r in page]]}, fields=piece_wire.PIECE_FIELDS)
	} if page else {}
	summaries = loader.piece_summaries([full[r["name"]] for r in page if r["name"] in full], with_paid=True)
	items = [_row(s, found[s["id"]]) for s in summaries]
	return {"items": items, "next": nxt, "counts": counts}
