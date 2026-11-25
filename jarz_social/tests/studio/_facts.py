"""Plain-dict builders for the lifecycle and gate tests: a piece and facts that pass every check, to be
broken one condition at a time."""

from __future__ import annotations

import copy

from jarz_social.services.studio import gate

CAPTION = "«من أول معلقة غيرت رأيي.»\nمش مجرد برطمان.\n\n#Jarz #JarzEgypt #JarzMoment"
CAP_HASH = gate.caption_hash(CAPTION)

BANNED = [
	{"word": "cheap", "kind": "Banned"},
	{"word": "best", "kind": "Banned"},
	{
		"word": "light",
		"kind": "Banned",
		"exempt_pattern": r"((morning|natural|window|day)\s+lights?|lighting)",
	},
	{"word": "top", "kind": "Banned", "needs_pattern": r"^top\s*[-\s]?\s*(seller|selling|brand|quality)"},
	{"word": "جرة", "kind": "Banned"},
	{"word": r"\d+\s*%\s*(off|discount)", "kind": "Offer pattern"},
]
CLAIMS = [
	{"claim_id": "organic", "status": "RETIRED", "text_en": "organic", "keywords": ["organic", "عضوي"]},
	{"claim_id": "nuts", "status": "HOLD", "text_en": "nut content", "keywords": ["nut free"]},
]


def piece(**kw) -> dict:
	p = {
		"name": "PC-00001",
		"title": "First spoon",
		"stage": "To edit",
		"format": "reel",
		"use": "Feed + paid",
		"persona": "Household",
		"situation": "Jars for the house",
		"layer": "Hub",
		"level": 2,
		"flavours": ["mango"],
		"no_flavour": 0,
		"script_opening": "A spoon goes into the jar.",
		"script_screen_ar": "من أول معلقة",
		"script_screen_en": "From the first spoon",
		"own_text": "",
		"ad_copy": "",
		"script_lines": [{"lang": "ar", "line": "كلمة"}],
		"parked": "",
		"archived": 0,
		"route": "Real shoot",
		"skip_shoot_reason": "",
		"legacy_gate_waived": 0,
		"assignee": "ali",
		"assignee_team": "",
		"note": "",
	}
	p.update(kw)
	return p


def post(**kw) -> dict:
	p = {
		"name": "SP-1",
		"status": "Draft",
		"studio_channel": "Feed reel",
		"slot_time": "2026-12-01 20:00:00",
		"caption": CAPTION,
		"studio_version": None,
		"posting_mode": "By system",
		"moment": None,
		"has_72h": False,
		"approval_hash": None,
		"content_hash": "h1",
	}
	p.update(kw)
	return p


def attestations(**override) -> dict:
	out = {k: {"ok": 1, "detail": "checked", "version": "PC-00001-v1", "caption_hash": CAP_HASH} for k, _ in gate.ATTESTATIONS}
	for k, v in override.items():
		if v is None:
			out.pop(k, None)
		else:
			out[k] = {**out[k], **v}
	return out


def facts(**over) -> dict:
	f = {
		"piece": piece(),
		"version": {"name": "PC-00001-v1", "is_current": 1, "review_outcome": "", "review_reason": "", "n_frames": 0},
		"any_approved": False,
		"reading": {"text_ar": "", "text_en": "", "claims": []},
		"posts": [post()],
		"verdict": {"phase": "final", "verdict": "RUN", "stale": 0, "version": "PC-00001-v1"},
		"attestations": attestations(),
		"banned_words": copy.deepcopy(BANNED),
		"claims": copy.deepcopy(CLAIMS),
		"shots": [],
		"flavours": [],
		"studio_live": True,
	}
	f.update(over)
	return f


def codes(problems) -> list:
	return [p["code"] for p in problems]
