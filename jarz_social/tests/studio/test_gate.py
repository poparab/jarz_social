"""The gate (services.studio.gate): every condition of 12.1 and the machine gate of 12.4, pass and fail."""

import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import gate
from jarz_social.tests.studio import _facts as F
from jarz_social.tests.studio._facts import codes


class TestTextRules(unittest.TestCase):
	def test_banned_whole_word_and_case(self):
		self.assertEqual(gate.banned_hits("A CHEAP treat", F.BANNED), ["CHEAP"])
		self.assertEqual(gate.banned_hits("cheapest", F.BANNED), [])  # not a whole word

	def test_arabic_term_is_a_substring(self):
		self.assertEqual(gate.banned_hits("هاتي جرة كبيرة", F.BANNED), ["جرة"])

	def test_exempt_pattern_ignores_a_hit(self):
		self.assertEqual(gate.banned_hits("in the morning light", F.BANNED), [])
		self.assertEqual(gate.banned_hits("a light dessert", F.BANNED), ["light"])

	def test_needs_pattern_counts_only_matching_hits(self):
		self.assertEqual(gate.banned_hits("top seller of the week", F.BANNED), ["top"])
		self.assertEqual(gate.banned_hits("on top of the jar", F.BANNED), [])

	def test_offer_pattern_is_a_regex(self):
		self.assertEqual(gate.banned_hits("take 20% off now", F.BANNED), ["20% off"])

	def test_blank_text_and_rows(self):
		self.assertEqual(gate.banned_hits("", F.BANNED), [])
		self.assertEqual(gate.banned_hits("cheap", []), [])

	def test_claim_keyword_matching(self):
		self.assertTrue(gate.kw_hit("It is Organic", ["organic"]))
		self.assertFalse(gate.kw_hit("inorganic", ["organic"]))
		self.assertTrue(gate.kw_hit("منتج عضوي طبيعي", ["عضوي"]))

	def test_arabic_first(self):
		self.assertTrue(gate.arabic_first("#tag\n«من أول» x"))
		self.assertFalse(gate.arabic_first("The first spoon"))
		self.assertFalse(gate.arabic_first(""))

	def test_caption_hash_ignores_whitespace(self):
		self.assertEqual(gate.caption_hash("a  b\n c"), gate.caption_hash("a b c"))
		self.assertEqual(gate.caption_hash(""), "da39a3ee5e6b")


class TestMachineGate(unittest.TestCase):
	def run_gate(self, **over):
		f = F.facts(**over)
		return gate.gate_check(f["version"], f)

	def test_good_facts_pass(self):
		self.assertEqual(self.run_gate(), [])

	def test_file(self):
		self.assertIn("gate_file", codes(self.run_gate(version=None)))

	def test_read(self):
		self.assertIn("gate_read", codes(self.run_gate(reading=None)))

	def test_banned_in_caption_script_and_file_text(self):
		for fix in (
			{"posts": [F.post(caption=F.CAPTION + "\ncheap")]},
			{"piece": F.piece(script_opening="a cheap start")},
			{"piece": F.piece(own_text="20% off")},
			{"reading": {"text_ar": "", "text_en": "best jars", "claims": []}},
		):
			self.assertIn("gate_banned", codes(self.run_gate(**fix)), fix)

	def test_spoken_lines_are_not_checked(self):
		p = F.piece(script_lines=[{"lang": "ar", "line": "cheap cheap"}])
		self.assertEqual(self.run_gate(piece=p), [])

	def test_claims(self):
		self.assertIn("gate_claims", codes(self.run_gate(piece=F.piece(script_screen_en="100% organic"))))
		self.assertIn("gate_claims", codes(self.run_gate(reading={"text_ar": "", "text_en": "", "claims": ["nut free"]})))
		approved = [{"claim_id": "x", "status": "APPROVED", "text_en": "x", "keywords": ["organic"]}]
		self.assertEqual(self.run_gate(piece=F.piece(script_screen_en="organic"), claims=approved), [])

	def test_caption_checks(self):
		self.assertIn("gate_caption", codes(self.run_gate(posts=[F.post(caption="")])))
		self.assertIn("gate_caption", codes(self.run_gate(posts=[])))
		self.assertIn("gate_arabic_first", codes(self.run_gate(posts=[F.post(caption="Hello #JarzEgypt")])))
		self.assertIn("gate_jarzegypt", codes(self.run_gate(posts=[F.post(caption="«من أول» #Jarz")])))
		tags = " ".join(f"#t{i}" for i in range(6))
		self.assertIn("gate_format", codes(self.run_gate(posts=[F.post(caption=f"«من» #JarzEgypt {tags}")])))
		self.assertIn("gate_format", codes(self.run_gate(posts=[F.post(caption="«من» #JarzEgypt 🍰🍓🍫")])))

	def test_paid_only_piece_reads_ad_copy_instead_of_a_caption(self):
		p = F.piece(use="Paid only", ad_copy="")
		got = codes(self.run_gate(piece=p, posts=[]))
		self.assertIn("gate_ad_copy", got)
		self.assertNotIn("gate_caption", got)
		p = F.piece(use="Paid only", ad_copy="Primary text")
		atts = F.attestations(**{k: {"caption_hash": gate.caption_hash("Primary text")} for k, _ in gate.ATTESTATIONS})
		self.assertNotIn("gate_ad_copy", codes(self.run_gate(piece=p, posts=[], attestations=atts)))

	def test_gate_post_is_feed_first_then_planned_then_earliest(self):
		posts = [
			F.post(name="a", studio_channel="Trial reel", slot_time="2026-12-01 10:00:00"),
			F.post(name="b", studio_channel="Feed reel", status="Published", slot_time="2026-12-01 09:00:00"),
			F.post(name="c", studio_channel="Feed reel", slot_time="2026-12-03 09:00:00"),
			F.post(name="d", studio_channel="Feed reel", status="Cancelled", slot_time="2026-11-30 09:00:00"),
		]
		self.assertEqual(gate.gate_post(posts)["name"], "c")

	def test_sell(self):
		for v in (
			None,
			{"phase": "script", "verdict": "RUN", "stale": 0},
			{"phase": "final", "verdict": "FIX", "stale": 0},
			{"phase": "final", "verdict": "RUN", "stale": 1},
			{"phase": "final", "verdict": "RUN", "stale": 0, "version": "PC-00001-v0"},
		):
			self.assertIn("gate_sell", codes(self.run_gate(verdict=v)), v)

	def test_the_machine_gate_never_accepts_a_final_drop(self):
		"""12.4: a final verdict that is not RUN fails, for every piece (12.1 only lets a DROP enter review)."""
		drop = {"phase": "final", "verdict": "DROP", "stale": 0}
		for use in ("Feed only", "Trial only", "Feed + paid"):
			self.assertIn("gate_sell", codes(self.run_gate(verdict=drop, piece=F.piece(use=use))), use)

	def test_each_attestation(self):
		for key in ("voice_en", "voice_ar", "facts", "type"):
			self.assertIn("gate_" + key, codes(self.run_gate(attestations=F.attestations(**{key: None}))), key)
			self.assertIn("gate_" + key, codes(self.run_gate(attestations=F.attestations(**{key: {"ok": 0, "detail": "bad"}}))))
			# an attestation on another file or another caption no longer counts
			self.assertIn("gate_" + key, codes(self.run_gate(attestations=F.attestations(**{key: {"version": "PC-00001-v0"}}))))
			self.assertIn("gate_" + key, codes(self.run_gate(attestations=F.attestations(**{key: {"caption_hash": "000000000000"}}))))

	def test_report_shape(self):
		f = F.facts(attestations=F.attestations(type=None))
		rep = gate.gate_report(f["version"], f)
		self.assertFalse(rep["ok"])
		self.assertEqual(rep["version"], "PC-00001-v1")
		self.assertEqual(rep["post"], "SP-1")
		self.assertTrue(any(c["key"] == "type" and not c["ok"] for c in rep["checks"]))
		self.assertEqual(len(rep["fails"]), 1)


class TestStageConditions(unittest.TestCase):
	def problems(self, to, piece=None, **over):
		f = F.facts(**over)
		if piece is not None:
			f["piece"] = piece
		return gate.gate_problems(f["piece"], to, f)

	def script_piece(self, **kw):
		return F.piece(stage="Idea", **kw)

	def script_facts(self, **kw):
		atts = F.attestations(**{k: {"version": None, "caption_hash": gate.caption_hash("")} for k in gate.SCRIPT_ATTESTATIONS})
		return dict(version=None, verdict=None, posts=[], attestations=atts, **kw)

	def test_idea_to_script_passes(self):
		self.assertEqual(self.problems("Script", self.script_piece(), **self.script_facts()), [])

	def test_labels_set(self):
		for field in ("format", "use", "persona", "situation", "layer", "level"):
			p = self.script_piece(**{field: ""})
			self.assertIn("labels_missing", codes(self.problems("Script", p, **self.script_facts())), field)
		p = self.script_piece(flavours=[])
		self.assertIn("labels_missing", codes(self.problems("Script", p, **self.script_facts())))
		p = self.script_piece(flavours=[], no_flavour=1)
		self.assertEqual(self.problems("Script", p, **self.script_facts()), [])

	def test_script_exists(self):
		p = self.script_piece(script_opening="", script_lines=[])
		self.assertIn("script_missing", codes(self.problems("Script", p, **self.script_facts())))
		p = self.script_piece(script_opening="", script_lines=[{"lang": "ar", "line": "x"}])
		self.assertNotIn("script_missing", codes(self.problems("Script", p, **self.script_facts())))

	def test_three_script_attestations(self):
		for key in gate.SCRIPT_ATTESTATIONS:
			f = self.script_facts()
			f["attestations"] = dict(f["attestations"])
			f["attestations"].pop(key)
			self.assertIn("attest_" + key, codes(self.problems("Script", self.script_piece(), **f)))
		f = self.script_facts()
		f["attestations"] = {**f["attestations"], "voice_en": {**f["attestations"]["voice_en"], "ok": 0, "detail": "no"}}
		self.assertIn("attest_voice_en", codes(self.problems("Script", self.script_piece(), **f)))

	def test_script_banned_words_and_claims(self):
		p = self.script_piece(script_screen_en="cheap and organic")
		got = codes(self.problems("Script", p, **self.script_facts()))
		self.assertIn("script_banned", got)
		self.assertIn("script_claims", got)

	def test_flavour_must_be_out_on_the_planned_date(self):
		fl = [{"flavour": "mango", "status": "coming", "available_from": "2026-12-10", "available_to": None, "launch_moments": []}]
		f = self.script_facts(flavours=fl)
		f["posts"] = [F.post(slot_time="2026-12-01 20:00:00")]
		f["attestations"] = {
			k: {**v, "caption_hash": gate.caption_hash(F.CAPTION)} for k, v in f["attestations"].items()
		}
		self.assertIn("flavour_date", codes(self.problems("Script", self.script_piece(), **f)))
		# pinned to the launch moment: allowed
		fl[0]["launch_moments"] = ["MOM-1"]
		f["posts"] = [F.post(slot_time="2026-12-01 20:00:00", moment="MOM-1")]
		self.assertNotIn("flavour_date", codes(self.problems("Script", self.script_piece(), **f)))

	def test_to_shoot_needs_run_shots_briefs_and_references(self):
		p = F.piece(stage="Script")
		ok_shot = {"name": "SH-1", "archived": 0, "done": 0, "has_brief": True, "ref_ok": True}
		run = {"phase": "script", "verdict": "RUN", "stale": 0}
		self.assertEqual(self.problems("To shoot", p, verdict=run, shots=[ok_shot]), [])
		self.assertIn("sell_needed", codes(self.problems("To shoot", p, verdict=None, shots=[ok_shot])))
		self.assertIn("sell_needed", codes(self.problems("To shoot", p, verdict={**run, "stale": 1}, shots=[ok_shot])))
		self.assertIn("sell_needed", codes(self.problems("To shoot", p, verdict={**run, "verdict": "FIX"}, shots=[ok_shot])))
		self.assertIn("no_shots", codes(self.problems("To shoot", p, verdict=run, shots=[])))
		self.assertIn("shot_brief_missing", codes(self.problems("To shoot", p, verdict=run, shots=[{**ok_shot, "has_brief": False}])))
		self.assertIn("shot_ref_missing", codes(self.problems("To shoot", p, verdict=run, shots=[{**ok_shot, "ref_ok": False}])))
		# an archived shot does not count
		self.assertEqual(self.problems("To shoot", p, verdict=run, shots=[ok_shot, {**ok_shot, "archived": 1, "ref_ok": False}]), [])

	def test_script_to_edit_needs_a_reason_and_no_shoot(self):
		run = {"phase": "script", "verdict": "RUN", "stale": 0}
		p = F.piece(stage="Script", route="Flow 3D static")
		self.assertIn("skip_reason_needed", codes(self.problems("To edit", p, verdict=run, shots=[])))
		p = F.piece(stage="Script", route="Flow 3D static", skip_shoot_reason="stock")
		self.assertEqual(self.problems("To edit", p, verdict=run, shots=[]), [])
		p = F.piece(stage="Script", route="Real shoot", skip_shoot_reason="x")
		self.assertIn("needs_shoot", codes(self.problems("To edit", p, verdict=run, shots=[])))
		p = F.piece(stage="Script", route="", skip_shoot_reason="x")
		self.assertIn("needs_shoot", codes(self.problems("To edit", p, verdict=run, shots=[{"name": "SH-1", "archived": 0}])))

	def test_automatic_stages_are_never_typed_in(self):
		for to in ("Scheduled", "Posted", "Read"):
			self.assertEqual(codes(self.problems(to, F.piece(stage="Approved"))), ["comes_by_itself"])
		self.assertEqual(codes(self.problems("To edit", F.piece(stage="To shoot"))), ["comes_by_itself"])
		self.assertEqual(codes(self.problems("To edit", F.piece(stage="In review"))), ["comes_by_itself"])

	def test_in_review_passes_when_everything_holds(self):
		self.assertEqual(self.problems("In review"), [])

	def test_in_review_needs_version_verdict_slot_and_machine_gate(self):
		self.assertIn("no_version", codes(self.problems("In review", version=None)))
		self.assertEqual(self.problems("In review", verdict=None), [])  # review is open: no verdict needed to enter
		self.assertEqual(self.problems("In review", verdict={"phase": "final", "verdict": "FIX", "stale": 0}), [])
		self.assertEqual(self.problems("In review", verdict={"phase": "script", "verdict": "RUN", "stale": 1}), [])
		self.assertIn("no_slot", codes(self.problems("In review", posts=[])))
		self.assertIn("no_slot", codes(self.problems("In review", posts=[F.post(slot_time=None)])))
		self.assertIn("no_slot", codes(self.problems("In review", posts=[F.post(status="Cancelled")])))
		self.assertEqual(self.problems("In review", attestations=F.attestations(type=None), reading=None), [])  # machine gate is for Approve

	def test_parked_piece_needs_no_slot(self):
		p = F.piece(parked="waiting for the launch")
		self.assertNotIn("no_slot", codes(self.problems("In review", p, posts=[])))

	def test_final_drop_enters_review_for_feed_only(self):
		drop = {"phase": "final", "verdict": "DROP", "stale": 0}
		self.assertEqual(self.problems("In review", F.piece(use="Feed only"), verdict=drop), [])
		self.assertEqual(self.problems("In review", F.piece(use="Feed + paid"), verdict=drop), [])

	def test_going_back_is_not_gated_except_into_review(self):
		self.assertEqual(self.problems("Script", F.piece(stage="In review", script_opening="", script_lines=[])), [])
		self.assertEqual(self.problems("To shoot", F.piece(stage="In review"), verdict=None, shots=[]), [])
		self.assertEqual(self.problems("In review", F.piece(stage="Approved"), verdict=None), [])

	def test_a_waived_piece_skips_only_the_checks_that_need_rows_the_old_system_never_stored(self):
		w = F.piece(stage="Approved", legacy_gate_waived=1)
		self.assertEqual(self.problems("In review", w, attestations={}, reading=None), [])
		self.assertEqual(codes(self.problems("Posted", w)), ["comes_by_itself"])
		# everything else still applies
		self.assertEqual(self.problems("In review", w, verdict=None, attestations={}), [])  # review is open: no verdict at entry
		bad = F.piece(stage="Approved", legacy_gate_waived=1, own_text="cheap")
		self.assertIn("gate_banned", codes(gate.gate_check(F.facts(piece=bad, attestations={})["version"], F.facts(piece=bad, attestations={}))))
		self.assertIn("no_slot", codes(self.problems("In review", w, posts=[], attestations={})))
		f = F.facts(piece=w, attestations={}, reading=None)
		self.assertEqual(gate.gate_check(f["version"], f), [])
		f = F.facts(piece=F.piece(legacy_gate_waived=0), attestations={}, reading=None)
		self.assertEqual(
			set(codes(gate.gate_check(f["version"], f))),
			{"gate_read", "gate_voice_en", "gate_voice_ar", "gate_facts", "gate_type"},
		)

	def test_final_drop_enters_review_for_feed_only_but_the_machine_gate_still_refuses_it(self):
		drop = {"phase": "final", "verdict": "DROP", "stale": 0}
		f = F.facts(piece=F.piece(use="Feed only"), verdict=drop)
		self.assertEqual(gate.gate_problems(f["piece"], "In review", f), [])
		self.assertIn("gate_sell", codes(gate.gate_check(f["version"], f)))

	def test_approval_problems(self):
		p = F.piece(stage="In review")
		f = F.facts(piece=p)
		self.assertEqual(gate.approval_problems(p, f), [])
		f = F.facts(piece=p, attestations=F.attestations(facts=None))
		self.assertEqual(codes(gate.approval_problems(p, f)), ["gate_facts"])
		f = F.facts(piece=p)
		f["version"] = {**f["version"], "review_outcome": "Fix"}
		self.assertIn("already_decided", codes(gate.approval_problems(p, f)))

	def test_story_skip_to_approved(self):
		p = F.piece(stage="Script", format="story", use="Stories only")
		f = F.facts(piece=p, posts=[F.post(studio_channel="Story", posting_mode="By hand")])
		f["version"] = {**f["version"], "n_frames": 3}
		self.assertEqual(gate.approval_problems(p, f), [])
		self.assertIn("story_by_system", codes(gate.approval_problems(p, F.facts(piece=p, version=f["version"]))))
		f["version"] = {**f["version"], "n_frames": 0}
		self.assertIn("no_frames", codes(gate.approval_problems(p, f)))
		self.assertIn("not_a_story", codes(gate.approval_problems(F.piece(stage="Script"), F.facts())))


if __name__ == "__main__":
	unittest.main()
