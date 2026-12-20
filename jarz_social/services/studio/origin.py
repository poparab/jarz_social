"""Where a piece came from (API_CONTRACT 1.15): a variation of a winner and a remake from a reference.

* ``variation_from`` (``pieces.variation_from``): a new Idea piece that records its ``parent_piece`` and ``origin = variation``
  and copies the parent's format, flavour, angle and persona (and the situation, layer, level and hook that go with them).
* ``remake`` (``references.remake``): a new Idea piece that records its ``reference``, ``origin = remake`` and ``why_it_won``
  (required: why the original worked, carried into the remake: hard rule of 11 Dec 2026). A remake always starts from the
  competitor original, never from one of our own remakes (``REMAKE_FROM_ORIGINAL``): a reference whose brand is Jarz's own
  ("Jarz (generated)", "Jarz (Flow-made reference)", "Jarz (own footage)") is ours.

Both return the new ``Piece``; the app opens it in Make. Nothing is scripted or filmed here: the piece starts at Idea.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import content, words
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import (
	StudioNotFoundError,
	StudioRemakeFromOriginalError,
	StudioValidationError,
)
from jarz_social.services.studio.load import get_all

PIECE = "Studio Piece"
REFERENCE = "Studio Reference"
MIN_WHY = 15
TITLE_MAX = 140

# the reference vocabulary -> the piece vocabulary
PERSONA = {"household": "Household", "self": "Self-treater"}
SITUATION = {
	"house": "Jars for the house", "me": "One jar for me", "guests": "Guests are coming", "gift": "A gift to send",
	"office": "Office lunch", "other": "Other",
}  # fmt: skip
LAYER = {"hero": "Hero", "hub": "Hub", "hygiene": "Hygiene"}
MEDIA_FORMAT = {"static": "static", "reel": "reel", "carousel": "carousel"}


def is_our_remake(reference: dict) -> bool:
	"""True for a reference that is ours (its brand starts with Jarz): a remake, a generated or an own-footage reference."""
	return str(reference.get("brand") or "").strip().lower().startswith("jarz")


def _clip(text: str) -> str:
	text = " ".join(str(text or "").split())
	return text if len(text) <= TITLE_MAX else text[: TITLE_MAX - 1].rstrip() + "…"


def _create(values: dict, extra: dict):
	from jarz_social.services.studio import pieces_api

	return pieces_api.create(values, extra)


def variation_from(piece_id, brief, use=None) -> dict:
	if blank(piece_id):
		raise StudioValidationError("Say which piece to make a variation of.", field="piece_id")
	brief = str(brief or "").strip()
	if not brief:
		raise StudioValidationError("Say what changes: the hook, the flavour or the format.", field="brief")
	rows = get_all(
		PIECE,
		filters={"name": piece_id},
		fields=["name", "title", "title_ar", "format", "use", "persona", "situation", "layer", "level", "no_flavour", "angle", "hook", "campaign"],
	)
	if not rows:
		raise StudioNotFoundError()
	parent = rows[0]
	flavours = [
		r["flavour"]
		for r in get_all("Studio Piece Flavour", filters={"parent": piece_id}, fields=["flavour"], parent_doctype=PIECE)
	]
	values = {
		"title": _clip(f"{parent.get('title') or piece_id} (variation)"),
		"title_ar": None,
		"format": parent.get("format"),
		"use": use if not blank(use) else parent.get("use") or "Feed + paid",
		"persona": parent.get("persona"),
		"situation": parent.get("situation"),
		"layer": parent.get("layer"),
		"level": parent.get("level"),
		"no_flavour": parent.get("no_flavour"),
		"note": str(words.line("origin.variation_note", parent=f"{parent.get('title') or piece_id} ({piece_id})", brief=brief)),
	}
	extra = {"origin": "variation", "parent_piece": piece_id, "angle": parent.get("angle"), "hook": parent.get("hook")}
	parent_campaign = parent.get("campaign")
	if parent_campaign and not frappe.db.get_value("Studio Campaign", parent_campaign, "closed"):
		values["campaign"] = parent_campaign  # a variation stays in its parent's campaign while that is open
	if flavours:
		extra["flavours"] = [{"flavour": f} for f in flavours]
	return _create(values, extra)


def remake(reference_id, why_it_won, brief=None, use=None) -> dict:
	if blank(reference_id):
		raise StudioValidationError("Say which reference to remake.", field="reference_id")
	rows = get_all(
		REFERENCE,
		filters={"name": reference_id},
		fields=["name", "title", "brand", "media_type", "persona", "situation", "layer"],
	)
	if not rows:
		raise StudioNotFoundError()
	ref = rows[0]
	why = str(why_it_won or "").strip()
	if len(why) < MIN_WHY:
		raise StudioValidationError(
			f"Say why the original worked, in at least {MIN_WHY} characters: the remake carries it.", field="why_it_won"
		)
	if is_our_remake(ref):
		raise StudioRemakeFromOriginalError(
			"This reference is one of our own remakes. Remake the competitor original it came from."
		)
	fmt = MEDIA_FORMAT.get(ref.get("media_type") or "", "static")
	chosen = use if not blank(use) else ("Paid only" if fmt in ("static", "carousel") else "Feed + paid")  # a reel reaches paid through feed
	errors = content.conflicts_of(fmt, chosen)
	if errors:
		raise StudioValidationError(errors[0], field="use")
	label = ref.get("title") or ref.get("brand") or reference_id
	note = str(words.line("origin.remake_note", reference=f"{label} ({reference_id})", brief=str(brief or "").strip())).strip()
	values = {
		"title": _clip(f"Remake: {label}"),
		"format": fmt,
		"use": chosen,
		"persona": PERSONA.get(ref.get("persona") or ""),
		"situation": SITUATION.get(ref.get("situation") or ""),
		"layer": LAYER.get(ref.get("layer") or ""),
		"note": note,
	}
	return _create(values, {"origin": "remake", "reference": reference_id, "why_it_won": why})
