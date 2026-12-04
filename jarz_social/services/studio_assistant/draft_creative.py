"""Phase 4 drafts: caption, script, shot list from a reference. The builders make the skeleton (who it is for, the style
asked); ``creative.fill`` writes the text into it with a second small model call; ``plan_*`` posts what the person
confirmed through the existing endpoint. A caption is checked against the APPROVED claims again at confirm.
"""

from __future__ import annotations

from typing import Any

import frappe

from jarz_social.services.studio_assistant import creative
from jarz_social.services.studio_assistant import draft as d
from jarz_social.services.studio_assistant import schema as sc
from jarz_social.services.studio_assistant.draft_work import iso, need
from jarz_social.services.studio_assistant.lines import T

SCRIPT_KEYS = ("opening", "block", "screen_ar", "screen_en", "length", "notes")


def build_caption(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	post = d._pick(act.get("target"), ctx.get("posts") or [], ("title", "piece_title"), warnings, asks, T("w_post")) if act.get("target") else None
	piece = d._pick(act.get("piece"), ctx.get("pieces") or [], ("title", "title_ar"), warnings, asks, T("w_piece")) if act.get("piece") else None
	if post and not piece and post.get("piece"):
		piece = next((p for p in ctx.get("pieces") or [] if p["id"] == post["piece"]), {"id": post["piece"], "title": post.get("piece_title")})
	draft = {
		"post_id": post["id"] if post else None,
		"post_title": post["title"] if post else None,
		"channel": post["channel"] if post else None,
		"piece_id": piece["id"] if piece else None,
		"piece_title": piece["title"] if piece else None,
		"style": d.text_of(act.get("style"), 120),
		"caption_lang": "en" if creative.asks_english(act.get("style")) else "ar",  # Arabic-first unless English was asked for
		"brief": d.long_text_of(act.get("body") or act.get("notes"), 500),
		"options": [],
		"caption": None,
		"claims_used": [],
		"base_modified": post["modified"] if post else None,
		"needs_generation": bool(post or piece),
	}
	if not post and not piece and not asks and not warnings:
		asks.append(T("ask_caption_for"))
	return d._out("caption", draft, warnings, asks, act)


def claims_ok(data: dict[str, Any], text: str, field: str) -> None:
	"""The claims the text cites are all APPROVED right now, and the text repeats no HOLD / RETIRED wording (both read fresh)."""
	cited = [str(c) for c in data.get("claims_used") or [] if str(c).strip()]
	if cited:
		approved = {r["claim_id"] for r in frappe.get_all("Studio Claim", filters={"status": "APPROVED"}, fields=["claim_id"], limit_page_length=0)}
		if any(c not in approved for c in cited):
			raise d.DraftInvalid(T("claim_not_approved"), field)
	folded = d.fold(text)
	if any(b in folded for b in creative.blocked_claim_texts()):
		raise d.DraftInvalid(T("claim_not_approved"), field)


def plan_caption(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	caption = d._clean(data.get("caption"), 2200, "caption", need=True, long=True)
	claims_ok(data, caption, "caption")
	why = creative.caption_failures(caption, "en" if data.get("caption_lang") == "en" else "ar")
	if why:  # the Studio caption rules, on the FINAL text (it may have been edited since the options were written)
		raise d.DraftInvalid(T("caption_rules", why="; ".join(why)[:300]), "caption")
	post = str(data.get("post_id") or "").strip()
	if post:
		d_post = d._exists("Social Post", post)
		if not d_post:
			raise d.DraftInvalid(T("pick_post"), "post_id")
		need(allowed, "calendar.post_set")
		return [d.step("calendar.post_set", str(data.get("post_title") or post)[:80], post_id=post, caption=caption, **({"base_modified": iso(data.get("base_modified"))} if iso(data.get("base_modified")) else {}))]
	piece = str(data.get("piece_id") or "").strip()
	if not piece or not d._exists("Studio Piece", piece):
		raise d.DraftInvalid(T("ask_caption_for"), "piece_id")
	need(allowed, "pieces.update")  # no post yet: the caption is kept on the piece (its own text)
	return [d.step("pieces.update", str(data.get("piece_title") or piece)[:80], piece_id=piece, fields={"own_text": caption})]


def build_script(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	piece = d._pick(act.get("piece") or act.get("target"), ctx.get("pieces") or [], ("title", "title_ar"), warnings, asks, T("w_piece"))
	existing = {}
	if piece:
		row = frappe.db.get_value("Studio Piece", piece["id"], ["script_opening", "script_block", "modified"], as_dict=True) or {}
		existing = {"opening": row.get("script_opening"), "block": row.get("script_block")}
	draft = {
		"piece_id": piece["id"] if piece else None,
		"piece_title": piece["title"] if piece else None,
		"style": d.text_of(act.get("style"), 120),
		"brief": d.long_text_of(act.get("body") or act.get("notes"), 500),
		"script": {},
		"claims_used": [],
		"existing": existing,
		"base_modified": iso(frappe.db.get_value("Studio Piece", piece["id"], "modified")) if piece else None,
		"needs_generation": bool(piece),
	}
	if not piece and not asks and not warnings:
		asks.append(T("ask_script_for"))
	return d._out("script", draft, warnings, asks, act)


def plan_script(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	piece = str(data.get("piece_id") or "").strip()
	if not piece or not d._exists("Studio Piece", piece):
		raise d.DraftInvalid(T("pick_piece"), "piece_id")
	script = data.get("script")
	if not isinstance(script, dict) or not any(script.get(k) for k in SCRIPT_KEYS):
		raise d.DraftInvalid(T("script_empty"), "script")
	clean = {k: d.long_text_of(script.get(k), 1500) for k in SCRIPT_KEYS if script.get(k)}
	claims_ok(data, " ".join(str(v) for v in clean.values()), "script")
	return [d.step("pieces.update", str(data.get("piece_title") or piece)[:80], piece_id=piece, fields={"script": clean}, **({"base_modified": iso(data.get("base_modified"))} if iso(data.get("base_modified")) else {}))]


def build_shot_list(act: dict[str, Any], ctx: dict[str, Any], has_image: bool) -> dict[str, Any]:
	warnings: list[str] = []
	asks: list[str] = []
	shoot = d._pick(act.get("shoot"), ctx.get("shoots") or [], ("title",), warnings, asks, T("w_shoot"))
	ref_id = str(act.get("target") or "").strip()
	reference = None
	if ref_id:
		row = frappe.db.get_value(
			"Studio Reference", ref_id, ["name", "title", "brand", "why", "take", "url", "media_type", "text"], as_dict=True
		)
		if row:
			reference = {k: v for k, v in dict(row).items() if v}
		else:
			warnings.append(T("not_found_item", what=T("w_reference"), said=ref_id[:60]))
	shots = []
	for s in [s for s in act.get("shots") or [] if isinstance(s, dict)][: sc.MAX_SHOTS]:
		what = d.long_text_of(s.get("what"), 400)
		if what:
			try:
				secs = float(s.get("len_s") or 0)
			except (TypeError, ValueError):
				secs = 0.0
			shots.append({"what": what, "setup": d.text_of(s.get("setup"), 60), "len_s": secs if 0 < secs <= 600 else None})
	draft = {
		"shoot_id": shoot["id"] if shoot else None,
		"shoot_title": shoot["title"] if shoot else None,
		"reference_id": (reference or {}).get("name"),
		"reference": reference,
		"shots": shots,
		"needs_generation": bool(reference and not shots and shoot),
	}
	if not shoot and not asks and not warnings:
		asks.append(T("ask_shoot_which"))
	if shoot and not shots and not reference and not asks and not warnings:
		asks.append(T("ask_ref_which"))
	return d._out("shot_list_from_ref", draft, warnings, asks, act)


def plan_shot_list(data: dict[str, Any], allowed: Any) -> list[dict[str, Any]]:
	shoot = str(data.get("shoot_id") or "").strip()
	if not shoot or not d._exists("Studio Shoot", shoot):
		raise d.DraftInvalid(T("shoot_missing"), "shoot_id")
	shots = [s for s in data.get("shots") or [] if isinstance(s, dict)]
	if not shots:
		raise d.DraftInvalid(T("no_shots"), "shots")
	if len(shots) > sc.MAX_SHOTS:
		raise d.DraftInvalid(T("shots_max", n=sc.MAX_SHOTS), "shots")
	steps = []
	for s in shots:
		what = d._clean(s.get("what"), 400, "shots", need=True, long=True)
		kw: dict[str, Any] = {"shoot_id": shoot, "what": what, "setup": d._clean(s.get("setup"), 60, "shots")}
		try:
			secs = float(s.get("len_s") or 0)
		except (TypeError, ValueError):
			raise d.DraftInvalid(T("shot_len"), "shots") from None
		if secs > 0:
			kw["len_s"] = secs
		steps.append(d.step("shoots.shot_set", what, **kw))
	return steps


BUILDERS = {"caption": build_caption, "script": build_script, "shot_list_from_ref": build_shot_list}
PLANS = {"caption": plan_caption, "script": plan_script, "shot_list_from_ref": plan_shot_list}
assert set(BUILDERS) == set(sc.CREATIVE_KINDS) == set(PLANS)
