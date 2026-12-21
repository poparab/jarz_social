"""``service.version_add``, ``verdict_add``, ``gate_attest`` and ``creative_reading_set`` (API_CONTRACT 3.18)."""

from __future__ import annotations

import unittest
from datetime import date

from jarz_social.api.studio import service
from jarz_social.services.studio import gate_checks
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import assert_matches_shape

M = lambda n: f"MED-{n:09d}"  # noqa: E731
CAPTION = "اتعاملي مع نفسك بلطف\n#JarzEgypt"
VERDICT = {"verdict": "RUN", "sell": 4.2, "pct": 81, "conf": "medium", "judged_on": "2026-11-25", "why": "Opens on the spoon", "batch": "b40"}
GATES = [{"check_key": k, "ok": True} for k in ("voice_en", "voice_ar", "facts", "type")]
READING = {
	"text_ar": "شكراً", "text_en": "Thank you", "flavours_named": [], "flavours_shown": ["mango-cheesecake"], "prices": [120, 160],
	"claims": ["7 layers"], "date_words": [], "date_ref": None, "label": "old", "tease": False,
}  # fmt: skip


class TestVersionAdd(ServiceBase):
	def add(self, **kw):
		kw.setdefault("piece_id", "PC-00004")
		kw.setdefault("kind", "static")
		kw.setdefault("media_ids", [M(121)])
		return self.call(service.version_add, **kw)

	def test_a_version_with_its_verdict_gates_and_reading(self):
		out = self.add(title="Cut 1", verdict=VERDICT, gates=GATES, reading=READING, caption=CAPTION)
		assert_matches_shape(out, "service.version_add")
		self.assertEqual((out["id"], out["version_no"], out["is_current"]), ("PC-00004-v1", 1, True))
		self.assertIsNone(out["review_outcome"])  # the bot never approves
		verdict = self.rows("Studio Verdict", piece="PC-00004")[0]
		self.assertEqual((verdict["phase"], verdict["version"], verdict["judged_by"], verdict["verdict"]), ("final", "PC-00004-v1", "claude", "RUN"))
		checks = self.rows("Studio Gate Check", piece="PC-00004")
		self.assertEqual(sorted(c["check_key"] for c in checks), ["facts", "type", "voice_ar", "voice_en"])
		self.assertEqual({c["caption_hash"] for c in checks}, {gate_checks.caption_hash(CAPTION)})
		self.assertEqual({c["version"] for c in checks}, {"PC-00004-v1"})
		reading = self.site.row("Studio Creative Reading", "PC-00004-v1::read")
		self.assertEqual(reading["label"], "old")

	def test_each_hook_fires_once(self):
		self.add(verdict=VERDICT, gates=GATES, reading=READING)
		self.assertEqual(
			[self.fired(h) for h in ("on_version_added", "on_verdict_added", "on_gate_check_added")], [1, 1, 4]
		)

	def test_a_retry_with_the_same_request_id_changes_nothing(self):
		kw = {"piece_id": "PC-00004", "kind": "static", "media_ids": [M(121)], "verdict": VERDICT, "gates": GATES, "request_id": "once"}
		first = service.version_add(**kw)
		self.reset_hooks()
		self.assertEqual(service.version_add(**kw), first)
		self.assertEqual(len(self.rows("Studio Version", piece="PC-00004")), 1)
		self.assertEqual(sum(h.call_count for h in self.hooks.values()), 0)

	def test_the_same_files_again_in_a_new_call_find_the_same_version(self):
		first = self.add(verdict=VERDICT, gates=GATES)
		self.reset_hooks()
		again = self.add(verdict=VERDICT, gates=GATES)
		self.assertEqual(again["id"], first["id"])
		self.assertEqual(len(self.rows("Studio Version", piece="PC-00004")), 1)
		self.assertEqual(len(self.rows("Studio Verdict", piece="PC-00004")), 1)
		self.assertEqual(len(self.rows("Studio Gate Check", piece="PC-00004")), 4)
		self.assertEqual(sum(h.call_count for h in self.hooks.values()), 0)

	def test_other_files_make_the_next_version(self):
		self.add()
		out = self.add(media_ids=[M(100)])
		self.assertEqual((out["id"], out["version_no"]), ("PC-00004-v2", 2))

	def test_the_uploader_adds_files_only(self):
		self.robot()
		out = self.add()
		assert_matches_shape(out, "service.version_add")
		self.assertEqual(self.fired("on_version_added"), 1)
		for extra in ({"verdict": VERDICT}, {"gates": GATES}, {"reading": READING}, {"caption": "x"}):
			self.site.response.clear()
			self.assertIsNone(self.add(media_ids=[M(100)], **extra))
			self.assertFails("NOT_PERMITTED", 403)
		self.assertEqual(len(self.rows("Studio Version", piece="PC-00004")), 1)
		self.assertEqual(self.rows("Studio Verdict", piece="PC-00004"), [])

	def test_bad_extras_are_refused_before_anything_is_written(self):
		bad = (
			({"verdict": {**VERDICT, "verdict": "MAYBE"}}, "verdict"),
			({"verdict": {**VERDICT, "verdict": "FIX"}}, "verdict"),  # nothing to fix
			({"verdict": {**VERDICT, "phase": "script"}}, "verdict"),
			({"verdict": {**VERDICT, "sell": 9}}, "verdict"),
			({"gates": [{"check_key": "voice_en", "ok": False}]}, "checks"),  # a failing check needs detail
			({"gates": [{"check_key": "all", "ok": True}]}, "checks"),
			({"gates": [{"check_key": "facts", "ok": True}, {"check_key": "facts", "ok": True}]}, "checks"),
			({"reading": {"label": "newest"}}, "reading"),
			({"reading": {"nope": 1}}, "reading"),
			({"reading": {"flavours_shown": ["no-such"]}}, "reading"),
			({"media_ids": ["MED-000009999"]}, "media_ids"),
			({"kind": "podcast"}, "kind"),
		)
		for extra, field in bad:
			with self.subTest(extra=extra):
				self.site.response.clear()
				self.assertIsNone(self.add(**extra))
				self.assertFails("VALIDATION", 422, field)
				self.assertEqual(self.rows("Studio Version", piece="PC-00004"), [])
				self.assertEqual(self.rows("Studio Verdict", piece="PC-00004"), [])
				self.assertEqual(self.rows("Studio Gate Check", piece="PC-00004"), [])

	def test_a_piece_that_is_still_a_script_takes_no_version(self):
		self.assertIsNone(self.add(piece_id="PC-00002"))
		self.assertFails("VALIDATION", 422, "piece_id")
		self.assertIsNone(self.add(piece_id="PC-99999"))
		self.assertFails("NOT_FOUND", 404)


class TestFinishedFileAdvance(ServiceBase):
	"""The bot files a finished static or carousel on an Idea or a Script: the piece goes to To edit first."""

	def piece(self, name, fmt, stage, **kw):
		self.site.add("Studio Piece", name=name, title="Filed by the bot", format=fmt, stage=stage, archived=0, assignee=None,
			assignee_team="claude", **kw)  # fmt: skip

	def add(self, piece, kind="static", **kw):
		kw.setdefault("media_ids", [M(121)])
		return self.call(service.version_add, piece_id=piece, kind=kind, **kw)

	def spy(self):
		from unittest import mock

		from jarz_social.services.studio import lifecycle

		return mock.patch.object(lifecycle, "_write_piece", wraps=lifecycle._write_piece)

	def test_a_static_idea_goes_to_to_edit_and_takes_the_version(self):
		self.piece("PC-00901", "static", "Idea")
		with self.spy() as write:
			out = self.add("PC-00901", title="Cut 1")
		assert_matches_shape(out, "service.version_add")
		self.assertEqual(out["id"], "PC-00901-v1")
		row = self.site.row("Studio Piece", "PC-00901")
		self.assertEqual(row["stage"], "To edit")
		self.assertEqual(row["skip_shoot_reason"], "Finished static filed by Claude (studio-bot)")
		# one save through the lifecycle's own writer, stage and reason together, so the piece's history shows one line
		writes = [c.args for c in write.call_args_list if c.args[1].get("stage")]
		self.assertEqual(writes, [("PC-00901", {"stage": "To edit", "skip_shoot_reason": "Finished static filed by Claude (studio-bot)"})])
		self.assertEqual(len(self.rows("Studio Version", piece="PC-00901")), 1)

	def test_a_carousel_script_goes_to_to_edit_and_takes_the_version(self):
		self.piece("PC-00902", "carousel", "Script")
		self.site.add("Studio Media", name=M(122), kind="image", lang=None)
		out = self.add("PC-00902", kind="carousel", media_ids=[M(121), M(122)])
		self.assertEqual(out["id"], "PC-00902-v1")
		row = self.site.row("Studio Piece", "PC-00902")
		self.assertEqual((row["stage"], row["skip_shoot_reason"]), ("To edit", "Finished carousel filed by Claude (studio-bot)"))

	def test_the_same_files_again_do_not_advance_or_add_twice(self):
		self.piece("PC-00903", "static", "Idea")
		first = self.add("PC-00903")
		with self.spy() as write:
			again = self.add("PC-00903")
		self.assertEqual(again["id"], first["id"])
		self.assertEqual([c for c in write.call_args_list if c.args[1].get("stage")], [])

	def test_a_reel_outside_a_campaign_is_still_refused_and_stays_where_it_was(self):
		self.piece("PC-00904", "reel", "Idea")
		self.assertIsNone(self.add("PC-00904", kind="video"))
		self.assertFails("VALIDATION", 422, "piece_id")
		self.assertEqual(self.site.row("Studio Piece", "PC-00904")["stage"], "Idea")
		self.assertEqual(self.rows("Studio Version", piece="PC-00904"), [])

	def test_a_trial_and_a_story_are_still_refused(self):
		for name, fmt, kind in (("PC-00905", "trial", "video"), ("PC-00906", "story", "story")):
			with self.subTest(fmt=fmt):
				self.piece(name, fmt, "Script")
				self.site.response.clear()
				self.assertIsNone(self.add(name, kind=kind, media_ids=[] if kind == "story" else [M(121)]))
				self.assertEqual(self.site.row("Studio Piece", name)["stage"], "Script")
				self.assertEqual(self.rows("Studio Version", piece=name), [])

	def test_a_campaign_reel_idea_goes_to_to_edit_and_takes_the_version(self):
		# Abdelrahman, 21 Dec 2026: edited batch cuts are filed as pieces under their campaign and go to review.
		self.piece("PC-00911", "reel", "Idea", campaign="CMP-00001")
		self.site.add("Studio Media", name=M(131), kind="video", lang=None)
		out = self.add("PC-00911", kind="video", media_ids=[M(131)], title="L1 h1")
		self.assertEqual(out["id"], "PC-00911-v1")
		row = self.site.row("Studio Piece", "PC-00911")
		self.assertNotIn(row["stage"], ("Idea", "Script"))
		self.assertEqual(row["skip_shoot_reason"], "Finished reel filed by Claude (studio-bot)")
		self.assertEqual(len(self.rows("Studio Version", piece="PC-00911")), 1)

	def test_a_campaign_trial_script_goes_to_to_edit(self):
		self.piece("PC-00912", "trial", "Script", campaign="CMP-00001")
		self.site.add("Studio Media", name=M(132), kind="video", lang=None)
		out = self.add("PC-00912", kind="video", media_ids=[M(132)])
		self.assertEqual(out["id"], "PC-00912-v1")
		self.assertEqual(self.site.row("Studio Piece", "PC-00912")["skip_shoot_reason"], "Finished trial filed by Claude (studio-bot)")

	def test_a_campaign_story_is_still_refused(self):
		self.piece("PC-00913", "story", "Script", campaign="CMP-00001")
		self.assertIsNone(self.add("PC-00913", kind="story", media_ids=[]))
		self.assertEqual(self.site.row("Studio Piece", "PC-00913")["stage"], "Script")

	def test_a_campaign_reel_with_a_real_shoot_route_is_refused(self):
		self.piece("PC-00914", "reel", "Idea", campaign="CMP-00001", route="Real shoot")
		self.site.add("Studio Media", name=M(133), kind="video", lang=None)
		self.assertIsNone(self.add("PC-00914", kind="video", media_ids=[M(133)]))
		self.assertEqual(self.site.row("Studio Piece", "PC-00914")["stage"], "Idea")
		self.assertEqual(self.rows("Studio Version", piece="PC-00914"), [])

	def test_a_parked_piece_is_still_refused(self):
		self.assertIsNone(self.add("PC-00002"))  # a parked static Script
		self.assertFails("VALIDATION", 422, "piece_id")
		row = self.site.row("Studio Piece", "PC-00002")
		self.assertEqual((row["stage"], row.get("skip_shoot_reason")), ("Script", None))

	def test_a_call_with_no_files_does_not_advance(self):
		self.piece("PC-00907", "static", "Idea")
		self.assertIsNone(self.add("PC-00907", media_ids=[]))
		self.assertEqual(self.site.row("Studio Piece", "PC-00907")["stage"], "Idea")

	def test_a_real_shoot_route_is_refused(self):
		self.piece("PC-00908", "static", "Script", route="Real shoot")
		self.assertIsNone(self.add("PC-00908"))
		self.assertEqual(self.site.row("Studio Piece", "PC-00908")["stage"], "Script")

	def test_the_uploader_does_not_advance_a_piece(self):
		self.piece("PC-00909", "static", "Idea")
		self.robot()
		self.assertIsNone(self.add("PC-00909"))
		self.assertEqual(self.site.row("Studio Piece", "PC-00909")["stage"], "Idea")
		self.assertEqual(self.rows("Studio Version", piece="PC-00909"), [])

	def test_a_person_cannot_use_the_service_call_at_all(self):
		self.piece("PC-00910", "static", "Idea")
		self.person("ali")
		self.assertIsNone(self.add("PC-00910"))
		self.assertFails("NOT_PERMITTED", 403)
		self.assertEqual(self.site.row("Studio Piece", "PC-00910")["stage"], "Idea")


class TestVerdictAdd(ServiceBase):
	def add(self, **kw):
		base = {"piece_id": "PC-00163", "version_id": "PC-00163-v2", "phase": "final", "verdict": "FIX", "sell": 3.1, "pct": 58,
			"conf": "low", "judged_on": date(2026, 11, 25), "why": "Slow open", "stops": "The first 3 seconds", "fixes": ["0-3 s: open on the spoon"],
			"batch": "b41"}  # fmt: skip
		base.update(kw)
		return self.call(service.verdict_add, **base)

	def test_a_final_verdict_is_a_new_row_and_the_old_one_is_never_edited(self):
		before = dict(self.site.row("Studio Verdict", "VRD-000489"))
		out = self.add()
		assert_matches_shape(out, "service.verdict_add")
		self.assertEqual((out["verdict"], out["fixes"], out["by"], out["phase"]), ("FIX", ["0-3 s: open on the spoon"], "claude", "final"))
		self.assertEqual(len(self.rows("Studio Verdict", piece="PC-00163")), 2)
		after = self.site.row("Studio Verdict", "VRD-000489")
		for k in ("verdict", "sell", "pct", "why", "stops", "judged_on", "version"):
			self.assertEqual(after[k], before[k])
		self.assertEqual(self.fired("on_verdict_added"), 1)

	def test_a_script_verdict_has_no_version(self):
		out = self.add(piece_id="PC-00002", version_id=None, phase="script", verdict="RUN", fixes=None)
		assert_matches_shape(out, "service.verdict_add")
		self.assertEqual((out["phase"], out["version_id"]), ("script", None))

	def test_the_same_judgment_again_returns_the_same_row_without_a_hook(self):
		first = self.add()
		self.reset_hooks()
		again = self.add()
		self.assertEqual(again["id"], first["id"])
		self.assertEqual(len(self.rows("Studio Verdict", piece="PC-00163")), 2)
		self.assertEqual(self.fired("on_verdict_added"), 0)

	def test_a_changed_judgment_is_another_row(self):
		first = self.add()
		second = self.add(verdict="RUN", sell=4.4, pct=84, fixes=None, why="Better now")
		self.assertNotEqual(first["id"], second["id"])
		self.assertEqual(len(self.rows("Studio Verdict", piece="PC-00163")), 3)
		self.assertEqual(self.site.row("Studio Verdict", first["id"])["verdict"], "FIX")

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"piece_id": "PC-00163", "version_id": "PC-00163-v2", "phase": "final", "verdict": "RUN", "judged_on": date(2026, 11, 25), "request_id": "once"}
		first = service.verdict_add(**kw)
		self.reset_hooks()
		self.assertEqual(service.verdict_add(**kw), first)
		self.assertEqual(self.fired("on_verdict_added"), 0)

	def test_refusals(self):
		cases = (
			({"version_id": None}, "VALIDATION", 422, "version_id"),  # final needs a version
			({"phase": "script"}, "VALIDATION", 422, "version_id"),  # script has none
			({"version_id": "PC-00188-v1"}, "VALIDATION", 422, "version_id"),  # another piece's version
			({"phase": "later"}, "VALIDATION", 422, "phase"),
			({"verdict": "MAYBE"}, "VALIDATION", 422, "verdict"),
			({"verdict": "FIX", "fixes": [], "stops": None}, "VALIDATION", 422, "verdict"),
			({"sell": 7}, "VALIDATION", 422, "verdict"),
			({"sell": "high"}, "VALIDATION", 422, "sell"),
			({"judged_on": None}, "VALIDATION", 422, "judged_on"),
			({"piece_id": "PC-99999"}, "NOT_FOUND", 404, None),
			({"version_id": "PC-00163-v9"}, "NOT_FOUND", 404, None),
		)
		for kw, code, status, field in cases:
			with self.subTest(kw=kw):
				self.site.response.clear()
				self.assertIsNone(self.add(**kw))
				self.assertFails(code, status, field)
		self.assertEqual(len(self.rows("Studio Verdict", piece="PC-00163")), 1)


class TestGateAttest(ServiceBase):
	def attest(self, **kw):
		kw.setdefault("piece_id", "PC-00163")
		kw.setdefault("checks", GATES)
		return self.call(service.gate_attest, **kw)

	def test_records_the_attestations_and_returns_the_machine_gate(self):
		out = self.attest()
		assert_matches_shape(out, "service.gate_attest")
		self.assertEqual(out["version_id"], "PC-00163-v2")
		rows = self.rows("Studio Gate Check", piece="PC-00163")
		self.assertEqual(len(rows), 4)
		self.assertEqual({(r["kind"], r["version"], r["ok"]) for r in rows}, {("attest", "PC-00163-v2", 1)})
		self.assertEqual({r["caption_hash"] for r in rows}, {out["caption_hash"]})  # tied to the caption on the post
		self.assertEqual(self.fired("on_gate_check_added"), 4)
		by_key = {c["key"]: c for c in out["checks"]}
		self.assertTrue(all(by_key[k]["ok"] for k in ("voice_en", "voice_ar", "facts", "type")))

	def test_a_repeat_writes_and_fires_nothing(self):
		first = self.attest()
		self.reset_hooks()
		again = self.attest()
		self.assertEqual(again, first)
		self.assertEqual(len(self.rows("Studio Gate Check", piece="PC-00163")), 4)
		self.assertEqual(self.fired("on_gate_check_added"), 0)

	def test_a_changed_result_is_a_new_row_and_the_old_one_stays(self):
		self.attest()
		out = self.attest(checks=[{"check_key": "voice_ar", "ok": False, "detail": "Line 2 reads translated"}])
		self.assertEqual(len(self.rows("Studio Gate Check", piece="PC-00163", check_key="voice_ar")), 2)
		self.assertFalse({c["key"]: c for c in out["checks"]}["voice_ar"]["ok"])
		self.assertEqual(self.fired("on_gate_check_added"), 5)

	def test_a_script_attestation_has_no_version(self):
		out = self.attest(piece_id="PC-00002", checks=GATES[:3])
		assert_matches_shape(out, "service.gate_attest")
		self.assertEqual({r["version"] for r in self.rows("Studio Gate Check", piece="PC-00002")}, {None})

	def test_an_explicit_caption_hash_is_kept(self):
		self.attest(caption_hash="0123456789ab", checks=GATES[:1])
		self.assertEqual(self.rows("Studio Gate Check", piece="PC-00163")[0]["caption_hash"], "0123456789ab")

	def test_a_retry_with_the_same_request_id_changes_nothing(self):
		kw = {"piece_id": "PC-00163", "checks": GATES, "request_id": "once"}
		first = service.gate_attest(**kw)
		self.reset_hooks()
		self.assertEqual(service.gate_attest(**kw), first)
		self.assertEqual(self.fired("on_gate_check_added"), 0)

	def test_refusals(self):
		cases = (
			({"checks": []}, "VALIDATION", "checks"),
			({"checks": [{"check_key": "all", "ok": True}]}, "VALIDATION", "checks"),
			({"checks": [{"check_key": "facts", "ok": False}]}, "VALIDATION", "checks"),
			({"checks": [{"check_key": "facts", "ok": True}, {"check_key": "facts", "ok": True}]}, "VALIDATION", "checks"),
			({"caption_hash": "xyz"}, "VALIDATION", "caption_hash"),
			({"version_id": "PC-00188-v1"}, "VALIDATION", "version_id"),
			({"piece_id": "PC-99999"}, "NOT_FOUND", None),
		)
		for kw, code, field in cases:
			with self.subTest(kw=kw):
				self.site.response.clear()
				self.assertIsNone(self.attest(**kw))
				self.assertFails(code, None, field)
		self.assertEqual(self.rows("Studio Gate Check"), [])


class TestCreativeReadingSet(ServiceBase):
	def test_sets_the_reading_of_a_version_and_a_new_one_replaces_it(self):
		out = self.call(service.creative_reading_set, version_id="PC-00163-v2", reading=READING)
		assert_matches_shape(out, "service.creative_reading_set")
		self.assertEqual(out, {"ok": True})
		row = self.site.row("Studio Creative Reading", "PC-00163-v2::read")
		self.assertEqual((row["text_en"], row["label"], row["read_by"]), ("Thank you", "old", "claude"))
		self.assertEqual(row["prices_json"], "[120, 160]")
		self.call(service.creative_reading_set, version_id="PC-00163-v2", reading={**READING, "text_en": "Thanks"})
		self.assertEqual(len(self.rows("Studio Creative Reading")), 1)
		self.assertEqual(self.site.row("Studio Creative Reading", "PC-00163-v2::read")["text_en"], "Thanks")

	def test_asks_the_lifecycle_to_look_again_once_for_a_version(self):
		self.call(service.creative_reading_set, version_id="PC-00163-v2", reading=READING)
		self.assertEqual(self.hooks["restage"].call_args.args, ("PC-00163",))
		self.assertEqual(self.fired("restage"), 1)

	def test_sets_the_reading_of_an_asset(self):
		self.call(service.creative_reading_set, asset_id="AST-1", reading={"text_en": "Kitchen"})
		self.assertIsNotNone(self.site.row("Studio Creative Reading", "AST-1::read"))
		self.assertEqual(self.fired("restage"), 0)

	def test_refusals(self):
		cases = (
			({"reading": READING}, "VALIDATION", "version_id"),  # no target
			({"version_id": "PC-00163-v2", "asset_id": "AST-1", "reading": READING}, "VALIDATION", "version_id"),
			({"version_id": "PC-00163-v9", "reading": READING}, "NOT_FOUND", None),
			({"asset_id": "AST-9", "reading": READING}, "NOT_FOUND", None),
			({"version_id": "PC-00163-v2", "reading": {"prices": ["a lot"]}}, "VALIDATION", "reading"),
			({"version_id": "PC-00163-v2", "reading": {"label": "newest"}}, "VALIDATION", "reading"),
			({"version_id": "PC-00163-v2", "reading": {"unknown": 1}}, "VALIDATION", "reading"),
			({"version_id": "PC-00163-v2", "reading": "text"}, "VALIDATION", "reading"),
		)
		for kw, code, field in cases:
			with self.subTest(kw=kw):
				self.site.response.clear()
				self.assertIsNone(self.call(service.creative_reading_set, **kw))
				self.assertFails(code, None, field)
		self.assertEqual(self.rows("Studio Creative Reading"), [])


if __name__ == "__main__":
	unittest.main()
