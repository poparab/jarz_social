"""The piece lifecycle (services.studio.lifecycle): allowed moves, refused moves, the stage derived from the
facts, and the automatic hooks (idempotent, parked pieces stay)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import gate, lifecycle, lifecycle_facts
from jarz_social.services.studio.errors import StudioGateError, StudioNotPermittedError, StudioValidationError
from jarz_social.tests.studio import _facts as F
from jarz_social.tests.studio._facts import codes
from jarz_social.tests.studio._stub import FakeSite

FOUNDER = {"roles": ["Studio Founder"], "person": "abdelrahman"}
LEAD = {"roles": ["Studio Marketing Lead"], "person": "ali"}
CREATOR = {"roles": ["Studio Creator"], "person": "sara"}
STORY = {"roles": ["Studio Story Lead"], "person": "reem"}
CLAUDE = {"roles": ["Studio Service"], "person": "claude"}


def to_s(moves):
	return sorted((m["action"], m["to"]) for m in moves)


class TestAllowedMoves(unittest.TestCase):
	def moves(self, stage, actor, **kw):
		return lifecycle.allowed_moves(F.piece(stage=stage, **kw), actor)

	def test_idea_to_script_by_claude_lead_founder_and_the_owner(self):
		for actor in (CLAUDE, LEAD, FOUNDER, {"roles": ["Studio Creator"], "person": "ali"}):
			self.assertIn(("move", "Script"), to_s(self.moves("Idea", actor)))
		self.assertNotIn(("move", "Script"), to_s(self.moves("Idea", CREATOR)))  # not the owner (ali)
		self.assertNotIn(("move", "Script"), to_s(self.moves("Idea", STORY)))

	def test_script_moves_belong_to_founder_and_lead(self):
		got = to_s(self.moves("Script", LEAD, route="Flow 3D static"))
		self.assertIn(("move", "To shoot"), got)
		self.assertIn(("move", "To edit"), got)
		self.assertEqual(self.moves("Script", CREATOR), [])
		# a shoot route cannot skip the shoot
		self.assertNotIn(("move", "To edit"), to_s(self.moves("Script", LEAD, route="Real shoot")))

	def test_the_skip_move_needs_a_reason(self):
		m = [m for m in self.moves("Script", LEAD, route="") if m["to"] == "To edit"][0]
		self.assertTrue(m["reason_required"])

	def test_story_lead_can_approve_a_story_from_script(self):
		p = dict(format="story", use="Stories only")
		self.assertIn(("move", "Approved"), to_s(self.moves("Script", STORY, **p)))
		self.assertNotIn(("move", "Approved"), to_s(self.moves("Script", STORY)))  # a reel
		self.assertNotIn(("move", "Approved"), to_s(self.moves("Script", LEAD, **p)))

	def test_to_edit_to_review_and_automatic_stages_are_not_offered(self):
		self.assertEqual(to_s(self.moves("To edit", LEAD)), [("move", "In review"), ("park", None)])
		for stage in ("To shoot", "Scheduled", "Posted", "Read"):
			for m in self.moves(stage, FOUNDER):
				if m["action"] == "move":
					self.assertNotIn(m["to"], ("To edit", "Scheduled", "Posted", "Read"), stage)

	def test_in_review_actions(self):
		lead = to_s(self.moves("In review", LEAD))
		self.assertEqual(lead, [("move", "Idea"), ("move", "Script"), ("move", "To shoot"), ("park", None)])
		founder = to_s(self.moves("In review", FOUNDER))
		self.assertIn(("approve", "Approved"), founder)
		self.assertIn(("fix", "To edit"), founder)
		self.assertNotIn(("approve", "Approved"), to_s(self.moves("Approved", FOUNDER)))
		self.assertIn(("fix", "To edit"), to_s(self.moves("Approved", FOUNDER)))
		self.assertIn(("fix", "To edit"), to_s(self.moves("Scheduled", FOUNDER)))

	def test_later_stages_can_go_back_to_review_unless_posted(self):
		for stage in ("Approved", "Scheduled"):
			self.assertIn(("move", "In review"), to_s(self.moves(stage, LEAD)))
		facts = {"posts": [{"status": "Published"}]}
		got = lifecycle.allowed_moves(F.piece(stage="Posted"), LEAD, facts)
		self.assertNotIn(("move", "In review"), to_s(got))
		self.assertNotIn(("fix", "To edit"), to_s(lifecycle.allowed_moves(F.piece(stage="Posted"), FOUNDER, facts)))

	def test_a_parked_piece_can_only_be_unparked(self):
		self.assertEqual(self.moves("Script", LEAD, parked="waiting"), [{"action": "unpark", "to": None, "reason_required": False}])
		self.assertEqual(self.moves("Script", CREATOR, parked="waiting"), [])

	def test_archived_pieces_offer_nothing(self):
		self.assertEqual(self.moves("Script", FOUNDER, archived=1), [])

	def test_system_manager_counts_as_founder_and_lead(self):
		got = to_s(self.moves("In review", {"roles": ["System Manager"]}))
		self.assertIn(("approve", "Approved"), got)
		self.assertIn(("move", "Idea"), got)


class TestMoveProblems(unittest.TestCase):
	def problems(self, stage, to, actor, **over):
		f = F.facts(**over)
		f["piece"] = F.piece(stage=stage)
		return lifecycle.move_problems(f["piece"], to, actor, f)

	def test_allowed_move_with_a_passing_gate(self):
		self.assertEqual(self.problems("To edit", "In review", LEAD), [])

	def test_a_gate_failure_is_returned(self):
		self.assertIn("no_version", codes(self.problems("To edit", "In review", LEAD, version=None)))
		self.assertEqual(self.problems("To edit", "In review", LEAD, attestations=F.attestations(voice_en=None), verdict=None), [])  # review is open

	def test_a_creator_cannot_send_to_review(self):
		self.assertEqual(codes(self.problems("To edit", "In review", CREATOR)), ["not_permitted"])

	def test_automatic_stages_come_by_themselves(self):
		for stage, to in (("To shoot", "To edit"), ("Approved", "Scheduled"), ("Scheduled", "Posted"), ("Posted", "Read")):
			self.assertEqual(codes(self.problems(stage, to, FOUNDER)), ["comes_by_itself"])

	def test_a_move_that_is_not_in_the_table(self):
		self.assertEqual(codes(self.problems("Idea", "To shoot", FOUNDER)), ["no_such_move"])
		self.assertEqual(codes(self.problems("Idea", "Idea", FOUNDER)), ["no_such_move"])
		self.assertEqual(codes(self.problems("Script", "Read", FOUNDER)), ["comes_by_itself"])

	def test_parked_and_archived_pieces_do_not_move(self):
		f = F.facts()
		self.assertEqual(codes(lifecycle.move_problems(F.piece(parked="x"), "In review", LEAD, f)), ["parked"])
		self.assertEqual(codes(lifecycle.move_problems(F.piece(archived=1), "In review", LEAD, f)), ["archived"])

	def test_back_to_review_from_posted_is_refused_once_published(self):
		f = F.facts(posts=[F.post(status="Published")])
		self.assertEqual(codes(lifecycle.move_problems(F.piece(stage="Posted"), "In review", LEAD, f)), ["already_posted"])

	def test_waived_piece_moves_without_attestations_and_readings(self):
		f = F.facts(attestations={}, reading=None)
		p = F.piece(stage="Approved", legacy_gate_waived=1)
		self.assertEqual(lifecycle.move_problems(p, "In review", LEAD, f), [])
		p = F.piece(stage="Approved", legacy_gate_waived=0)
		self.assertEqual(lifecycle.move_problems(p, "In review", LEAD, f), [])  # review is open: no machine gate at entry

	def test_script_to_edit_with_and_without_a_reason(self):
		run = {"phase": "script", "verdict": "RUN", "stale": 0}
		p = F.piece(stage="Script", route="Flow 3D static")
		self.assertIn("skip_reason_needed", codes(lifecycle.move_problems(p, "To edit", LEAD, F.facts(verdict=run, shots=[]))))
		self.assertEqual(lifecycle.move_problems(p, "To edit", LEAD, F.facts(verdict=run, shots=[], reason="stock footage")), [])


class TestDeriveStage(unittest.TestCase):
	def derive(self, stage, facts=None, **piece):
		f = facts or F.facts()
		p = F.piece(stage=stage, **piece)
		f["piece"] = p
		return lifecycle.derive_stage(p, f)

	def version(self, outcome="", **kw):
		return {"name": "PC-00001-v1", "is_current": 1, "review_outcome": outcome, "review_reason": kw.get("reason", ""), "n_frames": 0}

	def test_all_shots_filmed_moves_to_shoot_to_to_edit(self):
		shots = [{"name": "a", "archived": 0, "done": 1}, {"name": "b", "archived": 0, "done": 1}, {"name": "c", "archived": 1, "done": 0}]
		# no version yet, so it stops at To edit
		self.assertEqual(self.derive("To shoot", F.facts(version=None, shots=shots)), "To edit")

	def test_an_unfinished_or_empty_shoot_does_not_move(self):
		shots = [{"name": "a", "archived": 0, "done": 1}, {"name": "b", "archived": 0, "done": 0}]
		self.assertEqual(self.derive("To shoot", F.facts(version=None, shots=shots)), "To shoot")
		self.assertEqual(self.derive("To shoot", F.facts(version=None, shots=[])), "To shoot")

	def test_a_version_with_everything_in_place_goes_to_review(self):
		self.assertEqual(self.derive("To edit"), "In review")

	def test_a_version_with_a_gap_stays_in_to_edit(self):
		for over in (
			{"posts": []},
			{"version": None},
		):
			self.assertEqual(self.derive("To edit", F.facts(**over)), "To edit", over)

	def test_the_chain_runs_through(self):
		shots = [{"name": "a", "archived": 0, "done": 1}]
		self.assertEqual(self.derive("To shoot", F.facts(shots=shots)), "In review")

	def test_approved_outcome_gives_approved_or_scheduled(self):
		f = F.facts(version=self.version("Approved"), posts=[])
		self.assertEqual(self.derive("In review", f), "Approved")
		f = F.facts(version=self.version("Approved"), posts=[F.post(status="Scheduled")])
		self.assertEqual(self.derive("In review", f), "Scheduled")
		self.assertEqual(self.derive("Approved", f), "Scheduled")

	def test_a_post_for_another_version_does_not_schedule(self):
		f = F.facts(version=self.version("Approved"), posts=[F.post(studio_version="PC-00001-v0")])
		self.assertEqual(self.derive("Approved", f), "Approved")

	def test_removing_the_slot_sends_scheduled_back_to_approved(self):
		f = F.facts(version=self.version("Approved"), posts=[F.post(status="Cancelled")])
		self.assertEqual(self.derive("Scheduled", f), "Approved")
		f = F.facts(version=self.version("Approved"), posts=[F.post(slot_time=None)])
		self.assertEqual(self.derive("Scheduled", f), "Approved")

	def test_fix_sends_back_to_to_edit(self):
		f = F.facts(version=self.version("Fix", reason="captions"))
		for stage in ("In review", "Approved", "Scheduled"):
			self.assertEqual(self.derive(stage, f), "To edit", stage)
		self.assertEqual(self.derive("To edit", f), "To edit")

	def test_cleared_review_goes_back_to_in_review(self):
		f = F.facts(version=self.version(""), any_approved=False)
		self.assertEqual(self.derive("Approved", f), "In review")
		self.assertEqual(self.derive("Scheduled", f), "In review")

	def test_a_newer_unreviewed_version_does_not_pull_an_approved_piece_back(self):
		f = F.facts(version=self.version(""), any_approved=True, posts=[F.post(status="Scheduled")])
		self.assertEqual(self.derive("Scheduled", f), "Scheduled")
		self.assertEqual(self.derive("Approved", F.facts(version=self.version(""), any_approved=True, posts=[])), "Approved")

	def test_published_post_gives_posted_and_72h_read_gives_read(self):
		f = F.facts(version=self.version("Approved"), posts=[F.post(status="Published")])
		for stage in ("In review", "Approved", "Scheduled", "Posted"):
			self.assertEqual(self.derive(stage, f), "Posted", stage)
		f = F.facts(version=self.version("Approved"), posts=[F.post(status="Published", has_72h=True)])
		for stage in ("Approved", "Scheduled", "Posted", "Read"):
			self.assertEqual(self.derive(stage, f), "Read", stage)

	def test_a_read_without_a_published_post_does_not_count(self):
		f = F.facts(version=self.version("Approved"), posts=[F.post(status="Scheduled", has_72h=True)])
		self.assertEqual(self.derive("Scheduled", f), "Scheduled")

	def test_the_system_never_moves_a_posted_piece_back(self):
		f = F.facts(version=self.version("Fix"), posts=[F.post(status="Published")])
		self.assertEqual(self.derive("Posted", f), "Posted")
		self.assertEqual(self.derive("Read", F.facts(version=None, posts=[F.post(status="Published", has_72h=True)])), "Read")

	def test_parked_archived_idea_and_script_never_move(self):
		f = F.facts(posts=[F.post(status="Published", has_72h=True)])
		self.assertEqual(self.derive("Approved", f, parked="waiting"), "Approved")
		self.assertEqual(self.derive("Approved", f, archived=1), "Approved")
		self.assertEqual(self.derive("Idea", f), "Idea")
		self.assertEqual(self.derive("Script", f), "Script")

	def test_a_waived_piece_is_left_alone_unless_the_facts_move_it_forward(self):
		bare = F.facts(version=None, posts=[F.post(status="Scheduled")], any_approved=False)
		self.assertEqual(self.derive("Scheduled", bare, legacy_gate_waived=1), "Scheduled")
		self.assertEqual(self.derive("Approved", bare, legacy_gate_waived=1), "Scheduled")
		self.assertEqual(self.derive("To edit", F.facts(), legacy_gate_waived=1), "To edit")

	def test_story_for_stories_only_stays_approved(self):
		f = F.facts(version=self.version(""), posts=[])
		self.assertEqual(self.derive("Approved", f, format="story", use="Stories only"), "Approved")

	def test_idempotent(self):
		f = F.facts(version=self.version("Approved"), posts=[F.post(status="Scheduled")])
		once = self.derive("In review", f)
		self.assertEqual(self.derive(once, f), once)


class LifecycleSite(unittest.TestCase):
	"""Glue over the in-memory site: pieces are rows, the facts are what the test says they are."""

	def setUp(self):
		self.site = FakeSite(self)
		self.site.login("ali@example.test", ["Studio Marketing Lead"])
		frappe.flags = SimpleNamespace()
		self.addCleanup(lambda: setattr(frappe, "flags", None))
		self.facts = F.facts()
		self.notices = []
		for target, value in (
			(lifecycle_facts, "load_facts"),
			(lifecycle_facts, "users_with_role"),
			(lifecycle_facts, "owner_users"),
		):
			p = mock.patch.object(target, value, getattr(self, "_fake_" + value))
			p.start()
			self.addCleanup(p.stop)
		p = mock.patch.object(lifecycle.notify, "notify", lambda *a, **k: self.notices.append((a, k)) or [])
		p.start()
		self.addCleanup(p.stop)

	def _fake_load_facts(self, name, piece=None):
		f = dict(self.facts)
		f["piece"] = piece or lifecycle_facts.piece_dict(name)
		return f

	def _fake_users_with_role(self, role):
		return {"Studio Founder": ["founder@example.test"], "Studio Marketing Lead": ["ali@example.test"]}.get(role, [])

	def _fake_owner_users(self, piece):
		return ["owner@example.test"]

	def piece(self, stage="To edit", **kw):
		row = F.piece(stage=stage, **kw)
		row["flavours"] = [{"flavour": f} for f in row["flavours"]]
		self.site.add("Studio Piece", **row)
		return row["name"]

	def stage(self, name="PC-00001"):
		return self.site.row("Studio Piece", name)["stage"]

	def events(self):
		return [a[0][0] for a in self.notices]


class TestRestageAndHooks(LifecycleSite):
	def test_version_with_everything_puts_the_piece_in_review_and_tells_the_founder(self):
		name = self.piece("To edit")
		self.assertEqual(lifecycle.on_version_added({"piece": name, "name": "PC-00001-v1"}), "In review")
		self.assertEqual(self.stage(), "In review")
		self.assertEqual(self.events(), ["version_waiting"])
		args = self.notices[0][0]
		self.assertEqual(args[1], ["founder@example.test"])
		self.assertEqual(args[5], "/inbox/approve/PC-00001-v1")

	def test_repeat_calls_change_nothing_and_say_nothing(self):
		name = self.piece("To edit")
		lifecycle.on_version_added({"piece": name})
		before = dict(self.site.row("Studio Piece", name))
		self.assertIsNone(lifecycle.on_version_added({"piece": name}))
		self.assertIsNone(lifecycle.restage(name))
		self.assertEqual(self.site.row("Studio Piece", name)["stage"], before["stage"])
		self.assertEqual(self.events(), ["version_waiting"])

	def test_version_given_as_a_name_is_looked_up(self):
		name = self.piece("To edit")
		self.site.add("Studio Version", name="PC-00001-v1", piece=name)
		self.assertEqual(lifecycle.on_version_added("PC-00001-v1"), "In review")

	def test_missing_gate_condition_keeps_to_edit(self):
		name = self.piece("To edit")
		self.facts = F.facts(posts=[])  # no dated post and no campaign: no_slot still holds it
		self.assertIsNone(lifecycle.on_version_added({"piece": name}))
		self.assertEqual(self.stage(), "To edit")
		self.assertEqual(self.notices, [])

	def test_a_parked_piece_does_not_move(self):
		name = self.piece("To edit", parked="waiting for launch")
		self.assertIsNone(lifecycle.on_version_added({"piece": name}))
		self.assertEqual(self.stage(), "To edit")

	def test_shot_ticked_moves_every_piece_of_the_shot(self):
		a, b = self.piece("To shoot"), None
		self.site.add("Studio Piece", **{**{k: v for k, v in self.site.row("Studio Piece", a).items() if k not in ("name", "creation", "modified")}, "name": "PC-00002"})
		self.facts = F.facts(version=None, shots=[{"name": "SH-1", "archived": 0, "done": 1}])
		shot = {"pieces": [{"piece": "PC-00001"}, {"piece": "PC-00002"}]}
		self.assertEqual(lifecycle.on_shot_ticked(shot), ["PC-00001", "PC-00002"])
		self.assertEqual(self.stage("PC-00001"), "To edit")
		self.assertEqual(self.stage("PC-00002"), "To edit")
		self.assertEqual(lifecycle.on_shot_ticked(shot), [])  # again: nothing moves

	def test_shot_given_as_a_name_reads_its_pieces(self):
		name = self.piece("To shoot")
		self.site.add("Studio Shot Piece", parent="SH-1", parenttype="Studio Shot", piece=name)
		self.facts = F.facts(version=None, shots=[{"name": "SH-1", "archived": 0, "done": 1}])
		self.assertEqual(lifecycle.on_shot_ticked("SH-1"), [name])

	def test_review_approved_then_scheduled_then_back_to_approved(self):
		name = self.piece("In review")
		self.facts = F.facts(version={**F.facts()["version"], "review_outcome": "Approved"}, posts=[])
		self.assertEqual(lifecycle.on_review_changed({"piece": name}), "Approved")
		self.facts = F.facts(version={**F.facts()["version"], "review_outcome": "Approved"}, posts=[F.post(status="Scheduled")])
		self.site.add("Social Post", name="SP-1", studio_piece=name)
		self.assertEqual(lifecycle.on_post_changed("SP-1"), "Scheduled")
		self.facts = F.facts(version={**F.facts()["version"], "review_outcome": "Approved"}, posts=[F.post(slot_time=None)])
		self.assertEqual(lifecycle.on_post_changed({"studio_piece": name}), "Approved")
		self.assertIsNone(lifecycle.on_post_changed({"studio_piece": name}))

	def test_fix_goes_back_to_to_edit_with_the_reason_and_tells_the_owner(self):
		name = self.piece("In review")
		self.facts = F.facts(version={**F.facts()["version"], "review_outcome": "Fix", "review_reason": "captions too small"})
		self.assertEqual(lifecycle.on_review_changed({"piece": name}), "To edit")
		self.assertIn("Sent back: captions too small", self.site.row("Studio Piece", name)["note"])
		self.assertEqual(self.events(), ["sent_back"])
		self.assertEqual(self.notices[0][0][1], ["owner@example.test"])
		self.assertEqual(self.notices[0][0][5], "/pieces/PC-00001")
		lifecycle.on_review_changed({"piece": name})  # again: no second line, no second notice
		self.assertEqual(self.site.row("Studio Piece", name)["note"].count("Sent back:"), 1)
		self.assertEqual(len(self.notices), 1)

	def test_cleared_review_goes_back_to_in_review(self):
		name = self.piece("Approved")
		self.facts = F.facts(version={**F.facts()["version"], "review_outcome": ""}, posts=[])
		self.assertEqual(lifecycle.on_review_changed({"piece": name}), "In review")

	def test_published_post_makes_it_posted_and_tells_founder_and_lead(self):
		name = self.piece("Scheduled")
		self.site.add("Social Post", name="SP-1", studio_piece=name)
		self.facts = F.facts(version={**F.facts()["version"], "review_outcome": "Approved"}, posts=[F.post(status="Published")])
		self.assertEqual(lifecycle.on_post_published("SP-1"), "Posted")
		self.assertEqual(self.events(), ["post_published"])
		self.assertEqual(self.notices[0][0][1], ["founder@example.test", "ali@example.test"])
		self.assertEqual(self.notices[0][0][5], "/calendar/post/SP-1")

	def test_a_filed_72h_read_makes_it_read(self):
		name = self.piece("Posted")
		self.site.add("Social Post", name="SP-1", studio_piece=name)
		self.facts = F.facts(version={**F.facts()["version"], "review_outcome": "Approved"}, posts=[F.post(status="Published", has_72h=True)])
		self.assertEqual(lifecycle.on_read_filed("SP-1"), "Read")
		self.assertIsNone(lifecycle.on_read_filed("SP-1"))

	def test_notification_failure_never_breaks_the_transition(self):
		name = self.piece("To edit")
		with mock.patch.object(lifecycle.notify, "notify", side_effect=RuntimeError("push down")):
			self.assertEqual(lifecycle.on_version_added({"piece": name}), "In review")
		self.assertEqual(self.stage(), "In review")
		with mock.patch.object(lifecycle_facts, "users_with_role", side_effect=RuntimeError("no db")):
			name2 = self.piece("To edit", name="PC-00002")
			self.assertEqual(lifecycle.on_version_added({"piece": name2}), "In review")

	def test_restage_is_driven_by_facts_not_by_the_caller(self):
		name = self.piece("To edit")
		self.facts = F.facts(version=None)
		self.assertIsNone(lifecycle.on_review_changed({"piece": name}))
		self.assertIsNone(lifecycle.on_post_published({"studio_piece": name, "name": None}))
		self.assertEqual(self.stage(), "To edit")


class TestMove(LifecycleSite):
	def test_script_to_to_shoot(self):
		name = self.piece("Script")
		shot = {"name": "SH-1", "archived": 0, "done": 0, "has_brief": True, "ref_ok": True}
		self.facts = F.facts(version=None, verdict={"phase": "script", "verdict": "RUN", "stale": 0}, shots=[shot])
		self.assertEqual(lifecycle.move(name, "To shoot", LEAD), "To shoot")
		self.assertEqual(self.stage(), "To shoot")

	def test_a_refused_move_raises_with_the_problems_and_changes_nothing(self):
		name = self.piece("Script")
		self.facts = F.facts(version=None, verdict=None, shots=[])
		with self.assertRaises(StudioGateError) as cm:
			lifecycle.move(name, "To shoot", LEAD)
		got = codes(cm.exception.problems)
		self.assertIn("sell_needed", got)
		self.assertIn("no_shots", got)
		self.assertEqual(self.stage(), "Script")

	def test_wrong_role_is_not_permitted(self):
		name = self.piece("To edit")
		with self.assertRaises(StudioNotPermittedError):
			lifecycle.move(name, "In review", CREATOR)
		self.assertEqual(self.stage(), "To edit")

	def test_an_automatic_stage_cannot_be_typed_in(self):
		name = self.piece("Approved")
		with self.assertRaises(StudioGateError) as cm:
			lifecycle.move(name, "Scheduled", FOUNDER)
		self.assertEqual(codes(cm.exception.problems), ["comes_by_itself"])

	def test_script_to_edit_stores_the_reason(self):
		name = self.piece("Script", route="Flow 3D static")
		self.facts = F.facts(version=None, verdict={"phase": "script", "verdict": "RUN", "stale": 0}, shots=[], posts=[])
		with self.assertRaises(StudioGateError):
			lifecycle.move(name, "To edit", LEAD)
		self.assertEqual(lifecycle.move(name, "To edit", LEAD, reason="Flow render, nothing to film"), "To edit")
		self.assertEqual(self.site.row("Studio Piece", name)["skip_shoot_reason"], "Flow render, nothing to film")

	def test_the_waiver_stays_through_moves_that_keep_it_meaningful(self):
		name = self.piece("Approved", legacy_gate_waived=1)
		self.facts = F.facts(attestations={}, reading=None, version={**F.facts()["version"], "review_outcome": "Approved"})
		with mock.patch("jarz_social.services.studio.approval.reset_review"):
			lifecycle.move(name, "In review", LEAD, "Check again")
		self.assertEqual(self.site.row("Studio Piece", name)["legacy_gate_waived"], 1)

	def test_a_move_below_in_review_drops_the_waiver_which_cannot_stand_there(self):
		name = self.piece("In review", legacy_gate_waived=1)
		self.facts = F.facts(version=None, verdict=None, attestations={}, posts=[])
		self.assertEqual(lifecycle.move(name, "Script", LEAD, "Needs a rewrite"), "Script")
		self.assertEqual(self.site.row("Studio Piece", name)["legacy_gate_waived"], 0)
		# from here the full gate applies
		with self.assertRaises(StudioGateError):
			lifecycle.move(name, "To shoot", LEAD)

	def test_a_new_version_clears_the_waiver_and_the_full_gate_applies(self):
		name = self.piece("Scheduled", legacy_gate_waived=1)
		self.facts = F.facts(
			version={**F.facts()["version"], "review_outcome": "Approved"}, posts=[F.post(status="Scheduled")],
			attestations={}, reading=None,
		)
		lifecycle.on_version_added({"piece": name})
		self.assertEqual(self.site.row("Studio Piece", name)["legacy_gate_waived"], 0)
		# an imported-flag-free piece is gated in full
		f = lifecycle_facts.load_facts(name)
		self.assertIn("gate_voice_en", [p["code"] for p in gate.gate_check(f["version"], f)])

	def test_the_importer_adding_versions_does_not_clear_the_waiver(self):
		name = self.piece("Scheduled", legacy_gate_waived=1)
		frappe.flags.in_import_studio = True
		lifecycle.on_version_added({"piece": name})
		self.assertEqual(self.site.row("Studio Piece", name)["legacy_gate_waived"], 1)

	def test_back_to_review_withdraws_the_outcome(self):
		name = self.piece("Approved")
		self.site.add("Studio Version", name="PC-00001-v1", piece=name, review_outcome="Approved")
		self.facts = F.facts(version={**F.facts()["version"], "review_outcome": "Approved"})
		def cleared(version):
			self.facts = F.facts(version={**F.facts()["version"], "review_outcome": ""})

		with mock.patch("jarz_social.services.studio.approval.reset_review", side_effect=cleared) as reset:
			self.assertEqual(lifecycle.move(name, "In review", LEAD, "Check again"), "In review")
		reset.assert_called_once()
		self.assertEqual(self.events(), ["version_waiting"])

	def test_move_runs_the_service_flag_only_while_writing(self):
		name = self.piece("To edit")
		seen = []
		real = lifecycle._write_piece

		def spy(n, values):
			seen.append(getattr(frappe.flags, "in_studio_service", None))
			return real(n, values)

		with mock.patch.object(lifecycle, "_write_piece", spy):
			lifecycle.move(name, "In review", LEAD)
		self.assertFalse(getattr(frappe.flags, "in_studio_service", False))

	def test_service_flag_is_set_while_the_controller_saves(self):
		name = self.piece("To edit")
		seen = []
		self.site.validators["Studio Piece"] = lambda doc: seen.append(getattr(frappe.flags, "in_studio_service", False))
		lifecycle.move(name, "In review", LEAD)
		self.assertTrue(seen and all(seen))
		self.assertFalse(getattr(frappe.flags, "in_studio_service", False))


class TestParking(LifecycleSite):
	def test_park_needs_a_reason_and_a_reviewer(self):
		name = self.piece("Script")
		with self.assertRaises(StudioValidationError):
			lifecycle.park(name, "  ", LEAD)
		with self.assertRaises(StudioNotPermittedError):
			lifecycle.park(name, "waiting", CREATOR)
		lifecycle.park(name, "waiting for the Mango launch", LEAD)
		row = self.site.row("Studio Piece", name)
		self.assertEqual(row["parked"], "waiting for the Mango launch")
		self.assertEqual(row["parked_by"], "ali")
		self.assertTrue(row["parked_at"])

	def test_a_parked_piece_does_not_restage_and_unpark_derives_again(self):
		name = self.piece("To edit")
		lifecycle.park(name, "hold", LEAD)
		self.assertIsNone(lifecycle.on_version_added({"piece": name}))
		self.assertEqual(self.stage(), "To edit")
		self.assertEqual(lifecycle.unpark(name, LEAD), "In review")
		row = self.site.row("Studio Piece", name)
		self.assertFalse(row["parked"])
		self.assertIsNone(row["parked_by"])
		with self.assertRaises(StudioNotPermittedError):
			lifecycle.unpark(name, CREATOR)


class TestActor(unittest.TestCase):
	def test_a_bare_role_list_works(self):
		moves = lifecycle.allowed_moves(F.piece(stage="To edit"), ["Studio Marketing Lead"])
		self.assertIn(("move", "In review"), to_s(moves))


if __name__ == "__main__":
	unittest.main()
