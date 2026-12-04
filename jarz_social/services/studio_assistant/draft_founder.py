"""Phase 3: the founder's decisions by voice. Founder only (the endpoints' own role lists decide), and every one of them
needs a second explicit confirmation: the card is shown with ``confirmed_twice: false`` and ``plan`` refuses until the
app sends it back as ``true``.

``approve`` / ``send_back`` carry the version's ``base_modified`` from the moment the card was made: if the version was
changed since, the Studio answers STALE and the request ends Failed with a plain message (the founder looks again).
The card carries what the founder decides on: the cut's thumbnail or video link and its review state.
"""

from __future__ import annotations

from typing import Any

import frappe

from jarz_social.services.studio import lookups, paid_api
from jarz_social.services.studio_assistant import draft as d
from jarz_social.services.studio_assistant import schema as sc
from jarz_social.services.studio_assistant.draft_work import bag, enum_of, iso, need
from jarz_social.services.studio_assistant.lines import T

PAID_OPS = ("queue_add", "queue_remove", "set_state")
AD_STATES = tuple(s for s in paid_api.SETTABLE_STATES if s)


def _meta(draft: dict[str, Any]) -> dict[str, Any]:
	return {**draft, "second_confirm": True, "confirmed_twice": False}


def second_confirmed(data: dict[str, Any]) -> None:
	"""The app's second explicit tap: nothing of phase 3 posts without it."""
	if data.get("confirmed_twice") is not True:
		raise d.DraftInvalid(T("second_confirm"), "confirmed_twice")


def version_card(version_id: str) -> dict[str, Any]:
	"""What the founder decides on: the piece, the cut's thumbnail / video link, its review state and ``modified``."""
	row = frappe.db.get_value(
		"Studio Version", version_id, ["piece", "modified", "review_outcome", "review_reason", "is_current", "kind"], as_dict=True
	) or {}
	piece = frappe.db.get_value("Studio Piece", row.get("piece"), ["title", "stage"], as_dict=True) if row.get("piece") else None
	media = lookups.child_rows("Studio Version Media", "Studio Version", [version_id], ["media"]).get(version_id) or []
	thumb = video = None
	for m in media:
		info = frappe.db.get_value("Studio Media", m.get("media"), ["kind", "thumb_url", "poster_url", "cdn_url", "feed_url"], as_dict=True) or {}
		thumb = thumb or info.get("thumb_url") or info.get("poster_url")
		if not video and (info.get("kind") == "video" or row.get("kind") == "video"):
			video = info.get("feed_url") or info.get("cdn_url")
	stage = (piece or {}).get("stage")
	outcome = row.get("review_outcome") or ""
	state = outcome or ("waiting" if stage == "In review" and row.get("is_current") else "not_in_review")
	return {
		"version_id": version_id,
		"piece_id": row.get("piece"),
		"piece_title": (piece or {}).get("title"),
		"stage": stage,
		"thumb": thumb,
		"video_url": video,
		"review_state": state,
		"review_reason": row.get("review_reason") or None,
		"base_modified": iso(row.get("modified")),
	}


def _version_of(said: Any, ctx: dict[str, Any], warnings: list[str], asks: list[str]) -> str | None:
	"""A version id from a version id, a piece id or the piece's words: the founder's waiting list first, then any piece."""
	raw = str(said or "").strip()
	if not raw:
		return None
	waiting = ((ctx.get("founder") or {}).get("waiting")) or []
	for v in waiting:
		if raw.lower() in (str(v["id"]).lower(), str(v["piece"]).lower()):
			return v["id"]
	hit, candidates = d.match_item(raw, [{"id": v["id"], "title": v["title"], "title_ar": v["title_ar"]} for v in waiting], ("title", "title_ar"))
	if hit:
		return hit
	if candidates:
		asks.append(T("which_one", what=T("w_version"), options=T("or").join(f"«{c['title']}»" for c in candidates)))
		return None
	piece = d._pick(raw, ctx.get("pieces") or [], ("title", "title_ar"), warnings, asks, T("w_piece"))
	return (piece or {}).get("current_version") or None


def _build_review(kind: str, act: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	version = _version_of(act.get("target") or act.get("piece"), ctx, warnings, asks)
	card = version_card(version) if version else {}
	reason = d.long_text_of(act.get("reason") or act.get("body"), 500)
	if version and card.get("review_state") != "waiting":
		warnings.append(T("not_waiting", state=card.get("review_state") or ""))
	draft = _meta({**card, "version_id": version, "reason": reason if kind == "send_back" else None})
	if not version and not asks and not warnings:
		asks.append(T("ask_version_which"))
	if kind == "send_back" and not reason:
		asks.append(T("ask_fix_reason"))
	return d._out(kind, draft, warnings, asks, act)


def build_approve(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	return _build_review("approve", act, ctx)


def build_send_back(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	return _build_review("send_back", act, ctx)


def _review_base(data: dict[str, Any]) -> tuple[str, str]:
	"""``(version id, base_modified)``: the base is mandatory, it is what makes a changed version STALE."""
	version = str(data.get("version_id") or "").strip()
	if not version or not frappe.db.exists("Studio Version", version):
		raise d.DraftInvalid(T("pick_version"), "version_id")
	base = iso(data.get("base_modified"))
	if not base:
		raise d.DraftInvalid(T("base_needed"), "base_modified")
	return version, base


def plan_approve(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	second_confirmed(data)
	version, base = _review_base(data)
	return [d.step("versions.approve", str(data.get("piece_title") or version)[:80], version_id=version, base_modified=base)]


def plan_send_back(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	second_confirmed(data)
	version, base = _review_base(data)
	reason = d._clean(data.get("reason"), 500, "reason", need=True, long=True)
	return [d.step("versions.fix", str(data.get("piece_title") or version)[:80], version_id=version, reason=reason, base_modified=base)]


# ---- decide ----------------------------------------------------------------------------------


def build_decide(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	decisions = ((ctx.get("founder") or {}).get("decisions")) or []
	found = d._pick(act.get("target"), [{**x, "title": x["question"]} for x in decisions], ("question",), warnings, asks, T("w_decision"))
	if not found and not act.get("target") and len(decisions) == 1:
		found = {**decisions[0], "title": decisions[0]["question"]}
	options = (found or {}).get("options") or []
	is_text = bool(found) and (found.get("kind") == "Text" or not options)
	index = None
	if found and not is_text:
		try:
			number = int(float(act.get("option") or 0))
		except (TypeError, ValueError):
			number = 0
		if 1 <= number <= len(options):
			index = number
		elif act.get("body"):
			hit, cands = d.match_item(act.get("body"), [{"id": str(o["index"]), "label": o["label"]} for o in options], ("label",))
			index = int(hit) if hit else None
			if cands and not hit:
				asks.append(T("which_one", what=T("w_option"), options=T("or").join(f"«{c['label']}»" for c in cands)))
		if number and not index:
			warnings.append(T("option_range", n=len(options)))
	text = d.long_text_of(act.get("body"), 1500) if is_text else None
	draft = _meta(
		{
			"decision_id": found["id"] if found else None,
			"question": found["question"] if found else None,
			"answer_kind": "Text" if is_text else "Option",
			"options": options,
			"option_index": index,
			"text": text,
			"note": d.long_text_of(act.get("reason"), 500) if not is_text else None,
		}
	)
	if not found and not asks and not warnings:
		asks.append(T("ask_decision_which"))
	if found and not is_text and not index and not asks:
		asks.append(T("ask_option_which"))
	if found and is_text and not text:
		asks.append(T("ask_answer_text"))
	return d._out("decide", draft, warnings, asks, act)


def plan_decide(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	second_confirmed(data)
	decision = str(data.get("decision_id") or "").strip()
	row = frappe.db.get_value("Studio Decision", decision, ["status", "answer_kind", "question"], as_dict=True) if decision else None
	if not row:
		raise d.DraftInvalid(T("pick_decision"), "decision_id")
	if row.get("status") != "Open":
		raise d.DraftInvalid(T("decision_closed"), "decision_id")
	options = lookups.child_rows("Studio Decision Option", "Studio Decision", [decision], ["label"]).get(decision) or []
	label = str(row.get("question") or decision)[:80]
	if row.get("answer_kind") == "Text" or not options:
		text = d._clean(data.get("text"), 1500, "text", need=True, long=True)
		return [d.step("decisions.answer", label, decision_id=decision, text=text)]
	try:
		index = int(float(data.get("option_index") or 0))
	except (TypeError, ValueError):
		index = 0
	if not 1 <= index <= len(options):
		raise d.DraftInvalid(T("option_range", n=len(options)), "option_index")
	kw: dict[str, Any] = {"decision_id": decision, "option_index": index}
	note = d._clean(data.get("note"), 500, "note", long=True)
	if note:
		kw["note"] = note
	return [d.step("decisions.answer", label, **kw)]


# ---- ideas -----------------------------------------------------------------------------------


def _idea_of(act: dict[str, Any], ctx: dict[str, Any], warnings: list[str], asks: list[str]) -> dict[str, Any] | None:
	ideas = ((ctx.get("founder") or {}).get("ideas")) or []
	return d._pick(act.get("target"), ideas, ("title", "title_ar", "hook"), warnings, asks, T("w_idea"))


def build_idea_keep(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	idea = _idea_of(act, ctx, warnings, asks)
	who = d._person(act.get("person"), ctx, warnings, asks, T("w_owner")) if act.get("person") else None
	draft = _meta({"idea_id": idea["id"] if idea else None, "idea_title": idea["title"] if idea else None, "assignee": who})
	if not idea and not asks and not warnings:
		asks.append(T("ask_idea_which"))
	return d._out("idea_keep", draft, warnings, asks, act)


def plan_idea_keep(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	second_confirmed(data)
	idea = d._exists("Studio Idea", data.get("idea_id"))
	if not idea:
		raise d.DraftInvalid(T("pick_idea"), "idea_id")
	kw: dict[str, Any] = {"idea_id": str(data["idea_id"])}
	who = d._person_ok(data.get("assignee"), "assignee")
	if who:
		kw["assignee"] = who
	return [d.step("ideas.keep", str(data.get("idea_title") or data["idea_id"])[:80], **kw)]


def build_idea_drop(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	idea = _idea_of(act, ctx, warnings, asks)
	reason = d.long_text_of(act.get("reason") or act.get("body"), 500)
	draft = _meta({"idea_id": idea["id"] if idea else None, "idea_title": idea["title"] if idea else None, "reason": reason})
	if not idea and not asks and not warnings:
		asks.append(T("ask_idea_which"))
	if idea and not reason:
		asks.append(T("ask_drop_why"))
	return d._out("idea_drop", draft, warnings, asks, act)


def plan_idea_drop(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	second_confirmed(data)
	if not d._exists("Studio Idea", data.get("idea_id")):
		raise d.DraftInvalid(T("pick_idea"), "idea_id")
	reason = d._clean(data.get("reason"), 500, "reason", need=True, long=True)
	return [d.step("ideas.drop", str(data.get("idea_title") or data["idea_id"])[:80], idea_id=str(data["idea_id"]), reason=reason)]


# ---- paid ------------------------------------------------------------------------------------


def _ad_of(said: Any, ctx: dict[str, Any], warnings: list[str], asks: list[str]) -> dict[str, Any] | None:
	raw = str(said or "").strip()
	if not raw:
		return None
	if frappe.db.exists("Studio Ad", raw):  # any ad, not only the queued ones the catalog lists
		return {"id": raw, "title": frappe.db.get_value("Studio Ad", raw, "ad_name") or raw}
	ads = ((ctx.get("founder") or {}).get("ads")) or []
	return d._pick(raw, ads, ("title", "piece"), warnings, asks, T("w_ad"))


def build_paid(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	b = bag(act)
	op = enum_of(b.get("op"), PAID_OPS, warnings, "op")
	draft: dict[str, Any] = {"op": op, "version_id": None, "ad_id": None, "ad_title": None, "piece_title": None, "state": None, "round_code": None, "note": d.long_text_of(b.get("note"), 500), "base_modified": None}
	if op == "queue_add":
		version = _version_of(act.get("target") or act.get("piece"), ctx, warnings, asks)
		card = version_card(version) if version else {}
		draft.update(version_id=version, piece_title=card.get("piece_title"), thumb=card.get("thumb"), review_state=card.get("review_state"))
		if not version and not asks and not warnings:
			asks.append(T("ask_version_which"))
	elif op in ("queue_remove", "set_state"):
		ad = _ad_of(act.get("target"), ctx, warnings, asks)
		draft.update(ad_id=ad["id"] if ad else None, ad_title=ad["title"] if ad else None)
		if ad:
			draft["base_modified"] = iso(frappe.db.get_value("Studio Ad", ad["id"], "modified"))
		if not ad and not asks and not warnings:
			asks.append(T("ask_ad_which"))
		if op == "set_state":
			draft["state"] = enum_of(b.get("state"), AD_STATES, warnings, "state")
			draft["round_code"] = d.text_of(b.get("round"), 40)
			if not draft["state"] and not draft["round_code"] and not draft["note"] and not warnings:
				asks.append(T("ask_ad_state"))
	elif not warnings:
		asks.append(T("ask_paid_op"))
	return d._out("paid", _meta(draft), warnings, asks, act)


def plan_paid(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	second_confirmed(data)
	op = str(data.get("op") or "")
	if op not in PAID_OPS:
		raise d.DraftInvalid(T("ask_paid_op"), "op")
	note = d._clean(data.get("note"), 500, "note", long=True)
	if op == "queue_add":
		need(allowed, "paid.queue_add")
		version = str(data.get("version_id") or "").strip()
		if not version or not frappe.db.exists("Studio Version", version):
			raise d.DraftInvalid(T("pick_version"), "version_id")
		return [d.step("paid.queue_add", str(data.get("piece_title") or version)[:80], **{"version_id": version, **({"note": note} if note else {})})]
	ad = str(data.get("ad_id") or "").strip()
	if not ad or not frappe.db.exists("Studio Ad", ad):
		raise d.DraftInvalid(T("pick_ad"), "ad_id")
	label = str(data.get("ad_title") or ad)[:80]
	if op == "queue_remove":
		need(allowed, "paid.queue_remove")
		return [d.step("paid.queue_remove", label, ad_id=ad)]
	need(allowed, "paid.ad_set_state")
	kw: dict[str, Any] = {"ad_id": ad}
	state = str(data.get("state") or "").strip()
	if state:
		if state not in AD_STATES:
			raise d.DraftInvalid(T("enum_bad", what="state", value=state[:40]), "state")
		kw["state"] = state
	if data.get("round_code"):
		kw["round_code"] = d._clean(data.get("round_code"), 40, "round_code")
	if note:
		kw["note"] = note
	if len(kw) == 1:
		raise d.DraftInvalid(T("ask_ad_state"), "state")
	if not iso(data.get("base_modified")):
		raise d.DraftInvalid(T("base_needed"), "base_modified")  # the card showed the ad as it was: no blind overwrite
	kw["base_modified"] = iso(data.get("base_modified"))
	return [d.step("paid.ad_set_state", label, **kw)]


BUILDERS = {
	"approve": build_approve,
	"send_back": build_send_back,
	"decide": build_decide,
	"idea_keep": build_idea_keep,
	"idea_drop": build_idea_drop,
	"paid": build_paid,
}
PLANS = {
	"approve": plan_approve,
	"send_back": plan_send_back,
	"decide": plan_decide,
	"idea_keep": plan_idea_keep,
	"idea_drop": plan_idea_drop,
	"paid": plan_paid,
}
assert set(BUILDERS) == set(sc.FOUNDER_KINDS) == set(PLANS)
