"""The Studio gate (DATA_MODEL 12.1 conditions, 12.4 machine gate). Pure: no ``frappe`` import.

Every function takes plain dicts. The thin loader in ``lifecycle_facts.py`` builds the ``facts`` dict from the
site; tests and the parity script build it by hand. Problems are ``{"code", "message"}`` dicts with stable
codes; an empty list means allowed.

``facts`` (every key optional, missing means empty):

* ``piece``: the piece fields (``stage``, ``use``, ``format``, ``parked``, ``script_*``, ``own_text``,
  ``ad_copy``, the label fields, ``flavours`` as a list of names or rows, ``no_flavour``, ``route``,
  ``skip_shoot_reason``, ``script_lines``, ``legacy_gate_waived``).
* ``version``: the current version ``{name, is_current, review_outcome, kind, n_frames}`` or None.
* ``any_approved``: some version of the piece has the outcome Approved.
* ``reading``: the Creative Reading of that version ``{text_ar, text_en, claims}`` or None.
* ``posts``: the piece's Social Posts ``{name, status, studio_channel, slot_time, caption, studio_version,
  posting_mode, moment, has_72h}``.
* ``verdict``: the newest Studio Verdict ``{phase, verdict, stale, version}`` or None.
* ``attestations``: ``{key: {ok, detail, version, caption_hash}}``, the newest of each key.
* ``banned_words``: Social Banned Word rows ``{word, kind, exempt_pattern, needs_pattern, reason}``.
* ``claims``: Studio Claim rows ``{status, text_en, keywords}``.
* ``shots``: the piece's shots ``{name, archived, done, has_brief, ref_ok}``.
* ``flavours``: ``{flavour, status, available_from, available_to, launch_moments}`` per piece flavour.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable, Mapping

from jarz_social.services.studio import content, requirements, words
from jarz_social.services.studio.common import blank, to_date

STAGES = content.STAGES
AUTO_STAGES = ("To edit", "Scheduled", "Posted", "Read")
FEED_CHANNELS = ("Feed reel", "Feed static", "Feed carousel")
LIVE_POST_STATUSES = ("Draft", "Checked", "Scheduled", "Publishing", "Published", "Failed")
PLANNED_POST_STATUSES = ("Draft", "Checked", "Scheduled")
SCRIPT_ATTESTATIONS = ("voice_en", "voice_ar", "facts")
ATTESTATIONS = (
	("voice_en", "Human voice gate (English)"),
	("voice_ar", "Arabic naturalness gate"),
	("facts", "Every fact is in the Facts Registry"),
	("type", "Type standard (static QA; reel type, colour and cuts)"),
)
DROP_OK_USES = ("Feed only", "Trial only")

_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF]")


def problem(code: str, message: str) -> dict:
	return {"code": code, "message": message}


# ------------------------------------------------------------------ text helpers


def caption_hash(caption: str | None) -> str:
	"""12 hex chars of sha1 of the whitespace-normalised caption (same as ``gate_checks.caption_hash``)."""
	return hashlib.sha1(" ".join((caption or "").split()).encode("utf-8")).hexdigest()[:12]


def _is_ar(ch: str) -> bool:
	o = ord(ch)
	return 0x0600 <= o <= 0x06FF or 0x0750 <= o <= 0x077F or 0xFB50 <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF


def arabic_first(caption: str | None) -> bool:
	"""The first letter of the caption (skipping emoji, digits, punctuation and leading hashtags) is Arabic."""
	for line in (caption or "").splitlines():
		s = line.strip()
		if not s or s.startswith("#"):
			continue
		for ch in s:
			if ch.isalpha():
				return _is_ar(ch)
	return False


_ARABIC_RE = re.compile("[؀-ۿ]")
_RE_CACHE: dict = {}


def _compile(pattern: str, flags: int = 0):
	key = (pattern, flags)
	r = _RE_CACHE.get(key)
	if r is None:
		r = _RE_CACHE[key] = re.compile(pattern, flags)
	return r


def banned_hits(text: str | None, rows: Iterable[Mapping[str, Any]]) -> list[str]:
	"""Banned words, phrases and offers in one text, from the Social Banned Word rows (the one source).

	``kind`` Offer pattern: ``word`` is a regex, case-insensitive. Any other kind: Latin terms match as whole
	words (case-insensitive), Arabic terms as substrings. ``needs_pattern``: the hit counts only when the 60
	characters starting at it match. ``exempt_pattern``: a hit whose surrounding 40 characters match is ignored.
	"""
	out: list[str] = []
	if not text:
		return out
	for row in rows or ():
		word = (row.get("word") or "").strip() if hasattr(row, "get") else ""
		if not word:
			continue
		if row.get("kind") == "Offer pattern":
			try:
				out += [m.group(0) for m in _compile(word, re.I).finditer(text)]
			except re.error:
				continue
			continue
		if _ARABIC_RE.search(word):
			rx = _compile(re.escape(word))
		else:
			rx = _compile(r"(?<![A-Za-z])" + re.escape(word) + r"(?![A-Za-z])", re.I)
		needs, exempt = row.get("needs_pattern"), row.get("exempt_pattern")
		for m in rx.finditer(text):
			try:
				if needs and not _compile(needs, re.I).search(text[m.start() : m.start() + 60]):
					continue
				if exempt and _compile(exempt, re.I).search(text[max(0, m.start() - 40) : m.end() + 40]):
					continue
			except re.error:
				continue
			out.append(m.group(0))
	return out


def kw_hit(text: str | None, keywords: Iterable[str | None]) -> bool:
	"""Claim keyword match: Latin keywords as whole words (case-insensitive), Arabic as substrings."""
	if not text:
		return False
	for kw in keywords or ():
		if not kw:
			continue
		if re.search(r"[a-z0-9]", kw, re.I):
			rx = _compile(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", re.I)
		else:
			rx = _compile(re.escape(kw))
		if rx.search(text):
			return True
	return False


# ------------------------------------------------------------------ the facts, read plainly


def _piece(piece, facts) -> dict:
	return dict(piece if piece is not None else (facts or {}).get("piece") or {})


def _version(version, facts) -> dict | None:
	if version is None:
		return (facts or {}).get("version")
	if isinstance(version, str):
		return {"name": version}
	return version


def gate_post(posts: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
	"""The post the gate reads the caption from: the earliest non-cancelled dated post, feed channels first,
	planned before posted."""
	live = [p for p in posts or () if p.get("status") in LIVE_POST_STATUSES and not blank(p.get("slot_time"))]
	if not live:
		return None
	return sorted(
		live,
		key=lambda p: (
			p.get("studio_channel") not in FEED_CHANNELS,
			p.get("status") == "Published",
			str(p.get("slot_time")),
		),
	)[0]


def gate_caption(piece: Mapping[str, Any], posts) -> tuple[Mapping[str, Any] | None, str]:
	"""(post, caption): the organic post's caption, or the ad copy of a Paid only piece with no organic post."""
	post = gate_post(posts)
	if not post and piece.get("use") == "Paid only":
		return None, piece.get("ad_copy") or ""
	return post, (post.get("caption") if post else "") or ""


def has_dated_post(posts) -> bool:
	"""R9: a live post with a date, a time and a channel."""
	return any(
		p.get("status") in LIVE_POST_STATUSES and not blank(p.get("slot_time")) and not blank(p.get("studio_channel"))
		for p in posts or ()
	)


# A system-posted post holds its piece at Scheduled only from this status on (a Draft is still waiting for, or
# failing, its pre-post check; a Checked one has passed it but is not scheduled yet).
LIVE_SYSTEM_STATUSES = ("Scheduled", "Publishing", "Failed")


def live_dated_post(posts, version_name: str | None = None, lenient_hand: bool = False) -> bool:
	"""Is the piece's plan live: an Approved version AND a dated post of that version (or of no version yet) that is
	approved and will go out? Approved means the post itself is Scheduled (or in flight, or Failed and waiting for a
	retry): a Draft or Checked post, hand-posted or not, is still waiting for its approval and does not make the piece
	Scheduled (API_CONTRACT 1.12). A Published post is not asked here (the piece is Posted already); a Cancelled one never
	counts, and neither does a post that Failed as Missed (``studio_fail_kind``: its slot passed; moving the slot makes it
	Scheduled again).

	``lenient_hand`` is the importer's plan only: a hand-posted post with a slot still counts in Draft (the import stamps it
	after the load), as it did before 1.12."""
	for p in posts or ():
		status = p.get("status")
		if status in ("Cancelled", "Published") or blank(p.get("slot_time")):
			continue
		if status == "Failed" and p.get("studio_fail_kind") == "Missed":
			continue  # the slot passed and nothing went out: the plan is not live until a person moves the slot
		pv = p.get("studio_version")
		if not (blank(pv) or blank(version_name) or pv == version_name):
			continue
		if status in LIVE_SYSTEM_STATUSES or (lenient_hand and p.get("posting_mode") == "By hand"):
			return True
	return False


dated_open_post = live_dated_post  # the old name, kept for callers that still import it


def gate_texts(piece: Mapping[str, Any], caption: str, reading: Mapping[str, Any] | None) -> list[tuple[str, str]]:
	"""Customer-facing words of the piece: caption, hook, on-screen text, own text, ad copy and what the creative
	reader saw on the file. Spoken script lines are left out: a customer's own words stay as she said them."""
	t = [
		("caption", caption),
		("hook", piece.get("script_opening")),
		("on-screen Arabic", piece.get("script_screen_ar")),
		("on-screen English", piece.get("script_screen_en")),
		("own text", piece.get("own_text")),
		("ad copy", piece.get("ad_copy")),
	]
	if reading:
		t += [("text on the file", reading.get("text_ar")), ("text on the file", reading.get("text_en"))]
	return [(k, v) for k, v in t if v]


def _banned_problem(texts, rows) -> tuple[bool, str]:
	hits: list[str] = []
	for where, t in texts:
		hits += [f"{h} ({where})" for h in banned_hits(t, rows)]
	if hits:
		return False, words.line("gate.d_found", hits=", ".join(sorted(set(hits))[:12]))
	return True, ""


def _claims_problem(texts, reading, claims) -> tuple[bool, str]:
	blobs = [t for _, t in texts]
	if reading and reading.get("claims"):
		blobs.append(" ".join(str(x) for x in reading.get("claims") or ()))
	held = []
	for c in claims or ():
		if c.get("status") not in ("HOLD", "RETIRED"):
			continue
		if any(kw_hit(b, c.get("keywords") or ()) for b in blobs):
			held.append('"%s" (%s)' % (c.get("text_en") or c.get("claim_id") or "claim", "retired" if c.get("status") == "RETIRED" else "HOLD"))
	if held:
		return False, words.line("gate.d_says", claims="; ".join(held))
	return True, ""


# ------------------------------------------------------------------ verdicts


def sell_ok(verdict: Mapping[str, Any] | None, use: str | None, version_name: str | None = None, allow_drop: bool = False) -> bool:
	"""A final RUN that is not stale and is for this version. ``allow_drop`` (entering In review only, never the
	machine gate) also accepts a final DROP on a Feed only or Trial only piece: the old rule at 836-840."""
	if not verdict or verdict.get("stale") or verdict.get("phase") != "final":
		return False
	vv = verdict.get("version")
	if not blank(vv) and not blank(version_name) and vv != version_name:
		return False
	if verdict.get("verdict") == "RUN":
		return True
	return allow_drop and verdict.get("verdict") == "DROP" and use in DROP_OK_USES


def judged(verdict: Mapping[str, Any] | None, version_name: str | None = None) -> bool:
	"""A final verdict (any outcome) that is not stale and is for this exact version: the sell judge has said its word
	on what the founder is looking at. A verdict for an older version never counts."""
	if not verdict or verdict.get("stale") or verdict.get("phase") != "final":
		return False
	vv = verdict.get("version")
	return not (not blank(vv) and not blank(version_name) and vv != version_name)


def run_ok(verdict: Mapping[str, Any] | None) -> bool:
	"""A script or final RUN that is not stale (needed from To shoot on)."""
	return bool(verdict) and not verdict.get("stale") and verdict.get("verdict") == "RUN"


def _verdict_text(verdict) -> str:
	if not verdict:
		return "none"
	return "%s %s%s" % (verdict.get("verdict"), verdict.get("phase"), " (stale)" if verdict.get("stale") else "")


# ------------------------------------------------------------------ attestations


def attest_state(att: Mapping[str, Any] | None, version_name: str | None, cap_hash: str) -> tuple[bool, str]:
	"""(ok, detail) of the newest attestation of one key for this file and caption."""
	if not att:
		return False, words.line("gate.d_not_checked")
	their_hash = att.get("caption_hash") or caption_hash("")
	if (att.get("version") or None) != (version_name or None) or their_hash != cap_hash:
		return False, words.line("gate.d_older")
	return bool(att.get("ok")), att.get("detail") or ""


# ------------------------------------------------------------------ the machine gate (12.4)


def gate_report(version, facts: Mapping[str, Any] | None = None) -> dict:
	"""The full machine gate: ``{ok, version, caption_hash, post, checks[], fails[]}``; each check
	``{key, label, ok, detail}``."""
	facts = facts or {}
	piece = _piece(None, facts)
	ver = _version(version, facts)
	vname = (ver or {}).get("name")
	posts = facts.get("posts") or []
	post, cap = gate_caption(piece, posts)
	reading = facts.get("reading")
	ch = caption_hash(cap)
	texts = gate_texts(piece, cap if post else "", reading)
	checks: list[dict] = []

	def add(key, label, ok, detail=""):
		checks.append({"key": key, "label": label, "ok": bool(ok), "detail": detail})

	skip_rows = waived(piece)  # imported piece: no readings or attestation rows exist for it yet
	add("file", "The finished file is on the piece", bool(vname), "" if vname else words.line("gate.d_no_version"))
	if not skip_rows:
		add(
			"read",
			"The creative reader read the file",
			bool(reading),
			"" if reading or not vname else words.line("gate.d_not_read", version=vname),
		)
	ok, detail = _banned_problem(texts, facts.get("banned_words"))
	add("banned", "No banned words or offers", ok, detail)
	ok, detail = _claims_problem(texts, reading, facts.get("claims"))
	add("claims", "No HOLD or retired claim", ok, detail)
	paid_only = piece.get("use") == "Paid only" and not post
	if paid_only:
		add(
			"ad_copy",
			"Ad copy written (paid only, no organic post)",
			bool(cap.strip()),
			"" if cap.strip() else words.line("gate.d_ad_copy"),
		)
	else:
		add(
			"caption",
			"Caption written",
			bool(cap.strip()),
			"" if cap.strip() else (words.line("gate.d_no_caption", post=post.get("name")) if post else words.line("gate.d_no_post")),
		)
		if cap.strip():
			a_first = arabic_first(cap)
			add("arabic_first", "Caption is Arabic-first", a_first, "" if a_first else words.line("gate.d_arabic_first"))
			has_tag = bool(re.search(r"#JarzEgypt\b", cap, re.I))
			add("jarzegypt", "Caption carries #JarzEgypt", has_tag, "" if has_tag else words.line("gate.d_jarzegypt"))
			n_tags, n_emoji = len(re.findall(r"#\w+", cap)), len(_EMOJI_RE.findall(cap))
			add(
				"format",
				"At most 5 hashtags and 2 emojis",
				n_tags <= 5 and n_emoji <= 2,
				"" if n_tags <= 5 and n_emoji <= 2 else words.line("gate.d_format", tags=n_tags, emoji=n_emoji),
			)
	verdict = facts.get("verdict")
	add(
		"sell",
		"Final sell-judge RUN",
		sell_ok(verdict, piece.get("use"), vname),
		"" if sell_ok(verdict, piece.get("use"), vname) else words.line("gate.d_verdict", verdict=_verdict_text(verdict)),
	)
	atts = facts.get("attestations") or {}
	for key, label in ATTESTATIONS:
		if skip_rows:
			continue
		ok, detail = attest_state(atts.get(key), vname, ch)
		add(key, label, ok, detail)
	fails = [words.line("gate.fail", label=c["label"], detail=c["detail"]) if c["detail"] else c["label"] for c in checks if not c["ok"]]
	return {
		"ok": not fails,
		"version": vname,
		"caption_hash": ch,
		"post": post.get("name") if post else None,
		"checks": checks,
		"fails": fails,
	}


def gate_check(version, facts: Mapping[str, Any] | None = None) -> list[dict]:
	"""The failing checks of the machine gate as ``{code, message}``; code is ``gate_<key>``."""
	rep = gate_report(version, facts)
	return [
		problem("gate_" + c["key"], "%s: %s" % (c["label"], c["detail"]) if c["detail"] else c["label"])
		for c in rep["checks"]
		if not c["ok"]
	]


# ------------------------------------------------------------------ the stage conditions (12.1)


def _flavour_names(piece) -> list:
	out = []
	for r in piece.get("flavours") or ():
		out.append(r.get("flavour") if hasattr(r, "get") else r)
	return out


def requirement_problems(piece: Mapping[str, Any], to_stage: str, facts: Mapping[str, Any] | None = None) -> list[dict]:
	"""The Block requirements (``requirements.py``) the piece does not meet at ``to_stage``, which is every Block row of
	that stage and of the stages before it. The label fields come as ONE ``labels_missing`` problem (with ``format`` and
	``use``, always needed to move into Script); any other field is its own ``requirement_missing`` problem naming the field.
	``facts["requirements"]``: the table rows (the loader sets it); without it the seed rows (today's old behaviour) apply.
	A Warn row never refuses a move."""
	facts = facts or {}
	rows = facts.get("requirements")
	posts = facts.get("posts") if "posts" in facts else None
	p = dict(piece)
	p["flavours"] = [{"flavour": f} for f in _flavour_names(piece)]
	labels: list[str] = []
	if to_stage == requirements.STRUCTURE_FROM:
		labels += [f for f in requirements.STRUCTURE_FIELDS if requirements.is_missing(f, p)]
	rest: list[dict] = []
	for m in requirements.blocking(p, to_stage, requirements.DEFAULT_ROWS if rows is None else rows, facts.get("today"), posts, entering=True):
		if m["code"] == requirements.LABELS_CODE:
			labels.append(m["field"])
		else:
			rest.append({**problem(m["code"], m["message"]), "field": m["field"]})
	out = []
	if labels:
		out.append(problem("labels_missing", words.line("gate.labels_missing", missing=words.joined(labels, sep=words.line("sep.comma")))))
	return out + rest


def label_problems(piece: Mapping[str, Any]) -> list[dict]:
	"""The old Idea to Script label check: the ``labels_missing`` problem the seed rows give at Script."""
	return [p for p in requirement_problems(piece, "Script") if p["code"] == "labels_missing"]


def has_script(piece: Mapping[str, Any]) -> bool:
	if not blank(piece.get("script_opening")):
		return True
	return any(not blank(r.get("line")) for r in piece.get("script_lines") or ())


def flavour_problems(facts: Mapping[str, Any]) -> list[dict]:
	posts = [
		{"name": p.get("name"), "date": p.get("slot_time"), "moment": p.get("moment")}
		for p in facts.get("posts") or ()
		if p.get("status") in PLANNED_POST_STATUSES and not blank(p.get("slot_time"))
	]
	return [problem("flavour_date", m) for m in content.flavour_date_problems(facts.get("flavours") or [], posts)]


def script_text_problems(piece, facts) -> list[dict]:
	"""No banned word, offer pattern or HOLD/RETIRED claim in the script texts."""
	texts = [
		(k, v)
		for k, v in (
			("hook", piece.get("script_opening")),
			("on-screen Arabic", piece.get("script_screen_ar")),
			("on-screen English", piece.get("script_screen_en")),
			("own text", piece.get("own_text")),
			("ad copy", piece.get("ad_copy")),
		)
		if v
	]
	out = []
	ok, detail = _banned_problem(texts, facts.get("banned_words"))
	if not ok:
		out.append(problem("script_banned", "No banned words or offers: " + detail))
	ok, detail = _claims_problem(texts, None, facts.get("claims"))
	if not ok:
		out.append(problem("script_claims", "No HOLD or retired claim: " + detail))
	return out


def shot_problems(facts) -> list[dict]:
	shots = [s for s in facts.get("shots") or () if not s.get("archived")]
	out = []
	if not shots:
		out.append(problem("no_shots", words.line("gate.no_shots")))
		return out
	no_brief = [str(s.get("name")) for s in shots if not s.get("has_brief")]
	if no_brief:
		out.append(problem("shot_brief_missing", words.line("gate.shot_brief_missing", names=words.joined(no_brief, sep=words.line("sep.comma")))))
	no_ref = [str(s.get("name")) for s in shots if not s.get("ref_ok")]
	if no_ref:
		out.append(
			problem(
				"shot_ref_missing",
				words.line("gate.shot_ref_missing", names=words.joined(no_ref, sep=words.line("sep.comma"))),
			)
		)
	return out


def waived(piece: Mapping[str, Any]) -> bool:
	return bool(piece.get("legacy_gate_waived"))


def gate_problems(piece, to_stage: str, facts: Mapping[str, Any] | None = None) -> list[dict]:
	"""What stops a move of ``piece`` to ``to_stage`` (a person's move, or the system's move into In review).

	A piece carrying ``legacy_gate_waived`` (imported, no new version since) skips only the checks that need rows
	the old system never stored: the attestations (``attest_*``, ``gate_voice_en``, ``gate_voice_ar``,
	``gate_facts``, ``gate_type``) and the creative reading (``gate_read``). Everything else still applies.
	"""
	facts = facts or {}
	piece = _piece(piece, facts)
	facts = {**facts, "piece": piece}  # the machine gate reads the piece we were asked about
	if to_stage not in STAGES:
		return [problem("unknown_stage", words.line("gate.unknown_stage", stage=to_stage or words.line("gate.blank")))]
	cur = piece.get("stage")
	cur_i = STAGES.index(cur) if cur in STAGES else -1
	to_i = STAGES.index(to_stage)
	script_to_edit = cur == "Script" and to_stage == "To edit"
	if to_stage in AUTO_STAGES and not script_to_edit:
		return [problem("comes_by_itself", words.line("gate.auto." + to_stage))]
	if to_i <= cur_i and to_stage != "In review":
		return []  # a person moving it back is not gated
	out: list[dict] = []
	ver = facts.get("version")
	vname = (ver or {}).get("name")
	verdict = facts.get("verdict")

	if to_i > cur_i:  # a move back (to In review) is not held up by missing data
		out += requirement_problems(piece, to_stage, facts)
	if to_stage == "Script":
		if not has_script(piece):
			out.append(problem("script_missing", words.line("gate.script_missing")))
		cap = gate_caption(piece, facts.get("posts"))[1]
		ch = caption_hash(cap)
		atts = facts.get("attestations") or {}
		for key in SCRIPT_ATTESTATIONS:
			if waived(piece):
				continue
			ok, detail = attest_state(atts.get(key), vname, ch)
			if not ok:
				label = dict(ATTESTATIONS)[key]
				out.append(problem("attest_" + key, "%s: %s" % (label, detail or "failed")))
		out += script_text_problems(piece, facts)
		out += flavour_problems(facts)
		return out

	# Review is open (founder, 21 Dec 2026, option B): entering In review needs only a version (and a slot where that applies).
	# The sell verdict and the machine gate are checked when the founder approves (``approval_problems``), not here.
	if to_i >= STAGES.index("To shoot") and to_stage not in ("Approved", "In review"):
		if not run_ok(verdict):
			out.append(problem("sell_needed", words.line("gate.sell_needed")))
	if to_stage == "To shoot":
		out += shot_problems(facts)
	if script_to_edit:
		if blank(piece.get("skip_shoot_reason")) and blank(facts.get("reason")):
			out.append(problem("skip_reason_needed", words.line("gate.skip_reason_needed")))
		if piece.get("route") == "Real shoot" or any(not s.get("archived") for s in facts.get("shots") or ()):
			out.append(problem("needs_shoot", words.line("gate.needs_shoot", a=words.term("stage", "To shoot"), b=words.term("stage", "To edit"))))
	if to_stage == "In review":
		if not vname:
			out.append(problem("no_version", words.line("gate.no_version")))
		if (
			not piece.get("parked")
			and piece.get("use") != "Paid only"
			and blank(piece.get("campaign"))  # a campaign piece is reviewed with no date; scheduling keeps its own checks
			and not has_dated_post(facts.get("posts"))
		):
			out.append(problem("no_slot", words.line("gate.no_slot")))
	if to_stage == "Approved":
		out += approval_problems(piece, facts)
	return out


def approval_problems(piece: Mapping[str, Any], facts: Mapping[str, Any]) -> list[dict]:
	"""Approve (In review to Approved): the version is the current one with no outcome yet, and the machine
	gate still passes now. A story from the Story Lead (Script to Approved) has its own rule."""
	out: list[dict] = []
	ver = facts.get("version")
	if piece.get("stage") == "Script":
		if piece.get("format") != "story" or piece.get("use") != "Stories only":
			out.append(problem("not_a_story", words.line("gate.not_a_story")))
		if not ver or int(ver.get("n_frames") or 0) < 1:
			out.append(problem("no_frames", words.line("gate.no_frames")))
		if any(p.get("posting_mode") == "By system" for p in facts.get("posts") or ()):
			out.append(problem("story_by_system", words.line("gate.story_by_system")))
		return out
	if not ver or not ver.get("is_current", True):
		out.append(problem("not_current", words.line("gate.not_current")))
	if ver and not blank(ver.get("review_outcome")):
		out.append(problem("already_decided", words.line("gate.already_decided")))
	out += gate_check(ver, facts)
	return out
