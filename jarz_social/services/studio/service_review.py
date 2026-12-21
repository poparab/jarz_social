"""The review-side writes of the ``service`` group (API_CONTRACT 3.18): ``version_add``, ``verdict_add``,
``gate_attest`` and ``creative_reading_set``.

Each write adds a fact; the DocType controller tells the lifecycle (``lifecycle.fire``), which works out the stage. The group never sets a stage and never approves.
A write that is already there (same files, same judgment, same attestation, same reading) is not written
twice and does not fire its hook again, so a routine that runs twice changes nothing the second time.
Verdicts and attestations are insert-only; a new judgment is a new row.
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import rejected
from jarz_social.services.studio import actor, gate, gate_checks, lifecycle, lifecycle_facts, lookups
from jarz_social.services.studio import ideas as idea_service
from jarz_social.services.studio import pieces_api, readings, verdicts, versions_api
from jarz_social.services.studio.publish import story_bake
from jarz_social.services.studio.common import blank
from jarz_social.services.studio.errors import StudioNotFoundError, StudioValidationError
from jarz_social.services.studio.fixlines import fix_line
from jarz_social.services.studio.load import Loader
from jarz_social.services.studio.rules import today_cairo
from jarz_social.services.studio.service_common import as_list, as_object, bot_only, need, text
from jarz_social.services.studio.wire import verdict as verdict_wire

PIECE, VERSION, VERDICT, GATE_CHECK = "Studio Piece", "Studio Version", "Studio Verdict", "Studio Gate Check"
VERDICT_KEYS = ("phase", "verdict", "sell", "pct", "conf", "judged_on", "why", "stops", "fixes", "batch")
READING_KEYS = (
	"text_ar", "text_en", "flavours_named", "flavours_shown", "prices", "claims", "date_words", "date_ref", "label",
	"tease",
)  # fmt: skip
GATE_KEYS = gate_checks.ATTEST_KEYS


# ---- lookups ---------------------------------------------------------------------------------


def _piece(piece_id) -> dict:
	name = need(piece_id, "piece_id")
	rows = frappe.get_all(
		PIECE, filters={"name": name}, fields=["name", "archived", "current_version", "format", "stage", "parked", "campaign"], limit_page_length=1
	)
	if not rows or rows[0].get("archived"):
		raise StudioNotFoundError()
	return rows[0]


def _version_of_piece(version_id, piece: dict) -> str:
	rows = frappe.get_all(VERSION, filters={"name": version_id}, fields=["name", "piece"], limit_page_length=1)
	if not rows:
		raise StudioNotFoundError()
	if rows[0].get("piece") != piece["name"]:
		raise StudioValidationError("This version does not belong to this piece.", field="version_id")
	return rows[0]["name"]


def verdict_wire_of(name) -> dict:
	rows = frappe.get_all(VERDICT, filters={"name": name}, fields=verdict_wire.VERDICT_FIELDS, limit_page_length=1)
	if not rows:
		raise StudioNotFoundError()
	return Loader().verdict_with_fixes(rows)[0]


# ---- verdicts --------------------------------------------------------------------------------


def _number(value, field):
	if value is None or value == "":
		return None
	try:
		return float(value)
	except (TypeError, ValueError):
		raise StudioValidationError(f"{field} must be a number.", field=field) from None


def _same_verdict(row: dict, spec: dict, fixes: list[str], existing_fixes: list[str]) -> bool:
	def num(v):
		return None if v in (None, "", 0) else float(v)

	return (
		(row.get("verdict") or "") == (spec["verdict"] or "")
		and num(row.get("sell")) == num(spec["sell"])
		and num(row.get("pct")) == num(spec["pct"])
		and (row.get("conf") or "") == (spec["conf"] or "")
		and str(row.get("judged_on") or "")[:10] == str(spec["judged_on"])[:10]
		and (row.get("why") or None) == spec["why"]
		and (row.get("stops") or None) == spec["stops"]
		and (row.get("batch") or None) == spec["batch"]
		and existing_fixes == fixes
	)


def verdict_values(spec: dict) -> tuple[dict, list[str]]:
	"""The verdict's own fields and its fix lines, read from what was sent (nothing is written)."""
	fixes = [line for line in (fix_line(f) for f in as_list(spec.get("fixes"), "fixes")) if line]  # a dict becomes a sentence
	values = {
		"phase": need(spec.get("phase"), "phase"),
		"verdict": need(spec.get("verdict"), "verdict"),
		"sell": _number(spec.get("sell"), "sell"),
		"pct": _number(spec.get("pct"), "pct"),
		"conf": text(spec.get("conf")) or "",
		"judged_on": spec.get("judged_on") or today_cairo(),
		"why": text(spec.get("why")),
		"stops": text(spec.get("stops")),
		"batch": text(spec.get("batch")),
	}
	return values, fixes


def check_verdict(piece: dict, version: str | None, values: dict, fixes: list[str]) -> None:
	"""The Verdict controller's own rules (``verdicts.verdict_errors``), asked before anything is written."""
	errors = verdicts.verdict_errors(
		{**values, "piece": piece["name"], "version": version, "fixes": fixes},
		piece["name"] if version else None,
	)
	if errors:
		low = errors[0].lower()
		field = "version_id" if "version" in low else "phase" if "phase" in low else "verdict"
		raise StudioValidationError(errors[0], field=field)


def add_verdict(piece: dict, version: str | None, spec: dict) -> tuple[str, bool]:
	"""Insert one verdict unless the same judgment is already on the piece. Returns ``(name, created)``.

	``on_verdict_added`` fires only for a row that was written."""
	values, fixes = verdict_values(spec)
	check_verdict(piece, version, values, fixes)
	filters = {"piece": piece["name"], "phase": values["phase"], "version": version or ["is", "not set"]}
	for row in frappe.get_all(
		VERDICT, filters=filters, fields=[*verdict_wire.VERDICT_FIELDS], limit_page_length=0
	):
		have = [f["fix"] for f in lookups.child_rows("Studio Verdict Fix", VERDICT, [row["name"]], ["fix"]).get(row["name"], [])]
		if _same_verdict(row, values, fixes, have):
			return row["name"], False
	doc = frappe.get_doc(
		{
			"doctype": VERDICT,
			"piece": piece["name"],
			"version": version,
			**values,
			"fixes": [{"fix": f} for f in fixes],
			"stale": 0,
			"judged_by": "claude",
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name, True


def verdict_add(piece_id, version_id, phase, verdict, sell, pct, conf, judged_on, why, stops, fixes, batch) -> dict:
	piece = _piece(piece_id)
	rejected.refuse_if_rejected(piece["name"])  # no sell verdict for a rejected piece
	version = _version_of_piece(version_id, piece) if not blank(version_id) else None
	need(judged_on, "judged_on")
	name, _created = add_verdict(
		piece,
		version,
		{
			"phase": phase, "verdict": verdict, "sell": sell, "pct": pct, "conf": conf, "judged_on": judged_on,
			"why": why, "stops": stops, "fixes": fixes, "batch": batch,
		},
	)  # fmt: skip
	return verdict_wire_of(name)


# ---- gate attestations -----------------------------------------------------------------------


def _clean_checks(checks) -> list[dict]:
	out, seen = [], set()
	for i, c in enumerate(as_list(checks, "checks", empty_ok=False), 1):
		c = as_object(c, "checks")
		key = c.get("check_key")
		if key not in GATE_KEYS:
			raise StudioValidationError(f"Check {i}: check_key is one of {', '.join(GATE_KEYS)}.", field="checks")
		if key in seen:
			raise StudioValidationError(f"Check {i}: {key} is given twice.", field="checks")
		seen.add(key)
		row = {"check_key": key, "ok": 1 if c.get("ok") else 0, "detail": text(c.get("detail"))}
		errors = gate_checks.gate_check_errors({"kind": "attest", **row})
		if errors:
			raise StudioValidationError(f"Check {i} ({key}): {errors[0]}", field="checks")
		out.append(row)
	return out


def _default_caption_hash(piece_name: str) -> str:
	facts = lifecycle_facts.load_facts(piece_name)
	_post, caption = gate.gate_caption(facts["piece"], facts["posts"])
	return gate.caption_hash(caption)


def attest(piece: dict, version: str | None, checks: list[dict], caption_hash: str | None) -> list:
	"""Insert the attestations that are not already the newest of their key for this file and caption.

	Returns the documents written; ``on_gate_check_added`` fires once for the call when any was written."""
	if caption_hash is not None and not gate_checks._HEX12.match(caption_hash):
		raise StudioValidationError("caption_hash is 12 hex characters.", field="caption_hash")
	cap = caption_hash or _default_caption_hash(piece["name"])
	written = []
	for c in checks:
		newest = frappe.get_all(
			GATE_CHECK,
			filters={"piece": piece["name"], "kind": "attest", "check_key": c["check_key"]},
			fields=["version", "caption_hash", "ok", "detail"],
			order_by="creation desc",
			limit_page_length=1,
		)
		if newest:
			n = newest[0]
			if (
				(n.get("version") or None) == version
				and (n.get("caption_hash") or "") == cap
				and bool(n.get("ok")) == bool(c["ok"])
				and (n.get("detail") or None) == c["detail"]
			):
				continue
		doc = frappe.get_doc(
			{
				"doctype": GATE_CHECK,
				"piece": piece["name"],
				"version": version,
				"caption_hash": cap,
				"kind": "attest",
				**c,
				"checked_by": frappe.session.user,
				"at": frappe.utils.now_datetime(),
			}
		)
		doc.insert(ignore_permissions=True)
		written.append(doc)
	return written


def gate_result(piece_name: str, version: str | None) -> dict:
	"""The machine gate for the version (default: the piece's current one), as ``GateResult``."""
	facts = lifecycle_facts.load_facts(piece_name)
	return pieces_api.gate_wire(gate.gate_report(version or facts.get("version"), facts))


def gate_attest(piece_id, version_id, caption_hash, checks) -> dict:
	piece = _piece(piece_id)
	rejected.refuse_if_rejected(piece["name"])  # no gate check for a rejected piece
	version = _version_of_piece(version_id, piece) if not blank(version_id) else piece.get("current_version") or None
	attest(piece, version, _clean_checks(checks), text(caption_hash))
	return gate_result(piece["name"], version)


# ---- readings --------------------------------------------------------------------------------


def _reading_values(reading: dict) -> dict:
	reading = as_object(reading, "reading")
	unknown = sorted(set(reading) - set(READING_KEYS))
	if unknown:
		raise StudioValidationError("The reading has no field: " + ", ".join(unknown) + ".", field="reading")
	import json as _json

	def flavours(key):
		ids = idea_service._check_flavours(reading.get(key), field="reading")
		return [{"flavour": i} for i in ids]

	def listed(key):
		v = reading.get(key)
		return None if not v else _json.dumps(as_list(v, key), ensure_ascii=False)

	values = {
		"text_ar": text(reading.get("text_ar")),
		"text_en": text(reading.get("text_en")),
		"flavours_named": flavours("flavours_named"),
		"flavours_shown": flavours("flavours_shown"),
		"prices_json": listed("prices"),
		"claims_json": listed("claims"),
		"date_words_json": listed("date_words"),
		"date_ref": reading.get("date_ref") or None,
		"label": text(reading.get("label")) or "",
		"tease": 1 if reading.get("tease") else 0,
		"read_by": "claude",
		"at": frappe.utils.now_datetime(),
	}
	errors = readings.reading_errors({"version": "x", **values})
	if errors:
		raise StudioValidationError(errors[0], field="reading")
	return values


def save_reading(field: str, target: str, reading: dict) -> str:
	return readings.save_reading(field, target, _reading_values(reading))


def creative_reading_set(version_id, asset_id, reading) -> dict:
	if blank(version_id) == blank(asset_id):
		raise StudioValidationError("Give exactly one of version_id and asset_id.", field="version_id")
	if not blank(version_id):
		rows = frappe.get_all(VERSION, filters={"name": version_id}, fields=["name", "piece"], limit_page_length=1)
		if not rows:
			raise StudioNotFoundError()
		save_reading("version", rows[0]["name"], reading)
		lifecycle.restage(rows[0]["piece"])  # a reading can be the last thing the gate waited for
	else:
		if not frappe.db.exists("Studio Asset", asset_id):
			raise StudioNotFoundError()
		save_reading("asset", asset_id, reading)
	return {"ok": True}


# ---- a version with everything that comes with it --------------------------------------------


def _same_files(piece: str, kind: str, media_ids: list, frames: list) -> str | None:
	"""The newest version of the piece when it holds exactly these files, else None."""
	rows = frappe.get_all(VERSION, filters={"piece": piece}, fields=["name", "kind", "version_no"], order_by="version_no desc", limit_page_length=1)
	if not rows or rows[0].get("kind") != kind:
		return None
	name = rows[0]["name"]
	media = [r["media"] for r in lookups.child_rows("Studio Version Media", VERSION, [name], ["media"]).get(name, [])]
	assets = [r["asset"] for r in lookups.child_rows("Studio Version Frame", VERSION, [name], ["asset"]).get(name, [])]
	return name if media == list(media_ids) and assets == list(frames) else None


FINISHED_FORMATS = ("static", "carousel")  # a finished file needs no shoot
CAMPAIGN_CUT_FORMATS = ("reel", "trial")  # an edited cut filed under a campaign is a finished file too (21 Dec 2026)


def is_finished_file(piece: dict) -> bool:
	"""A static or a carousel, or a reel or trial that sits in a campaign: the bot files it as a finished cut, so the
	piece needs no script or shoot step (Abdelrahman, 21 Dec 2026: edited batch cuts go into their campaign's review)."""
	fmt = piece.get("format")
	return fmt in FINISHED_FORMATS or (fmt in CAMPAIGN_CUT_FORMATS and bool(piece.get("campaign")))


def _advance_finished_file(piece: dict, media_list: list) -> None:
	"""The bot files a finished static or carousel (or a campaign's reel or trial cut) on a piece that is still an Idea
	or a Script: the piece goes to To edit first, through the lifecycle's own move (history, notifications and ``skip_shoot_reason`` as a person's
	move writes them, the actor the bot), so the version can follow. Other reels and trials, stories, the uploader, a call
	with no files and a parked piece are left to the usual refusal in ``versions_api.add``."""
	if piece.get("stage") not in ("Idea", "Script") or not is_finished_file(piece):
		return
	if not media_list or piece.get("parked") or not actor.is_service(actor.user_roles()):
		return
	lifecycle.advance_finished_file(
		piece["name"], reason=f"Finished {piece['format']} filed by Claude (studio-bot)"
	)


def version_add(piece_id, kind, media_ids, langs, frames, title, verdict, gates, reading, caption, variant_group=None, lang=None) -> dict:
	"""Add a cut. The bot may bring its verdict, gate attestations and the reading of the file with it; the
	uploader may only add the files. The caption (when given) is only what the attestations are tied to."""
	extras = [n for n, v in (("a verdict", verdict), ("gate checks", gates), ("a reading", reading), ("a caption", caption)) if v not in (None, "", [], {})]
	if extras:
		bot_only(extras[0])
	piece = _piece(piece_id)
	spec = as_object(verdict, "verdict") if verdict not in (None, "", {}) else None
	checks = _clean_checks(gates) if gates not in (None, "", []) else []
	# Refuse bad extras before anything is written.
	if spec and spec.get("phase") not in (None, "", "final"):
		raise StudioValidationError("A verdict that comes with a version is a final verdict.", field="verdict")
	if spec:
		values, fixes = verdict_values({**spec, "phase": "final"})
		check_verdict(piece, "pending", values, fixes)  # the version is not made yet; its own rules are checked below
	if reading not in (None, "", {}):
		_reading_values(reading)
	if caption is not None and not isinstance(caption, str):
		raise StudioValidationError("caption must be text.", field="caption")
	need(kind, "kind")
	media_list = as_list(media_ids, "media_ids")
	frame_list = as_list(frames, "frames")
	version = _same_files(piece["name"], kind, media_list, story_bake.split_frames(frame_list)[0])
	if version is None:
		_advance_finished_file(piece, media_list)
		wire = versions_api.add(piece["name"], kind, media_list, as_list(langs, "langs"), frame_list, title, variant_group=variant_group, lang=lang)
		version = wire["id"]
	if reading not in (None, "", {}):
		save_reading("version", version, reading)
	if spec:
		add_verdict(piece, version, {**spec, "phase": "final"})
	if checks:
		attest(piece, version, checks, gate_checks.caption_hash(caption) if caption is not None else None)
	return versions_api.version_wire_of(version)
